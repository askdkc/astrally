"""Quad smoothing must preserve vertex identities, winding, packet attributes and UV seams."""

import shutil
import struct

import numpy as np
import pytest
from PIL import Image

from astrally.direct import mesh_scan
from astrally.production import appearance, turntable, volume

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("lispect", "clang", "z3")), reason="requires Lispect"
)


def bent():
    return dict(
        vertices=[[0, 0, 0], [2, 0, 0], [2, 1, 0], [0, 1, 0], [2, 0, 1], [2, 1, 1]],
        faces=[[0, 1, 2, 3], [1, 4, 5, 2]],
        colors_srgb=[[150, 75, 188]] * 6,
        optics_rgba=[[128, 0, 0, 0]] * 6,
    )


def test_area_independent_and_cyclic():
    mesh = bent()
    p, t, n = appearance.geometry(mesh, quad_normals=True)
    np.testing.assert_array_equal(t, appearance.geometry(mesh)[1])
    np.testing.assert_allclose(n[1], np.array([-1, 0, 1]) / np.sqrt(2))
    view = volume.TurnCamera(azimuth=35, axis_x=32)
    conf = turntable._confidence(mesh, {0: view}, 64, quad_normals=True)
    for i in range(4):
        f = np.roll(mesh["faces"], i, axis=1)
        np.testing.assert_array_equal(mesh_scan.quad_normals(p, f)[2], n)
        np.testing.assert_array_equal(mesh_scan.quad_normals(p, f[:, ::-1])[2], -n)
        new = turntable._confidence(dict(mesh, faces=f), {0: view}, 64, quad_normals=True)
        np.testing.assert_array_equal(new[0], conf[0])


@pytest.mark.parametrize("index", [-1, 6, 2**40])
def test_invalid_index(index):
    with pytest.raises(ValueError, match="index"):
        mesh_scan.quad_normals(bent()["vertices"], [[0, 1, 2, index]])


def test_unsupported_inputs():
    mesh = bent()
    with pytest.raises(ValueError):
        mesh_scan.quad_normals(mesh["vertices"], [[0, 1, 2]])
    mesh["vertices"][0][0] = float("nan")
    with pytest.raises(ValueError):
        mesh_scan.quad_normals(mesh["vertices"], mesh["faces"])


@pytest.mark.parametrize("atlas", [True, False])
def test_packet_replay(tmp_path, atlas):
    mesh = bent()
    p, t, n = appearance.geometry(mesh, quad_normals=True)
    if atlas:
        mesh["corner_uv"] = np.linspace(0, 1, t.size * 2).reshape(-1, 2)
        Image.new("RGBA", (32, 32), "white").save(tmp_path / "albedo.png")
    for indexed in [True, False]:
        appearance.project(
            tmp_path / str(indexed),
            mesh,
            p,
            t,
            n,
            volume.View(azimuth=0),
            (64, 64),
            indexed=indexed,
        )
    plain = (tmp_path / "False/triangles.bin").read_bytes()
    packed = (tmp_path / "True/triangles.bin").read_bytes()
    if atlas:
        assert plain == packed
    else:
        assert struct.unpack_from("<8sII", packed) == (b"ASTRIDX1", len(p), len(t))
        vertices = np.frombuffer(packed, "<f4", len(p) * 16, 16).reshape(-1, 16)
        indices = np.frombuffer(packed, "<u4", offset=16 + len(p) * 64)
        assert vertices[indices].tobytes() == plain


def test_analytic_ring(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from benchmark_quad_normals import assets, candidate, original, quality

    for name, p, q in assets():
        mesh = dict(vertices=p, faces=q)
        new = quality(name, mesh, candidate)
        assert new["max_shift"] == 0 and new["missing"] == 0
        if name == "Torus":
            old = quality(name, mesh, original)
            assert 500 * new["mean_error"] < old["mean_error"]
