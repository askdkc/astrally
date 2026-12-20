"""Compare the native geometry, guide and score paths with the reference implementations."""

import os
import shutil
import sys
import sysconfig
from unittest.mock import patch

import numpy as np
import pytest

from astrally.direct import hair, mesh_check, mesh_scan, motion_scan, pose, score_mix
from astrally.harness import score
from astrally.procedural import compiler
from astrally.procedural.shapes import Mesh
from astrally.production import volume

native = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "z3", "clang")),
    reason="requires Lispect, Z3 and Clang",
)


@native
@pytest.mark.skipif(
    sys.implementation.name != "cpython" or sysconfig.get_config_var("Py_GIL_DISABLED") == 1,
    reason="CPython with GIL required",
)
def test_loft_fans_and_fallback():
    assert mesh_check.library()
    rings = [[(i, i * i, z) for i in range(9)] for z in range(5)]
    mesh = Mesh()
    mesh.vertices.extend([[1.0, 0.0, 0.0] for _ in range(128)])
    with patch.object(mesh_check, "library", lambda: None):
        mesh.loft(rings)
    vertices = mesh.vertices[:128]
    faces = []
    assert mesh_check.loft(vertices, faces, rings)
    assert vertices == mesh.vertices and faces == mesh.faces
    assert faces[0] == list(reversed(range(128, 137)))
    assert faces[9] == [136, 128, 137, 145]
    assert not mesh_check.loft(vertices, faces, [rings[0], rings[1][:-1]])
    assert vertices == mesh.vertices and faces == mesh.faces
    rings[0][0] = (0, 0, 9)
    assert vertices[128] == [0, 0, 0]

    band = []
    assert mesh_check.band(band, 48, 0, 48)
    assert band[-1] == (95, 48, 0, 47)
    polys = (faces + band) * 3
    reference = [[f[0], f[i], f[i + 1]] for f in polys for i in range(1, len(f) - 1)]
    assert mesh_check.triangulate(polys, len(vertices)) == reference
    assert compiler._mesh(vertices, polys)["faces"] == reference
    for index in (-1, len(vertices)):
        broken = [*polys, [0, 1, index]]
        assert mesh_check.triangulate(broken, len(vertices)) is None
        with pytest.raises(ValueError, match="face indices"):
            compiler._mesh(vertices, broken)


@native
@pytest.mark.parametrize("views", [1, 2, 3, 8, 13, 32])
def test_channel_median_with_missing_samples(views):
    rng = np.random.default_rng(522)
    votes = rng.normal(size=(views, 4291, 3)).astype("f")
    votes[rng.random(votes.shape) < 0.55] = np.nan
    votes[0] = rng.random(votes.shape[1:])
    got = mesh_scan.median(votes)
    assert got is not None
    np.testing.assert_array_equal(got, np.nanmedian(votes, axis=0))
    votes[:, 5, 2] = np.nan
    assert mesh_scan.median(votes) is None


@native
def test_atlas_visibility_clipping_and_gutters():
    xy = np.array(
        [[0, 0], [-0.01, 0], [4, 3], [3.999, 2.999], [1.5, 1], [2, 2], [1, 1], [0, 3]], float
    )
    owner = np.full((6, 8), 17, np.int32)
    owner[2, 3] = 0
    mask = np.ones((3, 4), bool)
    mask[2, 2] = False
    face = np.full(len(xy), 17, np.int64)
    texels, (y, x) = mesh_scan.visible_samples(xy, face, owner, mask)
    assert texels.tolist() == [0, 3, 6]
    assert y.tolist() == [0, 2, 1] and x.tolist() == [0, 3, 1]
    assert mesh_scan.visible_samples(xy, face, owner[:, ::-1], mask) is None


