"""Registered light masks, staggered pattern reconstruction and unknown texture controls."""

import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.creation import Creation, PixelSource
from astrally.direct.pixel_stack import review
from astrally.direct.scene_infer import infer
from astrally.direct.surface_recovery import light_pass, motif
from astrally.movie.project import read_json, sha256

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "clang", "z3")),
    reason="requires Lispect, Z3 and Clang",
)


def case(folder, kind):
    # Withhold the unoccluded surface. Three different light colours, soft
    # falloff and additive linear irradiance create a non-neutral overlap.
    y, x = np.indices((300, 480))
    u = (x - 12 * (y // 24)) % 32 - 16
    v = y % 24 - 12
    d = abs(u) + abs(v)
    if kind == "weave":
        palette = np.array(
            [[42, 73, 98], [218, 169, 77], [197, 225, 207], [24, 48, 70], [88, 151, 158]], "u1"
        )
        base = palette[
            np.select([d < 5, d < 8, d < 10, (abs(u) * 3 + abs(v) * 4) % 24 <= 4], [1, 0, 2, 4], 3)
        ]
    elif kind == "plain":
        base = np.full((*x.shape, 3), [140, 185, 198], "u1")
    else:
        base = np.random.default_rng(33).integers(50, 215, (*x.shape, 3), dtype="u1")
    a, b = x - 240, y - 164
    disc = a * a + b * b < 53**2
    powers = np.array([[0.46, 0.28, 0.19], [0.23, 0.37, 0.41], [0.14, 0.19, 0.23]])
    spec = dict(ambient=[0.17, 0.16, 0.17], lights={})
    masks = []
    for i, (dx, dy, r) in enumerate([(-100, 36, 16), (126, 22, 18), (6, 52, 11)]):
        t = np.clip((a * dx + (b - 53) * dy) / (dx * dx + dy * dy), 0, 1)
        mask = np.rint(255 * np.exp(-((a - dx * t) ** 2 + (b - 53 - dy * t) ** 2) / r**2)).astype(
            "u1"
        )
        mask[disc] = 0
        name = f"pass{i}"
        Image.fromarray(mask).save(folder / f"{name}.png")
        spec["lights"][name] = dict(rgb=powers[i].tolist(), shadow=name + ".png")
        masks.append(mask)
    masks = np.stack(masks, axis=2)
    brightness = spec["ambient"] + (1 - masks / 255) @ powers
    # Independent forward display transform.
    lit = ((base / 255 + 0.055) / 1.055) ** 2.4 * brightness
    rgb = np.where(lit <= 0.0031308, 12.92 * lit, 1.055 * lit ** (1 / 2.4) - 0.055)
    flat = np.rint(255 * rgb).astype("u1")
    flat[disc] = [215, 47, 67]
    Image.fromarray(flat).save(folder / "flat.png")
    (folder / "lights.json").write_text(json.dumps(spec))
    return base, flat, disc, masks


def rgb(path):
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))


@pytest.mark.parametrize("kind", ["weave", "plain", "grain"])
def test_automatic_separation_and_shadows(tmp_path, kind):
    base, flat, disc, masks = case(tmp_path, kind)
    out = tmp_path / "study"
    pin = sha256(tmp_path / "flat.png")
    r = infer(PixelSource(image="flat.png"), {}, None, tmp_path, out, probes=[(240, 164)])
    assert sha256(tmp_path / "flat.png") == pin
    assert r["visual_review"] == "pending"
    assert r["shadow"]["mode"] == "directional"
    assert len(r["lighting"]["directions_degrees"]) == 3
    relit = rgb(out / "relit.png")
    observed = rgb(out / "observed/composite.png")
    np.testing.assert_array_equal(observed, flat)
    only = rgb(out / "illumination.png")
    np.testing.assert_array_equal(only[disc], flat[disc])
    outside = (~disc) & (~masks.any(2))
    np.testing.assert_array_equal(only[outside], flat[outside])
    np.testing.assert_array_equal(relit[outside], flat[outside])
    if kind == "plain":
        assert r["pattern"] is None
        np.testing.assert_array_equal(relit, base)
    else:
        with np.load(out / "estimates.npz") as fields:
            sample = fields["pattern_sample"]
            indices = sample[sample >= 0]
            np.testing.assert_array_equal(sample >= 0, disc)
            assert not disc.ravel()[indices].any()
            if kind == "weave":
                assert r["pattern"]["mode"] == "lattice"
                assert (fields["pattern_support"][disc] >= 3).all()
                np.testing.assert_array_equal(relit[disc], base[disc])
                assert abs(relit.astype(int) - base).max() <= 1
            else:
                assert r["pattern"]["mode"] == "patches"
                np.testing.assert_array_equal(relit[sample >= 0], flat.reshape(-1, 3)[indices])
                assert abs(relit[disc].std() - base[disc].std()) < 4
                m = masks.any(2)
                assert (
                    abs(only[m].astype(int) - base[m]).mean()
                    < 0.5 * abs(flat[m].astype(int) - base[m]).mean()
                )
    replay = tmp_path / "replay"
    target = out / r["proposal"]["relit_recipe"]
    review(Creation.model_validate(read_json(target)), target.parent, replay)
    np.testing.assert_array_equal(rgb(replay / "composite.png"), relit)


