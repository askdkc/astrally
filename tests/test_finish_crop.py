"""Real Lispect, independently computed geometry and saved 16-bit output."""

import argparse
import os
import shutil

import numpy as np
import pytest

from astrally.finish import cli, crop, crop_native
from astrally.movie.project import read_json, sha256

cv = pytest.importorskip("cv2")
pytestmark = pytest.mark.skipif(
    not (
        shutil.which(os.getenv("LISPECT", "lispect"))
        and shutil.which("z3")
        and (shutil.which("clang") or shutil.which("cc"))
    ),
    reason="Requires the Lispect shared backend, Z3 and C compiler",
)


def args(*items):
    parser = argparse.ArgumentParser()
    cli.register(parser.add_subparsers())
    return parser.parse_args(["finish", "crop", *map(str, items)])


def rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_real_compiled_coverage_hole_and_clipped_fraction():
    paths = [rect(-0.5, -0.5, 4, 4), rect(0.5, 0.5, 2, 2)]
    t = np.eye(2, 3)
    t[0, 2] = 0.375
    alpha = crop.coverage((4, 4), paths, t, 16)
    np.testing.assert_allclose(
        alpha,
        [[0.625, 1, 1, 1], [0.625, 0.375, 0, 0.625], [0.625, 0.375, 0, 0.625], [0.625, 1, 1, 1]],
    )
    assert crop_native.backend()["name"] == "lispect"


def test_identity_16bit_and_no_overwrite(tmp_path):
    rgb = np.random.default_rng(1).integers(0, 65536, (13, 23, 3), dtype=np.uint16)
    src = tmp_path / "input.png"
    assert cv.imwrite(str(src), rgb)
    folder = tmp_path / "take"
    a = args(src, folder, "--rect", 2, 3, 16, 7)
    report = crop.run(a)
    saved = cv.imread(str(folder / "crop.png"), -1)
    assert saved.dtype == np.uint16 and (saved[:, :, 3] == 65535).all()
    np.testing.assert_allclose(saved[:, :, :3], rgb[3:10, 2:18], atol=1, rtol=0)
    assert report["outputs"]["crop.png"] == sha256(folder / "crop.png")
    with pytest.raises(FileExistsError):
        crop.run(a)


def test_no_exterior_color_leaks_under_magnification():
    x = np.zeros((21, 24, 3), "f")
    x[:] = [0.7, 0, 0]
    x[5:15, 3:13] = [0, 0.5, 1]
    alpha = np.zeros(x.shape[:2], "f")
    alpha[5:15, 3:13] = 1
    params = np.array([[3.52, -0.12, 1.23], [0.13, 3.52, 2.17]])
    for opts in (dict(alpha=alpha), dict(contours=[rect(2.5, 4.5, 10, 10)])):
        fg, a = crop.extract(x, params, (90, 85), softness=0.6, **opts)
        assert np.max(fg[:, :, 0]) == 0
        assert np.max(abs(fg[:, :, 2] - a)) < 1.0e-5
        assert np.any((a > 0.15) & (a < 0.85))
        assert (a[:4] == 0).all()


def test_filter_against_independent_float_reference():
    values = np.random.default_rng(22).random((11, 18, 3))
    t = np.array([[1, 0, -6.25], [0, 1, -5.75]], float)
    p = crop_native.resample(values, t, (1, 1))[0, 0]

    def kernel(x):
        y = np.sinc(x) * np.sinc(x / 4)
        return y / y.sum()

    weights = np.outer(kernel(np.arange(2, 10) - 5.75), kernel(np.arange(3, 11) - 6.25))
    expected = (weights[:, :, None] * values[2:10, 3:11]).sum((0, 1))
    neighbours = values[5:7, 6:8]
    np.testing.assert_allclose(
        p, np.clip(expected, neighbours.min((0, 1)), neighbours.max((0, 1))), atol=4.0e-6
    )


def test_grille_rim_erase_independent_of_new_contour(tmp_path):
    old = np.zeros((48, 64), "u1")
    cv.circle(old, (30, 23), 11, 255, -1)
    green = np.zeros((48, 64, 3), "u1")
    green[:, :, 1] = 255
    dirty = green.copy()
    cv.circle(dirty, (30, 23), 13, (0, 0, 255), -1)
    white = np.full_like(green, 255)
    for name, im in [("remove", old), ("before", dirty), ("clean", green), ("white", white)]:
        assert cv.imwrite(str(tmp_path / (name + ".png")), im)
    (tmp_path / "shape.json").write_text('{"paths":[[[25,8],[48,8],[48,32],[25,32]]]}')
    folder = tmp_path / "result"
    crop.run(
        args(
            tmp_path / "white.png",
            folder,
            "--contour",
            tmp_path / "shape.json",
            "--plate",
            tmp_path / "before.png",
            "--remove-mask",
            tmp_path / "remove.png",
            "--guard",
            4,
            "--clean",
            tmp_path / "clean.png",
        )
    )
    assert read_json(folder / "report.json")["estimated_background"] is False
    out = cv.imread(str(folder / "composite.png"), -1)
    assert np.all(out[:, :, 1] == 65535)
    assert (out[20, 20] == [0, 65535, 0]).all()
    assert (out[20, 35] == 65535).all()


def test_refine_keeps_other_parts_and_finds_subpixel_edge():
    img = np.zeros((32, 40, 3), "f")
    img[:, :17] = 1
    path = np.array([[21.0, y] for y in range(2, 27)] + [[4, 25], [4, 2]])
    points = crop.refine_paths(img, [path], [dict(first=0, last=24, radius=8, edge="falling")])[0]
    assert points[10, 0] == pytest.approx(16.5, abs=0.25)
    np.testing.assert_array_equal(points[24:], path[24:])
    np.testing.assert_array_equal(points[0], path[0])


def test_alpha_over_is_linear():
    a = np.full((2, 3), 0.5, "f")
    half = np.full((2, 3, 3), 0.5, "f")
    assert crop.over(half, a, np.zeros_like(half))[0, 0, 0] == pytest.approx(0.735357, abs=1.0e-6)


def test_singular_or_empty_rejected(tmp_path):
    image = np.ones((16, 16, 3), "f")
    with pytest.raises(ValueError, match="invertible"):
        crop.extract(image, np.zeros((2, 3)), (8, 8))
    src = tmp_path / "im.png"
    assert cv.imwrite(str(src), np.zeros((6, 6, 4), "u1"))
    with pytest.raises(ValueError, match="Empty"):
        crop.run(args(src, tmp_path / "out"))
    assert not (tmp_path / "out").exists()


def test_rect_protects_against_neighbouring_cel(tmp_path):
    img = np.zeros((12, 20, 3), np.uint8)
    img[:, :10] = [255, 0, 0]
    img[:, 10:] = [0, 255, 255]
    src = tmp_path / "atlas.png"
    assert cv.imwrite(str(src), img)
    out = tmp_path / "take"
    crop.run(args(src, out, "--rect", 10, 0, 10, 12, "--size", 115, 123))
    saved = cv.imread(str(out / "crop.png"), -1)
    assert (saved == [0, 65535, 65535, 65535]).all()
