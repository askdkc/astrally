"""Visible ownership must be correct independently of exact image replay."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.creation import Creation, PixelSource, plan, stage
from astrally.direct.part_split import _components, _decode, separate
from astrally.direct.pixel_stack import review
from astrally.mcp import check_file
from astrally.movie.project import read_json, sha256

native = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "z3", "clang")),
    reason="requires Lispect, Z3 and Clang",
)
ASSETS = Path(__file__).resolve().parents[1] / "docs/assets/color-quality"


def cli(*args, code=0):
    proc = subprocess.run(
        [sys.executable, "-m", "astrally.cli", "--json", "create-3d", *args],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == code, proc.stdout + proc.stderr
    return json.loads(proc.stdout if code == 0 else proc.stderr)


@pytest.mark.usefixtures("standalone_install")
def test_plan_without_image_or_lispect(tmp_path, monkeypatch):
    monkeypatch.setenv("LISPECT", "/missing")
    path = tmp_path / "parts.json"
    doc = dict(
        version="astrally.creation/1",
        parts={"lock": {"kind": "hair"}},
        pixel_source={"image": "flat.png", "seeds": {"lock": [[4, 3]]}},
    )
    path.write_text(json.dumps(doc))
    result = cli(path, "--plan")["pixel_plan"]
    assert result == check_file(path)["pixel_plan"]
    assert "separate" in result["tool"]
    assert cli(tmp_path / "flat.jpg", "--plan", "--edge", "3")["pixel_plan"]["source"]["edge"] == 3
    assert len(list(tmp_path.iterdir())) == 1
    doc["pixel_source"]["seeds"] = {"unknown": [[4, 3]]}
    with pytest.raises(ValueError, match="drawable"):
        Creation.model_validate(doc)


@native
@pytest.mark.usefixtures("standalone_install")
def test_cli_round_trip_exclusive_visible_planes(tmp_path):
    # The same colour on disconnected islands stays separate. A diagonal
    # corner is not a shared edge. Hidden RGB must survive, without a hit.
    flat = tmp_path / "flat.png"
    pixels = np.full((7, 8, 4), [211, 57, 9, 0], "u1")
    pixels[0:3, :3] = [210, 90, 25, 128]
    pixels[3:6, 3:6] = [210, 90, 25, 128]
    pixels[:, 6] = [32, 14, 201, 255]
    Image.fromarray(pixels).save(flat)
    digest = sha256(flat)
    out, replay = tmp_path / "layers", tmp_path / "inspect"
    report = cli(flat, "--separate", out)["separation"]
    assert sha256(flat) == report["source_sha256"] == digest
    assert report["components"] == len(report["regions"]) == 3
    assert report["comparison"]["exact"] and report["visual_review"] == "pending"
    assert all(sha256(out / k) == v for k, v in report["sha256"].items())
    spec = Creation.model_validate(read_json(out / "parts.json"))
    assert all(p.visible_only and p.depth_m is None for p in spec.pixel_layers)
    assert plan(spec)["parts"]["region_001"]["geometry"] == "Unassigned"
    with pytest.raises(ValueError, match="geometry owner"):
        stage(spec, out, tmp_path, 30)
    with np.load(out / "front.npz") as fields:
        assert set(fields.files) == {"layer_id", "part_id"}
        ids = fields["part_id"]
        assert ids[0, 0] and ids[3, 3] and ids[0, 0] != ids[3, 3]
        assert np.all(ids[:, 6] == ids[0, 6]) and ids[0, 6] != ids[0, 0]
        np.testing.assert_array_equal(ids != 0, pixels[..., 3] != 0)
    check = cli(
        out / "parts.json",
        "--pixels",
        replay,
        "--reference",
        "source.png",
        "--probe",
        "0",
        "0",
        "--probe",
        "7",
        "0",
        "--focus",
        "region_001",
    )["pixels"]
    assert check["comparison"]["changed_pixels"] == 0
    assert check["probes"][0]["hits"][0]["depth_m"] is None
    assert check["probes"][1]["hits"] == []
    with Image.open(replay / "only.png") as im:
        assert np.count_nonzero(np.asarray(im)[..., 3]) == 9
    with Image.open(replay / "without.png") as im:
        assert np.count_nonzero(np.asarray(im)[..., 3]) == 16
    assert not cli(flat, "--separate", out, code=2)["success"]
    # Simulate overlapping edits. No invented z or silent overpaint.
    spec.pixel_layers[1].rgba = spec.pixel_layers[0].rgba
    with pytest.raises(ValueError, match="Overlapping"):
        review(spec, out, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


@native
@pytest.mark.usefixtures("standalone_install")
def test_named_fragments_and_residual(tmp_path):
    rgba = np.array([[[v, 0, 0, 255] for v in [20, 90, 20, 230, 11, 210]]], "u1")
    Image.fromarray(rgba).save(tmp_path / "art.png")
    path = tmp_path / "parts.json"
    doc = dict(
        version="astrally.creation/1",
        parts={"trim": {"kind": "accessory"}},
        pixel_source=dict(image="art.png", edge=0, max_parts=2, seeds={"trim": [[0, 0], [2, 0]]}),
    )
    path.write_text(json.dumps(doc))
    out = tmp_path / "layers"
    report = cli(path, "--separate", out)["separation"]
    assert report["residual"] == "unassigned"
    assert report["regions"]["trim"]["pixels"] == 2
    assert report["regions"]["unassigned"]["pixels"] == 4
    assert read_json(out / "parts.json")["parts"]["trim"]["kind"] == "accessory"
    with Image.open(out / "regions.png") as image:
        assert np.asarray(image).tolist() == [[1, 2, 1, 2, 2, 2]]
    with np.load(out / "front.npz") as fields:
        assert fields["part_id"].tolist() == [[1, 2, 1, 2, 2, 2]]


@native
def test_cg_auto_threshold_keeps_objects_distinct():
    # These assertions use known landmarks on two independent rendered stills.
    spec = PixelSource(image="standard.png")
    image = _decode(ASSETS / spec.image)
    regions, edge = _components(image, spec)
    points = [(500, 340), (278, 156), (277, 283), (710, 323), (476, 529), (62, 74)]
    assert len({regions[y, x] for x, y in points}) == len(points)
    assert regions[340, 500] == regions[270, 546] == regions[420, 496]
    assert regions[283, 277] == regions[411, 214]
    assert 48000 < (regions == regions[340, 500]).sum() < 53000
    assert 3 <= edge <= 32
    panels, _ = _components(_decode(ASSETS / "materials.png"), spec)
    assert panels[598, 300] != panels[525, 500]
    assert panels[598, 300] == panels[620, 344]


@native
def test_explicit_edges_match_independent_flood_fill():
    rng = np.random.default_rng(1451)
    for h, w in [(1, 1), (1, 19), (19, 1), (17, 35)]:
        rgba = rng.integers(0, 256, (h, w, 4), dtype=np.uint8)
        rgba[::3, ::4, 3] = 0
        for edge in [0, 60, 130, 255]:
            labels, used = _components(rgba, PixelSource(image="f.png", edge=edge, min_area=1))
            assert used == edge
            remaining = set(zip(*np.nonzero(rgba[..., 3]), strict=True))
            seen = set()
            while remaining:
                start = remaining.pop()
                stack = [start]
                value = labels[start]
                assert value and value not in seen
                seen.add(value)
                while stack:
                    y, x = stack.pop()
                    assert labels[y, x] == value
                    for point in [(y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)]:
                        if point in remaining:
                            diff = np.abs(rgba[y, x].astype(int) - rgba[point])
                            if max(*diff[:3], diff[3] // 4) <= edge:
                                remaining.remove(point)
                                stack.append(point)


@native
def test_bad_seeds_and_empty_input_never_publish(tmp_path):
    image = tmp_path / "flat.png"
    Image.new("RGBA", (2, 2)).save(image)
    out = tmp_path / "bad"
    with pytest.raises(ValueError, match="No visible"):
        separate(PixelSource(image=image.name), {}, tmp_path, out)
    Image.new("RGB", (2, 2), "red").save(image)
    for seeds in [{"p": [[2, 0]]}, {"p": [[0, 0]], "q": [[0, 1]]}]:
        with pytest.raises(ValueError, match="seed"):
            separate(PixelSource(image=image.name, seeds=seeds), {}, tmp_path, out)
    assert not out.exists()


@native
@pytest.mark.usefixtures("standalone_install")
def test_jpeg_decoded_reference_and_no_compiler_fallback(tmp_path, monkeypatch):
    photo = tmp_path / "photo.jpeg"
    Image.new("RGB", (11, 7), "tomato").save(photo)
    result = cli(photo, "--separate", tmp_path / "split")["separation"]
    assert result["components"] == 1 and result["comparison"]["exact"]
    monkeypatch.setenv("LISPECT", "/missing")
    assert "Lispect unavailable" in cli(photo, "--separate", tmp_path / "no", code=2)["error"]
    assert not (tmp_path / "no").exists()
