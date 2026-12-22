"""Compare native scans against the retained Python and NumPy checks."""

import json
import os
import shutil
import sys
import sysconfig
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from astrally.direct import layer_scan, mesh_check, mesh_scan, motion_scan, placements, temporal
from astrally.direct.pose import Segment
from astrally.finish import composite
from astrally.harness import runner
from astrally.procedural import compiler, generators
from astrally.production import volume
from astrally.surface import groom_ir, hair_cloth

native = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "z3", "clang")),
    reason="requires Lispect, Z3 and Clang",
)


@native
@pytest.mark.parametrize("strands", [True, False])
@pytest.mark.parametrize("seed", [0, 1234567])
def test_school_slots_and_rng_state(strands, seed):
    if sys.implementation.name != "cpython" or sys.byteorder != "little":
        pytest.skip("requires little-endian CPython")
    assert placements.library()
    spec = generators.School(
        type="fauna.school",
        count=25001,
        strands=strands,
        size_m=[34, 22, 15],
        tail_hz=2.3,
        variants=3,
    )

    def run():
        g = compiler.Builder("fish", dict(hidden=False, velocity=[0, 0, 0]), seed, False)
        generators.generate(g, spec)
        return {k: v.tobytes() for k, v in g.rows.items()}, g.rng.getstate()

    with patch.object(placements, "library", lambda: None):
        expected = run()
    with patch.object(generators, "_school_slots", side_effect=AssertionError):
        assert run() == expected


@native
def test_rejected_batch_cannot_consume_rng_or_leave_rows():
    spec = generators.School(type="fauna.school", count=4096, strands=True)
    builder = compiler.Builder("fish", dict(hidden=False, velocity=[0, 0, 0]), 17, True)
    from array import array

    builder.rows["fish"] = array("f")
    before = builder.rng.getstate()
    # The entire volume is smaller than the clearance of two fish.
    assert not placements.place(builder, spec, ["fish"], [50.0, 50.0, 50.0], 0.0, None)
    assert not builder.rows["fish"] and builder.rng.getstate() == before


@native
def test_strict_world_mesh_rows(tmp_path):
    if sys.implementation.name != "cpython" or sysconfig.get_config_var("Py_GIL_DISABLED"):
        pytest.skip("requires CPython with the GIL")
    assert mesh_check.library()
    doc = dict(
        version="astrally.world-mesh/1",
        vertices=[[0, 1.0, -10000.0] for _ in range(1024)],
        faces=[[0, 1, 2], [1023, 9, 8, 7, 6, 5, 4, 3]],
        corner_uv=[[0, 10000.0]] * 11,
        colors_srgb=[[0, 1, 255]] * 1024,
        optics_rgba=[[0, 250, 1, 2]] * 1024,
    )
    assert mesh_check.accepted(doc)
    p = tmp_path / "mesh.json"
    p.write_text(json.dumps(doc))
    assert runner._mesh(p) is None
    for key, bad, error in (
        ("faces", [0, 1, 1], "faces"),
        ("faces", [0, 1, 1024], "faces"),
        ("faces", [0, 1, True], "faces"),
        ("faces", list(range(9)), "faces"),
        ("faces", [0, 2**70, 1], "faces"),
        ("faces", [0, 1, -1], "faces"),
        ("vertices", [0, 0, -10000.01], "coordinates"),
        ("vertices", [np.inf, 0, 0], "coordinates"),
        ("vertices", [np.nan, 0, 0], "coordinates"),
        ("vertices", [False, 1, 0], "coordinates"),
        ("corner_uv", [0, 0, 0], "corner"),
        ("colors_srgb", [1, 2, 255.0], "sRGB"),
        ("optics_rgba", [1, 2, 3, 256], "optical"),
    ):
        broken = {**doc, key: [*doc[key][:-1], bad]}
        assert not mesh_check.accepted(broken)
        p.write_text(json.dumps(broken))
        with pytest.raises(ValueError, match=error):
            runner._mesh(p)
    assert not mesh_check.accepted(dict(doc, uv=[[0, 0]] * 1024))


@native
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
@pytest.mark.parametrize("channels", [3, 4])
def test_linear_decode_codes_and_odd_tail(dtype, channels):
    src = np.arange(257 * 259 * channels, dtype=np.int64).reshape(257, 259, channels).astype(dtype)
    actual = layer_scan.decode(src)
    assert actual is not None
    p = src.astype("f") / np.iinfo(dtype).max
    np.testing.assert_array_equal(actual[..., :3], composite.linear(p[..., 2::-1]))
    np.testing.assert_array_equal(actual[..., 3], p[..., 3] if channels == 4 else 1)


