"""Check the approval boundary, color references and exact Lispect reductions."""

import itertools
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.docs import japanimation
from astrally.docs.production import production_root
from astrally.production import color_quality as quality


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", "--json", "docs", "color-quality", *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.usefixtures("standalone_install")
def test_shared_guide_and_cel_handoffs():
    root = production_root()
    result = cli()
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["content"] == (root / "docs/ColorQuality.md").read_text()
    assert data["human_approval"] == "pending"
    assert "frame" not in data and "swatches" not in data
    for workflow in ["3D-CREATION-WORKFLOW", "JAPANIMATION-WORKFLOW"]:
        assert "ColorQuality.md" in (root / f"docs/{workflow}.md").read_text()
    folder = root / japanimation.REFERENCES
    assert "OKLCH" in japanimation.character_sheet(folder, "06")
    assert "palette" in japanimation.search(folder, "OKLCH")["techniques"]
    cards, docs = japanimation.lookup(folder, ids=["sequence-light"])
    assert "OKLCH" in cards["techniques"]["palette"]["手順"]
    assert "OKLCH" in docs["template"]


def test_palette_reference_and_neutral_hue():
    colors = ["#E9604d", "#A43442", "#691C2F", "#FEB598", "#000000", "#FFFFFF", "#808080"]
    rows = quality.report(swatches=colors)["swatches"]
    assert [row["srgb"] for row in rows] == [v.upper() for v in colors]
    # Independent comparison-board values from the approved research.
    for row, (lightness, c, h) in zip(
        rows[:4],
        [
            (0.65990, 0.17381, 30.28193),
            (0.49363, 0.14672, 17.21040),
            (0.35712, 0.10950, 10.02290),
            (0.83482, 0.09435, 42.55125),
        ],
        strict=True,
    ):
        assert row["oklch"] == pytest.approx({"L": lightness, "C": c, "h": h}, abs=0.00001)
    for row in rows[4:]:
        assert row["oklch"]["C"] == 0 and row["oklch"]["h"] is None
    assert rows[-1]["linear_srgb"] == pytest.approx([0.2158605] * 3)
    assert quality.swatch("#FF0000")["oklch"]["L"] == pytest.approx(0.62795536)


@pytest.mark.parametrize("values", [[], ["#FFF"], ["#123456FF"], ["#FFFFFF"] * 65, ["#FF00GG"]])
def test_reject_invalid_swatches(values):
    with pytest.raises(ValueError):
        quality.report(swatches=values)


def test_lispect_matches_independent_reference():
    if not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "clang", "z3")):
        pytest.skip("Requires Lispect, Clang and Z3")
    samples = list(itertools.product([0, 1, 127, 254, 255], repeat=4))
    visible = [(r, g, b) for r, g, b, a in samples if a]
    expected = (
        len(visible),
        visible.count((0, 0, 0)),
        visible.count((255, 255, 255)),
        sum(255 in pixel for pixel in visible),
    )
    packed = bytes(itertools.chain.from_iterable(samples))
    assert quality.counts(packed) == ("lispect", expected)
    for n in (254, 255, 256, 65535, 262143, 262144, 262147):
        assert quality.counts(b"\xff" * 4 * n) == ("lispect", (n, 0, n, n))
        assert quality.counts(b"\0\0\0\1" * n) == ("lispect", (n, n, 0, 0))
    rng = np.random.default_rng(7)
    mixed = rng.choice(np.array([0, 1, 254, 255], np.uint8), size=(271337, 4)).tobytes()
    assert quality.counts(mixed) == ("lispect", quality._numpy_counts(mixed))


def test_rgb8_cube_by_red_slice():
    # Each slice has 256 green and 256 blue codes. Their saturated row
    # and column intersect at one pixel, so the union contains 511.
    data = np.empty((256, 256, 4), np.uint8)
    data[:, :, 1] = np.arange(256, dtype=np.uint8)[:, None]
    data[:, :, 2] = np.arange(256, dtype=np.uint8)
    data[:, :, 3] = 255
    for red in range(256):
        data[:, :, 0] = red
        _, actual = quality.counts(data.tobytes())
        assert actual == (65536, int(red == 0), int(red == 255), 65536 if red == 255 else 511)


def test_fallback_transparency_and_bad_buffers(monkeypatch, tmp_path):
    monkeypatch.setattr(quality, "_library", lambda: None)
    with pytest.raises(ValueError):
        quality.counts(b"abc")
    path = tmp_path / "transparent.png"
    Image.new("RGB", (3, 1), "white").save(path, transparency=(255, 255, 255))
    frame = quality.inspect_png(path)
    assert frame["visible"] == frame["any_255"] == 0 and frame["any_255_fraction"] is None
    assert json.loads(json.dumps(frame))["backend"] == "numpy"


@pytest.mark.usefixtures("standalone_install")
def test_cli_read_only_and_no_silent_downconversion(tmp_path):
    path = tmp_path / "test.png"
    image = Image.new("RGBA", (5, 1))
    image.putdata(
        [(0, 0, 0, 255), (255, 255, 255, 0), (255, 255, 255, 1), (0, 255, 0, 255), (0, 0, 1, 255)]
    )
    image.save(path)
    before = path.read_bytes()
    result = cli("--frame", path, "--swatches", "#000000")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    frame = report["frame"]
    assert frame["true_black"] == frame["true_white"] == 1
    assert frame["visible"] == 4 and frame["any_255_fraction"] == 0.5
    assert report["swatches"][0]["oklch"]["h"] is None
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    path.write_bytes(before[:24] + bytes([16]) + before[25:])
    result = cli("--frame", path)
    assert result.returncode == 2 and "RGB8" in json.loads(result.stderr)["error"]


def test_reject_oversize_and_animated_png(tmp_path):
    path = tmp_path / "example.png"
    image = Image.new("RGB", (2, 2))
    image.save(path, save_all=True, append_images=[Image.new("RGB", image.size, "white")])
    with pytest.raises(ValueError, match="single still"):
        quality.inspect_png(path)
    raw = path.read_bytes()
    path.write_bytes(raw[:16] + (5000).to_bytes(4, "big") * 2 + raw[24:])
    with pytest.raises(ValueError, match="8,847,360"):
        quality.inspect_png(path)


@pytest.mark.parametrize(
    "filename, expected", [("standard.png", (0, 11374, 48613)), ("ref.png", (11, 0, 291))]
)
def test_bundled_display_transforms(filename, expected, monkeypatch):
    path = production_root() / "docs/assets/color-quality" / filename
    frame = quality.inspect_png(path)
    assert frame["visible"] == 960 * 640
    assert (frame["true_black"], frame["true_white"], frame["any_255"]) == expected
    monkeypatch.setattr(quality, "_library", lambda: None)
    assert quality.inspect_png(path) == dict(frame, backend="numpy")
