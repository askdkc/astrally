"""Parity with the production CPU paths, including SIMD tails and exact EXR bits."""

import json
import os
import sys

import numpy as np
import pytest

from astrally.direct import edge_metal
from astrally.finish import composite, counts, metal, render
from astrally.production import contours


@pytest.fixture(scope="module")
def gpu():
    if not os.getenv("ASTRALLY_TEST_LISPECT_METAL"):
        pytest.skip("Set ASTRALLY_TEST_LISPECT_METAL=1 on Apple silicon with Lispect")
    assert sys.platform == "darwin"
    assert metal.load() and edge_metal.library()


def test_selector_and_missing_compiler(monkeypatch):
    a = np.zeros((256, 256, 4), "f")
    assert metal.eligible(a)
    assert not metal.eligible(a[:, ::-1])
    assert not metal.eligible(a[:1])
    assert not metal.eligible(a.astype("d"))
    with pytest.raises(ValueError):
        metal.scan(a, a)
    with pytest.raises(ValueError):
        metal.scan(a, None, a)
    monkeypatch.setenv("LISPECT", "/nonexistent/lispect")
    metal.load.cache_clear()
    metal.available.cache_clear()
    try:
        with pytest.warns(RuntimeWarning, match="Using CPU"):
            assert not metal.available()
    finally:
        metal.available.cache_clear()


@pytest.mark.parametrize("n", [1, 31, 32, 33, 255, 256, 257, 65537])
def test_range_and_classification(gpu, n):
    a = np.random.default_rng(n).uniform(-0.2, 1.2, (1, n, 4)).astype("f")
    half = a.astype("e")
    assert metal.validate(a) == counts._numpy_counts(a, half)
    assert metal.verify(half, half.copy(), None) == (counts.black_frame(half), False)
    assert metal.verify(half, half.copy(), half.copy()) == (counts.black_frame(half), True)
    for channel in range(4):
        prev = half.copy()
        prev[0, -1, channel] *= -1
        assert metal.verify(half, half, prev)[1] == counts.same_frame(half, prev)
        with pytest.raises(ValueError, match="verification"):
            metal.verify(half, prev, half)


def test_rounding_boundaries_and_rejection(gpu, tmp_path):
    midpoint = np.float32(1 - 2**-12)
    for value in (midpoint, np.nextafter(midpoint, np.float32(0)), -0.0, -65504, 65504):
        for c in range(4):
            a = np.ones((1, 257, 4), "f")
            a[..., c] = value
            assert metal.validate(a) == counts._numpy_counts(a, a.astype("e"))
    for x in (np.nan, np.inf, -np.inf, 65505, -65505):
        for c in range(4):
            a = np.ones((1, 257, 4), "f")
            a[0, -1, c] = x
            with pytest.raises(ValueError, match="Unrepresentable"):
                metal.save(tmp_path / "bad.exr", a)
            assert not (tmp_path / "bad.exr").exists()
    for x in (0.0, -0.0, -np.float32(2**-149), np.nextafter(np.float32(1), np.float32(2))):
        a = np.full((1, 33, 4), x, "f")
        assert metal.validate(a) == counts._numpy_counts(a, a.astype("e"))


def test_half_words_and_signs(gpu):
    u = np.arange(65536, dtype=np.uint16).view("e")
    u = u[np.isfinite(u)]
    for c in range(4):
        a = np.ones((1, len(u), 4), "f")
        a[..., c] = u
        assert metal.validate(a) == counts._numpy_counts(a, a.astype("e"))
        for v in (-0.5, -0.0, 0.0, 2**-24):
            half = np.full((1, 257, 4), -0.5, "e")
            half[0, -1, c] = v
            prior = half.copy()
            prior[0, -1, c] = -v
            assert metal.verify(half, half, prior) == (
                counts.black_frame(half),
                counts.same_frame(half, prior),
            )


def test_render_bytes(gpu, tmp_path):
    pytest.importorskip("OpenEXR")
    a = np.random.default_rng(99).uniform(-0.4, 2, (258, 256, 4)).astype("f")
    a[..., 3] = 1
    composite.save_exr(tmp_path / "plate.exr", a)
    source = dict(id="input", op="source", source="plate.exr")
    clip = dict(id="plate", start=0, end=2, nodes=[source])
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps(dict(fps="60", size=[256, 258], clips=[clip])))
    cpu, gpu_dir = tmp_path / "cpu", tmp_path / "metal"
    render.run(recipe, cpu)
    assert render.run(recipe, gpu_dir, backend="metal")["lispect_metal_frames"] == 2
    for name in ("frames.json", "mix.wav", "master/frame-000000.exr", "master/frame-000001.exr"):
        assert (cpu / name).read_bytes() == (gpu_dir / name).read_bytes()


def test_rectangles_holes_and_unaligned_masks(gpu):
    rng = np.random.default_rng(99)
    for h, w in [(1, 32767), (32767, 1), (65, 113)]:
        mask = np.zeros((h, w), np.uint8)
        mask[1:12, 1:13] = 255
        mask[3:6, 4:6] = 0
        mask.ravel()[rng.integers(0, mask.size, 60)] = 2
        target = mask.view(bool)[:, ::-1]
        for n in (1, 31, 257, 4097):
            q = rng.integers(0, mask.size, n)[::-1]
            xy = np.stack(np.unravel_index(q, mask.shape), axis=1)
            expected = ((xy[:, None] - np.argwhere(target)) ** 2).sum(-1).min(1)
            for device in ("cpu", "auto", "metal"):
                actual = edge_metal.distances(target, q, device=device)
                np.testing.assert_array_equal(actual, expected)
        for i in (-1, target.size):
            assert edge_metal.distances(target, np.array([i])) is None
    dense = np.indices((130, 130)).sum(0) % 2 == 0
    assert edge_metal.distances(dense, np.array([0])) is None
    assert edge_metal.distances(np.zeros_like(dense), np.array([0])) is None


def test_contour_routes(gpu):
    a = np.zeros((320, 320), np.uint8)
    b = a.copy()
    a[:20, :20] = 1
    b[100:, ::4] = 1
    expected = contours.compare_ids(a, b, device="cpu")
    assert contours.compare_ids(a, b, device="metal") == expected
    assert contours.compare_ids(a, b, device="auto") == expected