@native
@pytest.mark.parametrize("over", [True, False])
def test_straight_alpha_exact(over):
    rng = np.random.default_rng(82)
    a, b = rng.random((2, 259, 257, 4), dtype=np.float32)
    a[..., :3] = a[..., :3] * 10 - 4
    a[:4, :, 3] = b[:4, :, 3] = np.array([0, 1e-20, 1e-12, 1], np.float32)[:, None]
    for k in (0, 0.1, 1 / 3, 0.7, 1):
        actual = layer_scan.blend(a, b, k, over)
        assert actual is not None
        with patch.object(layer_scan, "library", lambda: None):
            np.testing.assert_array_equal(actual, composite.blend(a, b, k, over=over))
    assert layer_scan.blend(a[:, ::-1], b, 1, over) is None


@native
def test_history_redraw_occlusion_and_rotation(tmp_path):
    from types import SimpleNamespace

    assert layer_scan.library()
    rng = np.random.default_rng(17)
    layers = [
        Image.fromarray(rng.integers(256, size=(261, 257, 4), dtype=np.uint8)) for _ in range(2)
    ]
    rig = SimpleNamespace(
        bones=[SimpleNamespace(name="a"), SimpleNamespace(name="b")], hair=[], size=(257, 261)
    )

    def run(path):
        passes = temporal.Passes(path, rig)
        frames = []
        for i in range(4):
            passes.begin()
            for j, name in enumerate(("a", "b")):
                passes.add(
                    name,
                    layers[j],
                    Segment(18 + 137j + i * 2, 0.4 * i, 0j),
                    1.5 + j,
                    i // 3,
                    i != 2,
                )
            frames.append(passes.save(layers[0], i, i * 5))
        return frames

    with patch.object(layer_scan, "library", lambda: None):
        ref = run(tmp_path / "reference")
    add = layer_scan.add

    def require_native(*args):
        assert add(*args)
        return True

    with patch.object(layer_scan, "add", side_effect=require_native) as native_add:
        actual = run(tmp_path / "native")
    assert native_add.call_count == 8
    assert actual == ref
    assert actual[1]["history_pixels"] > 0
    assert not any(actual[i]["history_pixels"] for i in [0, 2, 3])


@native
def test_bilinear_border_and_signed_values():
    rng = np.random.default_rng(23)
    xy = rng.uniform(-1, 9, (8193, 2))
    xy[:6] = [[0, 0], [7, 1], [0.5, 0.5], [6.99, 0], [np.nan, 1], [np.inf, -np.inf]]
    for shape in ((1, 1), (1, 7), (7, 1), (5, 7)):
        mask = rng.standard_normal(shape)
        actual = mesh_scan.sample(mask, xy, 1.0)
        assert actual is not None
        with patch.object(mesh_scan, "library", lambda: None):
            np.testing.assert_array_equal(actual, volume._sample(mask, xy, 1.0))


@native
def test_precise_preserves_collapses_and_crossings():
    assert motion_scan.library()
    tri = np.arange(3).reshape(1, 3)
    c = np.array([[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0]])
    p = np.array([0.1, 0.1, 3.0])

    def scan(current, old, q):
        return motion_scan.survivors(p, q, current, old, tri, [0], 0.01, precise=True)

    assert scan(c, c, p) == []
    assert scan(c, c, -p) == [0]
    assert scan(c, c[[0, 2, 1]], p) == [0]
    with pytest.raises(ValueError, match="Collapsed"):
        hair_cloth._best(p, p, c, c * 0, tri, [0], 0.01, hair_cloth.continuous_contact)


@native
def test_precise_contacts_against_unfiltered_solver():
    packet = groom_ir.generate(
        groom_ir.normalize_profile(
            dict(guide_points=6, length_mm=130.0, diameter_mm=0.25, curl=0.25)
        ),
        2,
        4,
        12,
    )
    panel = hair_cloth.cloth_data(hair_cloth.demo_panel(packet))

    def run():
        return list(
            hair_cloth.simulate(
                packet,
                panel,
                frames=11,
                substeps=2,
                iterations=3,
                precise=True,
                friction=0.25,
                guides_only=True,
                hair_accel=(0.0, 0.0, -3.5),
            )
        )

    with patch.object(motion_scan, "library", lambda: None):
        expected = run()
    actual = run()
    assert sum(m["contacts"] for _, _, m in actual) > 0
    for (h, c, m), (h0, c0, m0) in zip(actual, expected, strict=True):
        np.testing.assert_array_equal(h, h0)
        np.testing.assert_array_equal(c, c0)
        assert m == m0


def test_unavailable_compiler(monkeypatch):
    monkeypatch.setenv("LISPECT", "/missing/astrally-lispect")
    for module in (mesh_check, placements, layer_scan):
        module.library.cache_clear()
        try:
            assert module.library() is None
        finally:
            module.library.cache_clear()