@native
@pytest.mark.parametrize("colored", [False, True])
def test_subpixel_coverage_and_rounding(colored):
    rng = np.random.default_rng(574)
    w, h = 117, 93
    triangles = rng.integers(0, 57, (64, 3))
    colors = rng.integers(0, 256, (57, 3)) if colored else None
    owner = rng.integers(-22, len(triangles), 4 * h * w, np.int32)
    owner[owner < 0] = -1
    weights = rng.uniform(size=(4 * w * h, 3))
    weights = (weights / weights.sum(1, keepdims=True)).astype("f")
    weights[owner < 0] = np.nan
    args = ((w, h), owner, weights, triangles, colors)
    rgb, alpha = mesh_scan.resolve(*args)
    expected, coverage = volume._numpy_resolve(*args)
    np.testing.assert_array_equal(rgb, expected)
    np.testing.assert_array_equal(alpha, coverage)
    if colored:
        owner[-1] = len(triangles)
        assert mesh_scan.resolve(*args) is None


def guide(n):
    return hair.Guide(
        pose.Clump(
            id="guide",
            bone="head",
            path="fixture.png",
            sha256="0" * 64,
            approved_by="fixture",
            offset=[0, 0],
            z=0,
            guide=[[i * 5, 0] for i in range(n)],
            half_widths=[1.0] * n,
        ),
        1 / 240,
    )


@native
def test_ordered_guide_projection_and_degenerate_capsules():
    rng = np.random.default_rng(75)
    for n in (3, 5, 32, 127, 128):
        g = guide(n)
        g.rot = complex(0.6, 0.8)
        for i in range(12):
            g.obstacles = [
                (
                    complex(*rng.uniform([0, -6], [5 * n, 6])),
                    complex(*rng.uniform([0, -6], [5 * n, 6])),
                    2.0,
                    "head",
                )
                for _ in range(3)
            ]
            g.obstacles.append((5 + 0j, 5 + 0j, 1.0, "point"))
            pos = [complex(j * 5 + float(rng.random()), float(rng.random())) for j in range(n)]
            root = pos[0]
            native_pos = motion_scan.project_guide(
                pos,
                g.curvature,
                g.lengths,
                g.bend,
                g.stretch,
                g.lock.half_widths,
                g.obstacles,
                g.rot,
            )
            assert native_pos is not None
            g._project(pos, g.curvature)
            assert root == native_pos[0] and native_pos == pos, (i, n)
    assert (
        motion_scan.project_guide([0j] * 3, [0j], [1.0, 1.0], 1.0, 1.0, [1.0] * 3, [], 1j) is None
    )


@native
def test_guide_trajectory_matches_with_parent_and_moving_obstacles():
    def run():
        root, tips = guide(12), guide(12)
        root.lock.wind_y = 220
        tips.lock.offset = [0.0, 6.0]
        tips.lock.avoid = [
            pose.Exclusion(bone="edge", center=[0.0, 0.0], end=[1.0, 3.0], radius=2.0)
        ]
        frames = []
        for t in range(75):
            nodes = {
                "head": pose.Segment(complex(10, t * 0.02), t * 0.001, 0j),
                "edge": pose.Segment(complex(34 + t * 0.2, 18 - t * 0.08), -t * 0.012, 0j),
            }
            root.advance(nodes, t / 4, 60, None)
            tips.advance(nodes, t / 4, 60, root, [root])
            frames.append((root.pos, tips.pos, tips.vel))
        return frames

    with patch.object(motion_scan, "library", lambda: None):
        expected = run()
    with patch.object(hair.Guide, "_project", side_effect=AssertionError):
        assert run() == expected


@native
@pytest.mark.parametrize("voice", ["velvet", "glass", "tick"])
def test_score_delay_order_and_tail(voice):
    assert score_mix.library()
    note = score.Note(frame=0, voice=voice, midi=63, seconds=1, level=0.6, pan=-0.7)
    for length in (4096, 4097, 16383, 48000):
        with patch.object(score_mix, "library", lambda: None):
            before = score._voice(note, length, 17)
        after = score._voice(note, length, 17)
        assert before.tobytes() == after.tobytes()
        assert not after[-1].any()


def test_fallback_without_compiler(monkeypatch):
    monkeypatch.setenv("LISPECT", "/nonexistent/astrally-lispect")
    for module in (mesh_scan, mesh_check, motion_scan, score_mix):
        module.library.cache_clear()
        try:
            assert module.library() is None
        finally:
            module.library.cache_clear()
