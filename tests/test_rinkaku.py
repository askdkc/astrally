import json
import shutil
import subprocess
import sys

import pytest
from PIL import Image, ImageDraw

from astrally.production import rinkaku

pytest.importorskip("cv2")
pytest.importorskip("scipy")
proof = pytest.mark.skipif(
    not (shutil.which("lispect") and shutil.which("z3")), reason="Lispect and Z3 required"
)


def render(folder, left=30, right=70, *, name="front", alpha=False):
    folder.mkdir(exist_ok=True)
    im = Image.new("RGBA" if alpha else "RGB", (101, 101), 0 if alpha else "white")
    ImageDraw.Draw(im).rectangle((left, 10, right, 89), "#a54233")
    im.save(folder / f"{name}.png")


@pytest.fixture
def inputs(tmp_path):
    ref, v1, v2 = [tmp_path / v for v in ("ref", "v1", "v2")]
    render(ref)
    render(v1, 25, 68, alpha=True)
    render(v2, 30, 70)
    (ref / "views.json").write_text('{"*":{"align":"same"}}')
    return ref, v1, v2, tmp_path / "review"


@proof
@pytest.mark.usefixtures("standalone_install")
def test_cli_all_views_and_signed_bands(inputs):
    ref, v1, v2, out = inputs
    for folder in (ref, v1, v2):
        render(folder, 20 if folder == v2 else 30, name="side")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "astrally.cli",
            "board",
            "contour",
            "--ref",
            ref,
            "--model",
            v1,
            v2,
            "--out",
            out,
            "--height-mm",
            "160",
            "--near",
            "10",
            "--bands",
            "20",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["lispect"]["status"] == "proved"
    data = json.loads((out / "result.json").read_text())
    first, last = data["versions"].values()
    assert data["unit"] == "mm" and data["art_approved"] is False
    assert (out / "checks.lisp").is_file()
    assert first["front"]["bands"][5]["left"] == dict(px=5, value=10)
    assert first["front"]["bands"][5]["right"] == dict(px=-2, value=-4)
    assert first["front"]["top"][0]["correction"] == "inward"
    assert len(first["front"]["top"]) <= 3
    assert first["front"]["within_pct"] < 100
    assert last["front"]["mean"] == 0 and last["front"]["regressions"] == []
    assert {"mean", "maximum", "band.5.left"} <= set(last["side"]["regressions"])
    with Image.open(out / "compare.png") as sheet:
        colors = {rgb for _, rgb in sheet.convert("RGB").getcolors(1_000_000)}
        assert {(225, 43, 49), (18, 85, 237), (0, 115, 51)} <= colors


@proof
def test_anchor_and_feature_regression(inputs):
    ref, v1, v2, out = inputs
    (ref / "views.json").write_text('{"front":{"color":"#a54233","tol":0,"measure":[0,0,1,0.5]}}')
    for folder, dx, dy in [(ref, 0, 0), (v1, 5, 0), (v2, 0, 3)]:
        render(folder, 30 + dx, 70 + dx)
        lines = {
            "_anchor": [[(30 + dx) / 100, 0.2], [(70 + dx) / 100, 0.2]],
            "eye": [[(40 + dx) / 100, (40 + dy) / 100], [(60 + dx) / 100, (40 + dy) / 100]],
        }
        (folder / "front.lines.json").write_text(json.dumps(lines))
    result = rinkaku.compare(ref, [v1, v2], out)
    first, last = result["versions"].values()
    assert first["front"]["align"] == "anchor" and first["front"]["mean"] == 0
    assert result["unit"] == "%" and result["near"] == 1
    assert last["front"]["lines"]["eye"]["mean_px"] == 3
    assert "eye.maximum" in last["front"]["regressions"]
    assert len(last["front"]["bands"]) == 11


@proof
def test_box_and_fresh_output(inputs):
    ref, v1, _, out = inputs
    (ref / "views.json").write_text('{"*":{"center_band":[0,0.15]}}')
    render(v1, 35, 75)
    assert rinkaku.compare(ref, [v1], out)["versions"]["v1"]["front"]["maximum"] == 0
    with pytest.raises(FileExistsError):
        rinkaku.compare(ref, [v1], out)


@pytest.mark.parametrize(
    "error", ["clip", "missing", "trace", "empty", "duplicate", "bad-anchor", "linked"]
)
def test_invalid_comparisons(inputs, error):
    ref, v1, v2, out = inputs
    if error == "clip":
        render(v1, 0)
    elif error == "missing":
        render(ref, name="back")
    elif error == "trace":
        (v1 / "front.lines.json").write_text('{"jaw":[[0,0],[1,1]]}')
    elif error == "empty":
        (ref / "views.json").write_text('{"*":{"measure":[0,0,0.01,0.01]}}')
    elif error == "duplicate":
        shutil.copy(v1 / "front.png", v1 / "front.jpg")
    elif error == "linked":
        (v1 / "front.lines.json").symlink_to(ref / "views.json")
    else:
        (ref / "views.json").write_text("{}")
        for folder in (ref, v1):
            (folder / "front.lines.json").write_text('{"_anchor":[[0,0],[0,0]]}')
    with pytest.raises(ValueError):
        rinkaku.compare(ref, [v1, v2], out)
    assert not out.exists()


def test_proof_required(inputs, monkeypatch):
    ref, v1, _, out = inputs

    def reject(*args, **kwargs):
        raise ValueError("Lispect rejected")

    monkeypatch.setattr(rinkaku, "verify_program", reject)
    with pytest.raises(ValueError, match="Lispect rejected"):
        rinkaku.compare(ref, [v1], out)
    assert not out.exists()


@proof
@pytest.mark.usefixtures("standalone_install")
def test_mcp_compare(inputs):
    import asyncio

    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    ref, _, _, out = inputs
    server = create_server(ref.parent)
    result = asyncio.run(
        server.call_tool("astrally_contour", dict(ref="ref", model=["v1", "v2"], out=out.name))
    )
    assert json.loads(result[0].text)["compare"] == "review/compare.png"
    assert (out / "result.json").is_file()


@proof
def test_one_sided_region_never_duplicates_edge(inputs):
    ref, v1, v2, out = inputs
    (ref / "views.json").write_text('{"*":{"align":"same","measure":[0,0.3,0.4,0.7]}}')
    result = rinkaku.compare(ref, [v1, v2], out)
    first, last = result["versions"].values()
    assert first["front"]["bands"]
    assert all("right" not in row and row["left"]["px"] == 5 for row in first["front"]["bands"])
    assert last["front"]["regressions"] == []
