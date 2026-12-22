"""Optical inference on CG, marked lookalikes and withheld shadow-free planes."""

import os
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.creation import Creation, PixelSource
from astrally.direct.optics import reflectors
from astrally.direct.pixel_stack import review
from astrally.direct.scene_infer import _leaf, _library, infer
from astrally.movie.project import read_json

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "clang", "z3")),
    reason="requires verified Lispect numeric kernels",
)


def test_two_mirror_spheres_and_independent_shadow(tmp_path):
    root = Path(__file__).resolve().parents[1] / "docs/assets/color-quality"
    out = tmp_path / "scene"
    report = infer(
        PixelSource(image="standard.png"),
        {},
        None,
        root,
        out,
        probes=[(741, 110), (726, 145), (315, 480), (322, 445)],
    )
    with np.load(out / "estimates.npz") as data, np.load(out / "observed/front.npz") as original:
        owner = data["surface_id"]
        assert owner[110, 741] == owner[145, 726] != owner[480, 315] == owner[445, 322]
        assert data["reflection"][110, 741] == 2
        assert data["reflection"][480, 315] == 3
        assert owner[110, 741] != original["part_id"][110, 741]
        assert data["role"][110, 741] == data["role"][480, 315] == 5
        for x, y, r in [(726, 143, 41), (333, 457, 34)]:
            sy, sx = np.ogrid[: owner.shape[0], : owner.shape[1]]
            disk = (sx - x) ** 2 + (sy - y) ** 2 <= r * r
            assert (owner[disk] == owner[y, x]).mean() > 0.98
        weight = data["shadow_weight"]
        assert not weight[465:508, 310:390].any()
        assert not weight[430:490, 660:740].any()
        assert np.all(weight[475:487, 485:540] > 0)
        assert weight.max() <= 256
    with Image.open(out / "restored.png") as before, Image.open(out / "relit.png") as after:
        old, new = np.asarray(before), np.asarray(after)
        np.testing.assert_array_equal(old[weight == 0], new[weight == 0])
        np.testing.assert_array_equal(old[..., 3], new[..., 3])
        assert new[475:487, 485:540, 1].mean() > 90
        assert old[475:487, 485:540, 1].mean() < 20
    proposal = out / report["proposal"]["relit_recipe"]
    review(Creation.model_validate(read_json(proposal)), proposal.parent, tmp_path / "check")
    with Image.open(tmp_path / "check/composite.png") as im:
        np.testing.assert_array_equal(im, new)


def test_flat_sheet_glints_and_protected_marks():
    ids = np.ones((56, 80), np.uint8)
    ids[6:48, 8:72] = 2
    ids[12:15, 15:24] = 3
    ids[23:26, 38:50] = 4
    rgba = np.array(
        [
            [0, 0, 0, 0],
            [5, 6, 7, 255],
            [94, 86, 110, 255],
            [250, 252, 250, 255],
            [220, 248, 255, 255],
        ],
        np.uint8,
    )[ids]
    owners = {"panel": 2, "logo": 3}
    surface, reflection, _ = reflectors(rgba, ids, owners, {"logo"}, 0, _library(), _leaf)
    assert (surface[ids == 3] == 3).all()
    assert (surface[ids == 4] == 2).all()
    assert (reflection[ids == 4] == 2).all()
    assert (reflection[ids == 3] == 0).all()


@pytest.mark.parametrize("case", ["hard", "soft", "mark", "lit"])
def test_known_shadow_free_receiver(tmp_path, case):
    y, x = np.indices((168, 230))
    clear = np.full((*x.shape, 4), [138, 172, 153, 255], "u1")
    flat = clear.copy()
    ball = (y - 71) ** 2 + (x - 119) ** 2 <= 40**2
    distance = ((x - 119) / 26) ** 2 + ((y - 114) / 6) ** 2
    if case == "hard":
        flat[distance < 1, :3] = [69, 86, 76]
    if case == "soft":
        gain = 1 - 0.66 * np.exp(-distance[..., None])
        flat[:, :, :3] = np.rint(clear[:, :, :3] * gain)
    if case == "mark":
        flat[distance < 1, :3] = [152, 43, 17]
    flat[ball] = [218, 24, 41, 255]
    Image.fromarray(flat).save(tmp_path / "input.png")
    out = tmp_path / "out"
    r = infer(PixelSource(image="input.png"), {}, None, tmp_path, out)
    with Image.open(out / "restored.png") as before, Image.open(out / "relit.png") as after:
        old, new = np.asarray(before), np.asarray(after)
        if case in ("mark", "lit"):
            np.testing.assert_array_equal(old, new)
            assert r["shadow"]["pixels"] == 0
        else:
            baseline = np.abs(old.astype(int) - clear).sum()
            error = np.abs(new.astype(int) - clear).sum()
            assert baseline > 0 and error * 500 < baseline
            np.testing.assert_array_equal(new[old[..., 1] == 172], old[old[..., 1] == 172])


def test_offset_shadow_fragments_on_ramps(tmp_path):
    # Compare the complete frame against the pre-shadow image, including
    # penumbra tails, islands and all unchanged receiver pixels.
    rng = np.random.default_rng(20261221)
    y, x = np.indices((256, 320))
    for r in range(35, 65):
        offset = int(rng.integers(-18, 19))
        width, height = r * rng.uniform(0.47, 0.80), r * rng.uniform(0.11, 0.21)
        loss, slope = rng.uniform(0.4, 0.7), rng.choice([0, 0.12, 0.18])
        clear = np.full((256, 320, 4), [106, 154, 173, 255], "u1")
        clear[..., :3] += np.rint(x[..., None] * slope).astype("u1")
        shadow = np.exp(-(((x - 152 - offset) / width) ** 2) - ((y - 109 - r - 4) / height) ** 2)
        obj = (x - 152) ** 2 + (y - 109) ** 2 <= r * r
        image = clear.copy()
        image[..., :3] = np.rint(clear[..., :3] * (1 - loss * shadow[..., None]))
        image[obj] = [207, 71, 34, 255]
        path = tmp_path / f"s{r}.png"
        Image.fromarray(image).save(path)
        out = tmp_path / f"pass-{r}"
        infer(PixelSource(image=path.name), {}, None, tmp_path, out)
        with Image.open(out / "relit.png") as relit:
            assert np.abs(np.asarray(relit).astype(int) - clear).max() <= 1
