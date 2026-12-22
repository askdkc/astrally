"""Exact parity at the boundaries of the Lispect and C batch scans."""

import os
import shutil
from unittest.mock import patch

import numpy as np
import pytest

from astrally.direct import cel_paint, mesh_scan, motion_scan, reference_motion
from astrally.hand import projection
from astrally.production import volume
from astrally.surface import groom_ir, hair_cloth

native = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in (os.getenv("LISPECT") or "lispect", "clang", "z3")),
    reason="requires Lispect, Clang and Z3",
)


@native
@pytest.mark.parametrize("perspective", [False, True])
def test_depth_masks_and_first_owner(perspective):
    assert mesh_scan.library()
    points = np.array([[-1, 0, 1], [100, 0, 1], [0, 72, 1], [50, 20, 0.0001]])
    faces = np.tile([[0, 1, 2], [2, 1, 0], [3, 3, 3], [0, 1, 3]], (20, 1))
    labels = np.tile([2, 6, 7, 4], 20).astype(np.uint8)

    def capture():
        owners = np.full((55, 71), -1, np.int32)
        return (
            *projection.raster(
                points,
                faces,
                labels,
                owners.shape,
                owners,
                np.arange(len(faces)),
                perspective=perspective,
            ),
            owners,
        )

    with patch.object(mesh_scan, "library", lambda: None):
        expected = capture()
    with patch.object(projection, "_raster_numpy", side_effect=AssertionError):
        actual = capture()
    for a, b in zip(actual, expected, strict=True):
        np.testing.assert_array_equal(a, b)
    assert actual[2][0, 0] & 17 == 17
    assert actual[3][0, 0] == 3  # Closer face here.
    assert actual[3][39, 0] == 0  # Equal depth, first owner.
    points[1, 2] = -1
    with pytest.raises(ValueError, match="behind camera"):
        projection.raster(points, faces, labels, 32, perspective=True)


@native
@pytest.mark.parametrize("ownership", [True, False])
def test_surface_last_owner_and_exact_weights(ownership):
    assert mesh_scan.library()
    rng = np.random.default_rng(36)
    vertices = rng.uniform(-0.8, 0.8, (150, 3))
    faces = np.tile(np.arange(150).reshape(-1, 3), (2, 1))
    mesh = dict(vertices=vertices, faces=faces)
    view = volume.View(azimuth=19, elevation=11)

    def check():
        return volume._visible(mesh, view, (112, 83), ownership=ownership)

    with patch.object(mesh_scan, "library", lambda: None):
        expected = check()
    with patch.object(volume, "_numpy_visibility", side_effect=AssertionError):
        actual = check()
    if ownership:
        assert np.all(actual[actual >= 0] >= 50)
        np.testing.assert_array_equal(actual, expected)
    else:
        for a, b in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(a, b)


@native
def test_antialias_shadows_and_all_ink_levels():
    pytest.importorskip("cv2")
    from astrally.finish import paint

    assert cel_paint.library()
    rng = np.random.default_rng(7)
    labels = rng.choice(np.array([0, 65535, 1], np.uint16), size=(260, 256))
    line = np.tile(np.arange(256, dtype=np.uint8), (260, 1))
    regs = {
        "a": paint.Region(id=65535, fill="red", ink="dark", shades={"green": "a.png"}),
        "b": paint.Region(id=1, fill="green", ink="red"),
    }
    colors = dict(red="#ff0001", dark="#0066ff", green="#00ff00")
    shades = {("a", "green"): labels == 65535}
    with patch.object(cel_paint, "library", lambda: None):
        expected = paint.colorize(labels, line, regs, colors, shades)
    with patch.object(cel_paint, "colorize", wraps=cel_paint.colorize) as scan:
        actual = paint.colorize(labels, line, regs, colors, shades)
        assert scan.called
    np.testing.assert_array_equal(actual, expected)
    with pytest.raises(ValueError, match="escaped shadow"):
        paint.colorize(labels, line, regs, colors, {("a", "green"): labels == 1})
    prior = actual.copy()
    prior[:, 0, 2] ^= 255
    rows = cel_paint.stats(labels, line, actual, labels, line, prior)
    for i in (1, 65535):
        n = int(np.count_nonzero(labels[:, 0] == i))
        assert rows[i].tolist() == [np.count_nonzero(labels == i), n, n, 255]


@native
def test_swept_faces_preserve_order_and_contact_results():
    assert motion_scan.library()
    rng = np.random.default_rng(101)
    c = rng.uniform(-0.2, 0.2, (180, 3))
    old = c + rng.normal(0, 0.01, c.shape)
    faces = np.arange(180).reshape(-1, 3)
    p = np.array([0.1, 0.1, 0.1])
    q = -p
    order = rng.permutation(len(faces)).tolist()
    kept = motion_scan.survivors(p, q, c, old, faces, iter(order), 0.002)
    assert 0 < len(kept) < len(faces)
    assert kept == [i for i in order if i in kept]
    for i in set(order) - set(kept):
        assert hair_cloth.contact(p, q, c[faces[i]], old[faces[i]], 0.002) is None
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
        return list(hair_cloth.simulate(packet, panel, frames=9, substeps=2, iterations=3))

    with patch.object(motion_scan, "library", lambda: None):
        expected = run()
    actual = run()
    assert sum(row[-1]["contacts"] for row in actual)
    for (h, c, m), (h0, c0, m0) in zip(actual, expected, strict=True):
        assert m == m0
        np.testing.assert_array_equal(h.sim_guides, h0.sim_guides)
        np.testing.assert_array_equal(h.strands, h0.strands)
        np.testing.assert_array_equal(c, c0)


@native
def test_exact_motion_keys_and_stats():
    assert motion_scan.library()
    if not motion_scan._compatible():
        pytest.skip("incompatible BLAS reduction order, using reference")
    _, bind, mapping = reference_motion.mannequin()
    assert motion_scan.globals_at(bind.joints, None, None) is not None
    for name in reference_motion.PROFILE_NAMES:
        with patch.object(motion_scan, "library", lambda: None):
            expected = reference_motion.retarget(bind, mapping, name)
        assert reference_motion.retarget(bind, mapping, name) == expected


def test_missing_toolchain_falls_back(monkeypatch):
    monkeypatch.setenv("LISPECT", "/nonexistent/astrally-lispect")
    for module in (cel_paint, mesh_scan, motion_scan):
        module.library.cache_clear()
        try:
            assert module.library() is None
        finally:
            module.library.cache_clear()


@native
@pytest.mark.parametrize("width", [1, 3, 6, 12])
def test_native_outline_and_crease_filter(width):
    assert mesh_scan.library()
    depth = np.zeros((257, 261), np.float32)
    depth[::5, ::13] = 0.004
    depth[4:190, 5:110] = np.nan
    depth[:, 120:185] = 0.05
    depth[0, 0] = np.nan
    with patch.object(mesh_scan, "library", lambda: None):
        expected = projection.edges(depth, width)
    with patch.object(projection.ImageFilter, "MaxFilter", side_effect=AssertionError):
        actual = projection.edges(depth, width)
    assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("widths", [(3, 3), (4, 4), (3, 4, 5)])
def test_triangle_fan_order(widths):
    faces = [list(range(8 * i, 8 * i + w)) for i, w in enumerate(widths)]
    expected = [(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)]
    np.testing.assert_array_equal(volume._triangles(faces), expected)
