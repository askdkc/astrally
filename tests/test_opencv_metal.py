"""OpenCV Metal transform and exact distance checks against the portable paths."""

import numpy as np
import pytest
from PIL import Image, ImageOps

from astrally.production import contours, opencv_accel


@pytest.fixture(scope="module")
def bridge():
    if not opencv_accel.probe():
        pytest.skip("build astrally.production.opencv_accel with an OpenCV Metal device")


@pytest.mark.parametrize("tag", range(2, 9))
@pytest.mark.parametrize("shape", [(259, 263), (257, 271, 3)])
def test_orientation(bridge, tag, shape):
    pixels = np.random.default_rng(72).integers(0, 256, shape, dtype=np.uint8)
    image = Image.fromarray(pixels)
    image.getexif()[274] = tag
    expected = np.asarray(ImageOps.exif_transpose(image))
    np.testing.assert_array_equal(opencv_accel.orient(pixels, tag), expected)


def test_transpose_for_distant_contours(bridge):
    mask = np.zeros((231, 307), dtype=bool)
    mask[22:49, 81:117] = True
    mask[0, -1] = True
    mask[-1, 0] = True
    indices = np.arange(0, mask.size, 17)
    np.testing.assert_array_equal(
        opencv_accel.distances(mask, indices), contours._distances(mask, indices)
    )
    other = np.roll(mask, 115, axis=0)
    assert contours._mean_distance(mask, other, device="metal") == contours._mean_distance(
        mask, other, device="cpu"
    )


def test_optional_bridge_absent(monkeypatch):
    monkeypatch.setattr(opencv_accel, "_installed", lambda: None)
    assert opencv_accel.probe() is None
    assert opencv_accel.orient(np.zeros((10, 11), np.uint8), 6) is None
    assert opencv_accel.distances(np.ones((300, 300), bool), np.arange(20)) is None


def test_selected_bridge_cannot_silently_fall_back(tmp_path, monkeypatch):
    bridge = tmp_path / "opencv.dylib"
    monkeypatch.setattr(opencv_accel, "_path", lambda: bridge)
    monkeypatch.setattr(opencv_accel, "probe", lambda: None)
    assert opencv_accel.contour_backend("auto") == "cpu"
    bridge.touch()
    assert opencv_accel.contour_backend("cpu") == "cpu"
    for device in ("auto", "metal"):
        with pytest.raises(ValueError, match="working OpenCV Metal bridge"):
            opencv_accel.contour_backend(device)


def test_head_fields_sample_signed_distances_on_small_crops(bridge):
    from astrally.face.head_contour import distances

    labels = np.ones((28, 36), np.uint8)
    labels[10:22, 10:24] = 2
    rows = np.array([[9, 10, 9], [8, 13, 9]])
    cols = np.array([[9, 10, 9], [8, 13, 10]])
    fields = distances(labels, backend="opencv-metal")
    expected = [[np.sqrt(2), -1, np.sqrt(2)], [np.sqrt(8), -4, 1]]
    np.testing.assert_allclose(fields[2][rows, cols], expected)


def test_reconstruction_uses_metal_contours_for_vertex_repair(bridge, tmp_path, monkeypatch):
    from test_reconstruct import fixture

    from astrally.movie.project import read_json
    from astrally.production import reconstruct

    sample = opencv_accel.signed_distances
    calls = []

    def record(mask, y, x):
        result = sample(mask, y, x)
        calls.append(result.size)
        return result

    monkeypatch.setattr(opencv_accel, "signed_distances", record)
    lock, setup, out = fixture(tmp_path, ring=False)
    result = reconstruct.reconstruct(lock, setup, out, contour_device="metal")
    assert result["contour_backend"] == "opencv-metal"
    initial = read_json(out / "part/r000000/report.json")
    trial = read_json(out / "part/r000001/report.json")
    assert trial["method"].endswith("contours=opencv-metal")
    assert calls and trial["accepted"] and initial["minimum"] < 0.9 <= trial["minimum"]
    assert min(result["subjects"]["part"]["scores"].values()) == trial["minimum"]
    assert reconstruct.reconstruct(lock, setup, out) == result
    with pytest.raises(ValueError, match="Different contour backend"):
        reconstruct.reconstruct(lock, setup, out, contour_device="cpu")


@pytest.mark.parametrize("portable", [False, True])
def test_costume_diff(monkeypatch, portable):
    if portable:
        monkeypatch.setattr(opencv_accel, "_library", lambda: None)
    a = np.zeros((47, 71, 4), np.uint8)
    b = a.copy()
    for channel in range(4):
        b.fill(0)
        assert opencv_accel.costume_diff(a, b)[:2] == (0, None)
        b[-1, -1, channel] = 1
        assert opencv_accel.costume_diff(a, b)[:2] == (1, [70, 46, 71, 47])
        b[0, 0] = 255
        assert opencv_accel.costume_diff(a[:, ::2], b[:, ::2])[:2] == (2, [0, 0, 36, 47])
    with pytest.raises(ValueError):
        opencv_accel.costume_diff(a, b[:-1])
