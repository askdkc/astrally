"""Native review must reproduce existing scores, including the reduction order."""

import os
import shutil

import numpy as np
import pytest
from PIL import Image, ImageFilter

from astrally.direct import review_pixels
from astrally.harness.comparison import similarity
from astrally.production import contours, fit, line_detail


@pytest.fixture
def native():
    if not all(shutil.which(tool) for tool in (os.getenv("LISPECT") or "lispect", "clang", "z3")):
        pytest.skip("Requires Lispect, Clang and Z3")
    assert review_pixels.library() is not None


@pytest.mark.parametrize("shape", [(256, 256), (257, 259), (13109, 5), (5, 13109)])
def test_separable_filters_at_borders(native, shape):
    rng = np.random.default_rng(42)
    gray, alpha = map(Image.fromarray, rng.integers(0, 256, (2, *shape), np.uint8))
    paper, interior = review_pixels.line_filters(gray, alpha)
    expected = gray.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))
    assert paper.tobytes() == expected.tobytes()
    assert interior.tobytes() == alpha.filter(ImageFilter.MinFilter(5)).tobytes()


@pytest.mark.parametrize("shape", [(256, 256), (257, 259), (1, 65536), (65536, 1)])
def test_moments_and_replicated_edges(native, shape, monkeypatch):
    rng = np.random.default_rng(0)
    pair = rng.integers(0, 256, (2, *shape, 3), np.uint8)
    pair[0, :8, :8] = 255
    a, b = map(Image.fromarray, pair)
    x, y = (
        np.pad(arr, ((0, -shape[0] % 8), (0, -shape[1] % 8), (0, 0)), mode="edge")
        .astype(np.uint32)
        .reshape((shape[0] + 7) // 8, 8, -1, 8, 3)
        for arr in pair
    )
    expected = np.stack([v.sum((1, 3)).reshape(-1, 3) for v in (x, y, x * x, y * y, x * y)], axis=1)
    np.testing.assert_array_equal(review_pixels.moments(a, b), expected)
    score = similarity(a, b, device="cpu")
    monkeypatch.setattr(review_pixels, "library", lambda: None)
    assert score == similarity(a, b, device="cpu")


@pytest.mark.parametrize("shape", [(257, 260), (32767, 3), (3, 32767)])
def test_exact_distances_on_strided_masks_and_distant_rows(native, shape):
    mask = np.zeros(shape, bool)[:, ::-1]
    mask[0, 0] = mask[-1, -1] = mask[1, 1] = True
    points = np.array([0, 1, shape[1], mask.size // 2, mask.size - 2, mask.size - 1], np.int64)[
        ::-1
    ]
    coords = np.stack(np.unravel_index(points, shape), axis=1)
    expected = ((coords[:, None, :] - np.argwhere(mask)) ** 2).sum(-1).min(1)
    np.testing.assert_array_equal(review_pixels.distances(mask, points), expected)
    assert review_pixels.distances(mask, np.array([-1], np.int64)) is None
    assert review_pixels.distances(mask, np.array([mask.size], np.int64)) is None
    assert review_pixels.distances(~np.ones(shape, bool), points) is None


def test_identical_fit_and_line_receipts(native, monkeypatch):
    rng = np.random.default_rng(99)
    rgba = rng.integers(0, 256, (263, 1029, 4), np.uint8)
    rgba[:40, :, 3] = 0
    rgba[180:200, :, 3] = 255
    a = Image.fromarray(rgba)
    b = Image.fromarray(np.roll(rgba, 11, axis=0))
    ids = (rgba[:, :, 3] >= 128).astype(np.uint8)

    def measure():
        return (
            fit._initial_score(a, b, device="cpu"),
            line_detail.measure_lines(a, b, device="cpu"),
            contours.compare_ids(ids, np.roll(ids, 1, axis=1), device="cpu"),
        )

    result = measure()
    monkeypatch.setattr(review_pixels, "library", lambda: None)
    assert result == measure()


def test_skip_small_inputs_and_missing_compiler(monkeypatch):
    monkeypatch.setenv("LISPECT", "/nonexistent/astrally-lispect")
    review_pixels.library.cache_clear()
    try:
        tiny = Image.new("L", (33, 33))
        assert review_pixels.line_filters(tiny, tiny) is None
        assert review_pixels.moments(tiny, tiny) is None
        assert review_pixels.library.cache_info().misses == 0
        assert review_pixels.library() is None
        image = Image.new("RGBA", (256, 256), "white")
        assert similarity(image, image, device="cpu") == 1
        assert line_detail.measure_lines(image, image, device="cpu")["score"] == 1
    finally:
        review_pixels.library.cache_clear()


@pytest.mark.parametrize("density", ["equal", "sparse", "dense"])
def test_exact_rgba_mask(native, monkeypatch, density):
    pixels = np.zeros((257, 259, 4), np.uint8)
    a = Image.fromarray(pixels.copy())
    a.info["dpi"] = (72, 72)
    if density == "sparse":
        for i in range(4):
            pixels[i, i, i] = 1
        pixels[-1, -1, 3] = 255
    elif density == "dense":
        pixels[:] = np.random.default_rng(12).integers(0, 256, pixels.shape, np.uint8)
    b = Image.fromarray(pixels)
    mask, count = review_pixels.difference(a, b)
    monkeypatch.setattr(review_pixels, "library", lambda: None)
    reference, expected = fit._difference(a, b)
    assert count == expected == np.count_nonzero(pixels.any(axis=2))
    assert mask.info == reference.info
    assert mask.tobytes() == reference.tobytes()
    assert mask.getbbox() == reference.getbbox()
