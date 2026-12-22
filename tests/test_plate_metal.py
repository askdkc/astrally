"""Independent byte references for the production Metal paths."""

import os
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from astrally.direct import plate_metal
from astrally.finish import delivery
from astrally.finish.composite import display

gpu = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("ASTRALLY_TEST_LISPECT_METAL") != "1",
    reason="Requires Apple GPU and Lispect",
)


@gpu
@pytest.mark.parametrize("n", [1, 31, 32, 33, 255, 256, 257, 15361, 65537])
def test_metal_display_words(n):
    pixels = np.tile((np.arange(n) % 15361).astype("H")[:, None], (1, 4)).view("e")[None]
    pixels[0, 0] = -0.0
    reference = pixels.astype("f")
    reference[:, :, :3] = display(reference[:, :, :3])
    data, ms = plate_metal.display(pixels, True)
    assert data == np.rint(reference * 65535).astype("<u2").tobytes()
    assert ms >= 0
    with pytest.raises(ValueError, match="opaque"):
        plate_metal.display(pixels, False)
    pixels[..., 3] = 1
    for channel in range(4):
        for bad in (-(2**-24), 1.001, np.nan, np.inf, -np.inf):
            invalid = pixels.copy()
            invalid[0, -1, channel] = bad
            with pytest.raises(ValueError, match="SDR"):
                plate_metal.display(invalid, True)


@gpu
def test_concurrent_display_has_ordered_results():
    def frame(i):
        a = np.full((53, 67, 4), float(i % 2), np.float16)
        return plate_metal.display(a, True)[0]

    with ThreadPoolExecutor(3) as pool:
        for i, data in enumerate(pool.map(frame, range(11))):
            assert data == bytes([255 * (i % 2)]) * (53 * 67 * 8)


@gpu
@pytest.mark.parametrize(
    "shape,shift", [((15, 15), 15), ((127, 513), 0), ((80, 141), -13), ((2491, 2269), 23)]
)
def test_lighting_preserves_rasterization(shape, shift):
    cv = pytest.importorskip("cv2")
    h, w = shape
    test = np.random.default_rng(38).integers(256, size=(h, w, 4), dtype="B")
    expected = test.copy()
    alpha = expected[:, :, 3]
    offset = cv.warpAffine(alpha, np.float64([[1, 0, -shift], [0, 1, 10]]), (w, h))
    coverage = cv.multiply(
        alpha, cv.GaussianBlur(cv.subtract(alpha, offset), (0, 0), 4.5), scale=0.0035
    )
    for k, tint in enumerate((255, 217, 147)):
        values = expected[:, :, k].copy()
        expected[:, :, k] = cv.add(
            values, cv.multiply(cv.subtract(tint, values), coverage, scale=0.0038)
        )
    assert plate_metal.warm_rim(test, shift) >= 0
    np.testing.assert_array_equal(test, expected)


def test_no_invalid_gpu_dispatch():
    with pytest.raises(ValueError):
        plate_metal.display(np.ones((4, 5, 4), "f"), True)
    with pytest.raises(ValueError):
        plate_metal.warm_rim(np.zeros((24, 24, 4), "B")[:, ::-1], 0)
    with pytest.raises(ValueError):
        plate_metal.warm_rim(np.zeros((24, 24, 4), "B"), 25)


def test_worker_error_stops_frame_queue(monkeypatch):
    def fail(take, i, w, h, alpha, *, metal):
        if i == 2:
            raise ValueError("bad master")
        return bytes([i])

    monkeypatch.setattr(delivery, "raw", fail)
    frames = delivery._frames(None, dict(size=(16, 16), frames=8), True)
    assert next(frames)[1] == bytes([0])
    assert next(frames)[1] == bytes([1])
    with pytest.raises(ValueError, match="bad master"):
        next(frames)


def test_table_lifetime_survives_concurrent_cache_replacement(monkeypatch):
    import weakref

    refs = []

    def transient_table():
        value = np.zeros((2, 15361), np.uint16)
        refs.append(weakref.ref(value))
        return value

    class Probe:
        def metal_display(self, *args):
            assert refs[-1]() is not None
            return 0

    monkeypatch.setattr(plate_metal, "_lut", transient_table)
    monkeypatch.setattr(plate_metal, "library", Probe)
    plate_metal.display(np.ones((1, 1, 4), np.float16), True)


@gpu
@pytest.mark.parametrize("shape", [(3, 2, 15, 13), (8, 1, 3), (6, 71, 1920), (1, 129, 33)])
def test_depth_boundaries(shape):
    z = np.zeros(shape, np.float32)
    layers = z.reshape(-1, *shape[-2:])
    for i, plane in enumerate(layers):
        plane[0, 0] = -0.0
        if not i:
            continue
        plane[-1, -1] = np.float32(1e-16)
        if i % 2 == 0:
            plane[0, 1] = np.nan
        if i % 3 == 0:
            plane[:, :] = 3
    boxes, ms = plate_metal.depth_bounds(z)
    assert ms >= 0
    for plane, box in zip(layers, boxes.reshape(-1, 4), strict=True):
        y, x = np.nonzero(plane)
        if len(x):
            assert box.tolist() == [x.min(), y.min(), x.max() + 1, y.max() + 1]
        else:
            assert not box[2] and not box[3]


@gpu
def test_rgb12_encode_and_quality(tmp_path):
    import subprocess

    from PIL import Image

    from astrally.finish import render
    from astrally.finish.storage import write

    caps = subprocess.check_output(["ffmpeg", "-hide_banner", "-h", "encoder=libx265"])
    if b"gbrp12le" not in caps:
        pytest.skip("12-bit HEVC encoder required")
    rng = np.random.default_rng(223)
    for i in range(5):
        pixels = (
            rng.integers(256, size=(64, 96, 3), dtype=np.uint8)
            if i < 4
            else np.zeros((64, 96, 3), np.uint8)
        )
        Image.fromarray(pixels).save(tmp_path / f"{i}.png")
    spec = tmp_path / "edit.json"
    clip = dict(
        id="angle", start=0, end=5, nodes=[dict(id="input", op="source", source="{frame}.png")]
    )
    write(spec, dict(fps="24", size=[96, 64], clips=[clip], black=[dict(start=4, end=5)]))
    take, package = tmp_path / "take", tmp_path / "package"
    render.run(spec, take)
    row = delivery.candidate(take, package, ["hevc-rgb12"], metal=True)
    assert row["conversion"] == "lispect-metal"
    decoded = delivery.verify(take, package, quality=True)["profiles"]["hevc-rgb12"]
    assert decoded["frames"] == 5 and decoded["pixel"] == "gbrp12le"
    assert decoded["quality"]["peak_rgb_error_16bit"] <= 16
    from astrally.movie.project import read_json

    receipt = read_json(package / "report.json")
    assert len(receipt["display_sha256"]) == 64
    write(package / "report.json", dict(receipt, display_sha256="0" * 64))
    with pytest.raises(ValueError, match="CPU and Metal"):
        delivery.verify(take, package)
    with pytest.raises(ValueError, match="software"):
        delivery.candidate(take, tmp_path / "invalid", ["hevc-rgb12"], hardware=True)
