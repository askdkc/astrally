"""Check inference against withheld surfaces, not only a recomposed input."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.creation import Creation, PixelSource
from astrally.direct.scene_infer import _order, infer
from astrally.mcp import check_file
from astrally.movie.project import read_json, sha256

native = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "clang", "z3")),
    reason="needs the verified Lispect library",
)


def cli(*args, code=0):
    proc = subprocess.run(
        [sys.executable, "-m", "astrally.cli", "--json", "create-3d", *args],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == code, proc.stdout + proc.stderr
    return json.loads(proc.stderr if code else proc.stdout)


@pytest.mark.usefixtures("standalone_install")
def test_plan_without_render_or_compiler(tmp_path, monkeypatch):
    monkeypatch.setenv("LISPECT", "/missing")
    plan = cli(tmp_path / "absent.png", "--plan")["pixel_plan"]["inference"]
    assert "--infer" in plan["tool"]
    recipe = tmp_path / "parts.json"
    recipe.write_text(
        json.dumps(
            dict(
                version="astrally.creation/1",
                parts={"wheel": {"kind": "prop"}},
                pixel_layers=[dict(part="wheel", rgba="a.png", visible_only=True)],
            )
        )
    )
    assert check_file(recipe)["pixel_plan"]["inference"] == plan
    Image.new("RGB", (16, 8), "red").save(tmp_path / "flat.png")
    out = tmp_path / "bad"
    assert not cli(tmp_path / "flat.png", "--infer", out, code=2)["success"]
    assert not out.exists()


def plate():
    y, x = np.indices((97, 161))
    base = np.full((*x.shape, 4), 255, np.uint8)
    base[..., 0], base[..., 1], base[..., 2] = 22 + x, 40 + y, 125 + y
    disc = (x - 80) ** 2 + (y - 49) ** 2 <= 25**2
    visible = base.copy()
    visible[disc] = [220, 33, 13, 255]
    return base, disc, visible


@native
@pytest.mark.usefixtures("standalone_install")
def test_withheld_gradient_and_silhouette(tmp_path):
    base, disc, visible = plate()
    source = tmp_path / "test.png"
    Image.fromarray(visible).save(source)
    pin = sha256(source)
    out = tmp_path / "new"
    report = cli(source, "--infer", out, "--probe", "80", "49")["inference"]
    assert report["visual_review"] == "pending"
    assert report["backend"] == "lispect" and report["estimated"]
    assert report["parts"][report["focus"]]["meaning"]["label"] == "round_object"
    assert report["parts"][report["probes"][0]["behind"]]["role"] == "backdrop"
    assert report["probes"][0]["method"] == "two_sided"
    with Image.open(out / "restored.png") as image:
        np.testing.assert_array_equal(np.asarray(image), base)
    with np.load(out / "estimates.npz") as fields:
        assert np.all(fields["method"][disc] == 2)
        assert np.all(fields["method"][~disc] == 0)
        z = fields["depth_relative"]
        assert z[49, 80] < z[49, 104] < z[0, 0]
        assert np.all((z > 0) & (z < 1))
    with np.load(out / "observed/front.npz") as fields:
        assert "depth_m" not in fields and "depth_relative" not in fields
    assert sha256(source) == pin
    assert all(sha256(out / name) == digest for name, digest in report["sha256"].items())
    replay = tmp_path / "repeat"
    cli(out / "observed/parts.json", "--infer", replay, "--focus", report["focus"])
    for name in ("restored.png", "roles.png", "depth.png", "underlay.png"):
        assert sha256(replay / name) == sha256(out / name)
    proposal = out / report["proposal"]["recipe"]
    assert check_file(proposal)["pixel_plan"]["estimated"]
    assert report["proposal"]["restored_pixels"] == int(disc.sum())
    cli(proposal, "--pixels", tmp_path / "edit")
    assert sha256(tmp_path / "edit/composite.png") == sha256(out / "restored.png")
    assert not cli(proposal, "--infer", tmp_path / "recycle", code=2)["success"]
    assert not (tmp_path / "recycle").exists()
    assert not cli(source, "--infer", out, code=2)["success"]


@native
def test_hidden_middle_layer_and_far_plane(tmp_path):
    y, x = np.indices((100, 160))
    back = np.full((100, 160, 4), [4, 35, 95, 255], "u1")
    middle = (x >= 34) & (x < 126) & (y >= 18) & (y < 83)
    near = (x >= 70) & (x < 86) & (y >= 25) & (y < 72)
    back[middle] = [100, 134, 156, 255]
    flat = back.copy()
    flat[near] = [255, 203, 12, 255]
    Image.fromarray(flat).save(tmp_path / "art.png")
    spec = PixelSource(image="art.png", seeds={"handle": [[72, 40]], "board": [[40, 40]]})
    parts = Creation(
        version="astrally.creation/1",
        parts={"board": {"kind": "prop"}, "handle": {"kind": "accessory"}},
    ).parts
    report = infer(spec, parts, None, tmp_path, tmp_path / "out", focus="handle")
    assert report["parts"]["handle"]["meaning"]["basis"] == "authored"
    with np.load(tmp_path / "out/estimates.npz") as data:
        z = data["depth_relative"]
        assert z[40, 72] < z[40, 40] < z[0, 0]
        assert np.all(data["behind_id"][near] == report["part_ids"]["board"])
        assert np.all(data["behind_id"][middle & ~near] == report["part_ids"]["region_001"])
    with Image.open(tmp_path / "out/restored.png") as image:
        np.testing.assert_array_equal(np.asarray(image), back)


@native
@pytest.mark.usefixtures("standalone_install")
def test_named_appearance_match_and_ambiguity(tmp_path):
    _, disc, visible = plate()
    Image.fromarray(visible).save(tmp_path / "flat.png")
    sample = np.zeros_like(visible)
    sample[np.roll(disc, 4, axis=1)] = [217, 33, 18, 255]
    Image.fromarray(sample).save(tmp_path / "wheel.png")
    path = tmp_path / "library.json"
    for labels, expected in [(("wheel",), "example"), (("wheel", "badge"), "shape_and_context")]:
        path.write_text(
            json.dumps(
                dict(
                    version="astrally.creation/1",
                    parts={name: dict(kind="mechanical") for name in labels},
                    pixel_layers=[
                        dict(part=name, rgba="wheel.png", visible_only=True) for name in labels
                    ],
                )
            )
        )
        result = cli(tmp_path / "flat.png", "--infer", tmp_path / expected, "--examples", path)[
            "inference"
        ]
        meaning = result["parts"][result["focus"]]["meaning"]
        assert meaning["basis"] == expected
        if expected == "example":
            assert meaning["label"] == "wheel" and meaning["kind"] == "mechanical"
    with pytest.raises(ValueError, match="fresh"):
        infer(PixelSource(image="flat.png"), {}, None, tmp_path, tmp_path / "example")


@native
@pytest.mark.parametrize("size", [(1, 1), (17, 1), (1, 8), (27, 35)])
def test_no_samples_across_transparency_or_without_support(tmp_path, size):
    image = np.zeros((*size, 4), np.uint8)
    image[0, 0] = [60, 20, 30, 255]
    image[-1, -1] = [200, 240, 10, 255]
    Image.fromarray(image).save(tmp_path / "s.png")
    out = tmp_path / "infer"
    infer(PixelSource(image="s.png"), {}, None, tmp_path, out)
    with np.load(out / "estimates.npz") as f:
        assert not f["method"].any() and not f["behind_id"].any()
        assert not f["depth_valid"][image[..., 3] == 0].any()
    with Image.open(out / "underlay.png") as im:
        assert not np.asarray(im).any()


@native
def test_cyclic_evidence_retains_strongest_edges():
    votes = np.zeros((256, 256), np.uint32)
    votes[1, 2], votes[2, 3], votes[3, 1] = 30, 40, 7
    rows = {i: dict(prior=-i) for i in range(1, 4)}
    assert _order(rows, votes) == ([1, 2, 3], [[3, 1, 7]])


@native
def test_mixed_scene_has_distinct_planes_and_preserves_known_pixels(tmp_path):
    root = Path(__file__).resolve().parents[1] / "docs/assets/color-quality"
    out = tmp_path / "cg"
    r = infer(
        PixelSource(image="standard.png"),
        {},
        None,
        root,
        out,
        probes=[(500, 340), (500, 425), (710, 320)],
    )
    parts = r["parts"]
    assert parts[r["focus"]]["role"] == "round_object"
    assert parts[r["probes"][0]["behind"]]["role"] == "backdrop"
    assert parts[r["probes"][1]["behind"]]["role"] == "support"
    assert parts[r["probes"][2]["part"]]["role"] == "column"
    with np.load(out / "observed/front.npz") as observed, np.load(out / "estimates.npz") as est:
        focus = r["part_ids"][r["focus"]]
        others = (observed["part_id"] != focus) & (
            observed["part_id"] != r["part_ids"][r["residual"]]
        )
        assert np.all(est["fill_owner"][others] != focus)
        assert np.all(est["method"][observed["part_id"] == focus] > 0)
        with (
            Image.open(out / "observed/composite.png") as orig,
            Image.open(out / "restored.png") as new,
        ):
            np.testing.assert_array_equal(np.asarray(orig)[others], np.asarray(new)[others])
            # The smooth backdrop should not contain spokes through the hole centre.
            patch = np.asarray(new)[295:380, 420:580, :3].astype(int)
            assert np.abs(np.diff(patch, axis=1)).max() < 8
    assert read_json(out / "report.json")["estimated"]