@pytest.mark.usefixtures("standalone_install")
def test_per_light_cli_and_overlap(tmp_path):
    base, flat, disc, masks = case(tmp_path, "weave")
    out = tmp_path / "lit"
    args = [
        sys.executable,
        "-m",
        "astrally.cli",
        "--json",
        "create-3d",
        tmp_path / "flat.png",
        "--infer",
        out,
        "--lights",
        tmp_path / "lights.json",
        "--probe",
        "240",
        "164",
    ]
    r = json.loads(subprocess.check_output(args, text=True))["inference"]
    overlap = (masks > 0).sum(2)
    assert r["lighting"]["overlap_pixels"] == int((overlap > 1).sum()) > 0
    assert r["shadow"]["mode"] == "light_passes"
    assert r["probes"][0]["method"] == "pattern"
    assert r["probes"][0]["lights_blocked"] == 0
    with np.load(out / "estimates.npz") as fields:
        np.testing.assert_array_equal(fields["light_overlap"], overlap)
        assert not fields["light_unsupported"].any()
    restored = rgb(out / "illumination.png")
    np.testing.assert_array_equal(restored[overlap == 0], flat[overlap == 0])
    assert abs(restored.astype(int) - base)[overlap > 1].max() <= 2
    np.testing.assert_array_equal(rgb(out / "relit.png")[disc], base[disc])
    for name, pin in r["sha256"].items():
        assert sha256(out / name) == pin


def test_complete_occlusion_and_transparency_are_not_inverted(tmp_path):
    rgba = np.full((3, 4, 4), [14, 27, 46, 255], "u1")
    rgba[:, 1, 3] = 90
    lights = {}
    for i in range(2):
        mask = np.full((3, 4), 255, "u1")
        mask[:, 2:] = 128
        Image.fromarray(mask).save(tmp_path / f"p{i}.png")
        lights[f"lamp{i}"] = dict(rgb=[1, 1, 1], shadow=f"p{i}.png")
    path = tmp_path / "lights.json"
    path.write_text(json.dumps(dict(ambient=[0] * 3, lights=lights)))
    result, count, invalid, _ = light_pass(path, tmp_path, tmp_path / "output", rgba)
    assert invalid[:, 0].all() and not invalid[:, 1:].any()
    np.testing.assert_array_equal(result[:, :2], rgba[:, :2])
    assert (result[:, 2:, :3] > rgba[:, 2:, :3]).all()
    assert (count[:, 1] == 0).all()
    Image.new("L", (3, 4)).save(tmp_path / "p1.png")
    with pytest.raises(ValueError, match="registered"):
        light_pass(path, tmp_path, tmp_path / "bad", rgba)
    Image.new("RGB", (4, 3)).save(tmp_path / "p1.png")
    with pytest.raises(ValueError, match="grayscale"):
        light_pass(path, tmp_path, tmp_path / "bad", rgba)


def test_protected_marks_and_non_repeating_refusal(tmp_path):
    base, flat, disc, masks = case(tmp_path, "weave")
    # A dark unrelated island away from the shadows must not be relit.
    flat[86:100, 130:150] //= 2
    Image.fromarray(flat).save(tmp_path / "flat.png")
    out = tmp_path / "marks"
    infer(PixelSource(image="flat.png"), {}, None, tmp_path, out)
    np.testing.assert_array_equal(rgb(out / "relit.png")[86:100, 130:150], flat[86:100, 130:150])
    a = np.random.default_rng(100).integers(0, 256, (110, 180, 4), dtype="u1")
    a[..., 3] = 255
    assert motif(a, a[..., 3] > 0) is None
