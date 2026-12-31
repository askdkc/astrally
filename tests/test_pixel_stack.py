"""End-to-end checks on independently constructed passes, including hidden geometry."""

import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.creation import Creation
from astrally.direct.pixel_stack import Layer, _compose, review
from astrally.mcp import check_file
from astrally.movie.project import sha256

native = pytest.mark.skipif(
    not all(shutil.which(t) for t in (os.getenv("LISPECT") or "lispect", "z3", "clang")),
    reason="requires Lispect, Z3 and Clang",
)


def recipe(*layers):
    return Creation(
        version="astrally.creation/1",
        parts={"panel": {"kind": "prop"}, "glass": {"kind": "fx"}, "arm": {"kind": "rig"}},
        pixel_layers=list(layers),
    )


def run(path, *args, code=0):
    command = [sys.executable, "-m", "astrally.cli", "--json", "create-3d", str(path), *args]
    proc = subprocess.run(command, capture_output=True, text=True)
    assert proc.returncode == code, proc.stderr + proc.stdout
    return json.loads(proc.stderr if code == 2 else proc.stdout)


@pytest.mark.usefixtures("standalone_install")
def test_plan_and_mcp_use_same_owners_without_reading_images(tmp_path, monkeypatch):
    monkeypatch.setenv("LISPECT", "/missing")
    spec = tmp_path / "parts.json"
    spec.write_text(
        recipe(dict(part="glass", rgba="missing.png", depth_m=1)).model_dump_json(
            exclude_defaults=True
        )
    )
    plan = run(spec, "--plan")
    assert plan["pixel_plan"] == check_file(spec)["pixel_plan"]
    assert plan["parts"]["panel"]["geometry"] == "Sculta"
    assert plan["pixel_plan"]["backend"] == "Lispect"
    assert not run(spec, "--plan", "--probe", "0", "0", code=2)["success"]
    assert list(tmp_path.iterdir()) == [spec]


@pytest.mark.parametrize(
    "spec",
    [
        dict(part="unbound", depth_m=1),
        dict(part="arm", depth_m=1),
        dict(part="glass", depth_m=0),
        dict(part="panel", depth_m=float("inf")),
        dict(part="glass", fields="a.npz", depth_m=1),
        dict(part="glass"),
    ],
)
def test_invalid_layer(spec):
    with pytest.raises(ValueError):
        recipe(dict(rgba="a.png", **spec))


@native
@pytest.mark.usefixtures("standalone_install")
def test_snapshot_replay_hidden_hits_and_reference(tmp_path):
    red, blue, clear = [255, 0, 0, 255], [0, 0, 255, 128], [0, 0, 0, 0]
    for name, row in [
        ("plate", [red, red, red, clear]),
        ("veil", [blue, blue, blue, clear]),
        ("pin", [clear, clear, red, clear]),
    ]:
        Image.fromarray(np.array([row], np.uint8)).save(tmp_path / f"{name}.png")
    np.savez(
        tmp_path / "veil.npz",
        depth_m=np.array([[1, 2, 3, 0]], "f"),
        backward_px=np.full((1, 4, 2), 0.5, "f"),
        occlusion=np.array([[False, True, False, False]]),
    )
    data = recipe(
        dict(part="panel", rgba="plate.png", depth_m=2),
        dict(part="glass", rgba="veil.png", fields="veil.npz"),
        dict(part="glass", rgba="pin.png", depth_m=1),
    )
    spec = tmp_path / "parts.json"
    spec.write_text(data.model_dump_json(exclude_defaults=True))
    before = {p: sha256(p) for p in tmp_path.iterdir()}
    out = tmp_path / "first"
    args = [v for i in range(4) for v in ("--probe", str(i), "0")]
    report = run(spec, "--pixels", str(out), "--focus", "glass", *args)["pixels"]
    assert report["visual_review"] == "pending"
    assert report["backend"] == "lispect"
    assert all(sha256(p) == digest for p, digest in before.items())
    assert all(sha256(out / name) == digest for name, digest in report["sha256"].items())
    hits = [p["hits"] for p in report["probes"]]
    assert [[h["layer"] for h in row] for row in hits] == [[2, 1], [1, 2], [3, 1, 2], []]
    assert hits[0][0]["backward_px"] == [0.5, 0.5]
    assert hits[1][1]["backward_px"] is None
    assert hits[2][2]["rgba"] == blue
    with np.load(out / "front.npz") as front:
        assert front["layer_id"].tolist() == [[2, 1, 3, 0]]
        assert front["part_id"].tolist() == [[1, 2, 1, 0]]
        assert front["depth_m"].tolist() == [[1, 2, 1, 0]]
        assert front["occlusion"].tolist() == [[False, True, True, True]]
        assert front["backward_px"][0, 0].tolist() == [0.5, 0.5]
    for name, row in [
        ("composite", [[187, 0, 188, 255], red, red, clear]),
        ("only", [blue, blue, red, clear]),
        ("without", [red, red, red, clear]),
    ]:
        with Image.open(out / f"{name}.png") as image:
            assert np.asarray(image).tolist() == [row]
    with pytest.raises(ValueError, match="fresh"):
        review(data, tmp_path, out)
    replay = run(
        out / "parts.json", "--pixels", str(tmp_path / "replay"), "--reference", "composite.png"
    )
    assert replay["pixels"]["comparison"]["exact"]
    # Edit only the hidden ground. Switching off the foreground must reveal the new colour.
    edited = tmp_path / "edit"
    shutil.copytree(out, edited)
    with Image.open(edited / "001-panel.png") as image:
        image.putpixel((2, 0), (0, 255, 0, 255))
        image.save(edited / "001-panel.png")
    new = tmp_path / "new"
    result = run(
        edited / "parts.json",
        "--pixels",
        str(new),
        "--focus",
        "glass",
        "--reference",
        "composite.png",
    )
    assert result["pixels"]["comparison"]["exact"]
    with Image.open(new / "without.png") as image:
        assert image.getpixel((2, 0)) == (0, 255, 0, 255)
    diff = run(
        out / "parts.json",
        "--pixels",
        str(tmp_path / "delta"),
        "--reference",
        "without.png",
        code=1,
    )
    assert not diff["success"] and diff["pixels"]["comparison"]["changed_pixels"] == 1
    assert (tmp_path / "delta/difference.png").is_file()


@native
def test_all_alpha_codes_cross_tile_boundary():
    # Independent double-precision source-over oracle, with straight alpha on both sides.
    y, x = np.indices((257, 256))
    front = np.full((*x.shape, 4), [255, 255, 255, 255], np.uint8)
    back = np.zeros_like(front)
    front[..., 3], back[..., 3] = x, y % 256
    layers = [
        Layer("panel", 1, back, np.full(x.shape, 2, "f"), None, None),
        Layer("glass", 2, front, np.ones(x.shape, "f"), None, None),
    ]
    image, ids, hits = _compose(layers, probes=[(255, 256)])
    a, b = x / 255, (y % 256) / 255
    total = a + (1 - a) * b
    color = a / np.where(total != 0, total, 1)
    srgb = np.where(color <= 0.0031308, color * 12.92, 1.055 * color ** (1 / 2.4) - 0.055)
    np.testing.assert_array_equal(image[..., 0], np.rint(srgb * 255))
    np.testing.assert_array_equal(image[..., 3], np.rint(total * 255))
    np.testing.assert_array_equal(ids, np.where(a > 0, 2, b > 0))
    assert hits[255, 256][0]["part"] == "glass"


def test_bad_passes_leave_no_revision(tmp_path):
    root = tmp_path / "inputs"
    root.mkdir()
    out = tmp_path / "out"
    Image.new("RGBA", (2, 1), "black").save(root / "a.png")
    data = recipe(dict(part="glass", rgba="a.png", fields="bad.npz"))
    for fields in [
        dict(depth_m=np.zeros((1, 2), "f")),
        dict(depth_m=np.full((1, 2), np.nan, "f")),
        dict(depth_m=np.ones((2, 1), "f")),
        dict(depth_m=np.ones((1, 2), "f"), backward_px=np.zeros((1, 2, 2), "f")),
        dict(depth_m=np.array([None])),
    ]:
        np.savez(root / "bad.npz", **fields)
        with pytest.raises(ValueError):
            review(data, root, out)
        assert not out.exists()
    np.savez(root / "bad.npz", depth_m=np.ones((1, 2), "f"))
    with pytest.raises(ValueError, match="Probe"):
        review(data, root, out, probes=[(-1, 0)])
    with pytest.raises(ValueError, match="focus"):
        review(data, root, out, focus="panel")
    (tmp_path / "other.png").touch()
    data.pixel_layers[0].rgba = "../other.png"
    with pytest.raises(ValueError, match="local"):
        review(data, root, out)
    assert not out.exists()


@native
@pytest.mark.skipif(not shutil.which("c++"), reason="native 3D rasterizer requires C++")
def test_projected_geometry_depth_and_motion(tmp_path):
    from astrally.direct.fields import Fields

    class SlopedPanel:
        faces = np.array([[0, 1, 2], [2, 1, 3]], np.int32)
        owner = np.array([7, 7], np.int32)
        meta = {"pixels_per_metre": 20}

        def at(self, t):
            xyz = np.array([[0, 0, 1], [64, 0, 3], [0, 32, 1], [64, 32, 3]], "f")
            xyz[:, 0] += t - 1
            return xyz

    fields = Fields(SlopedPanel(), (64, 32))
    buffers = fields.sample(1, 0, 1, 1)
    np.savez(tmp_path / "pass.npz", **buffers)
    Image.new("RGBA", (64, 32), "#394bac").save(tmp_path / "panel.png")
    Image.new("RGBA", (64, 32), "#ff9300").save(tmp_path / "glass.png")
    data = recipe(
        dict(part="panel", rgba="panel.png", fields="pass.npz", field_id=7),
        dict(part="glass", rgba="glass.png", depth_m=2),
    )
    out = tmp_path / "crossing"
    report = review(data, tmp_path, out, probes=[(0, 0), (48, 1)])
    assert report["probes"][0]["hits"][0]["backward_px"] is None
    assert report["probes"][1]["hits"][1]["backward_px"] == [-1, 0]
    with np.load(out / "front.npz") as front:
        assert front["tick_120"] == 1
        assert (front["layer_id"][:, :32] == 1).all()
        assert (front["layer_id"][:, 32:] == 2).all()
        assert not front["occlusion"][:, 1:32].any()
        assert (front["backward_px"][:, 1:32, 0] == -1).all()
    data.pixel_layers[0].field_id = 8
    with pytest.raises(ValueError, match="field_id"):
        review(data, tmp_path, tmp_path / "mislabelled")
    data.pixel_layers[0].field_id = 7
    np.savez(tmp_path / "next.npz", depth_m=buffers["depth_m"], tick_120=2)
    data.pixel_layers[1].fields = "next.npz"
    data.pixel_layers[1].depth_m = None
    with pytest.raises(ValueError, match="tick_120"):
        review(data, tmp_path, tmp_path / "wrong_time")


@native
def test_deep_stack_keeps_farthest_sample_and_validates_limit():
    # All 255 nonzero layer indices, in reverse depth order.
    layers = [
        Layer(
            "glass",
            1,
            np.full((1, 1, 4), [80, 40, 180, 1], np.uint8),
            np.full((1, 1), z, "f"),
            None,
            None,
        )
        for z in range(255, 0, -1)
    ]
    pixels, front, hits = _compose(layers, probes=[(0, 0)])
    assert front.item() == 255
    assert [row["layer"] for row in hits[0, 0]] == list(range(255, 0, -1))
    assert pixels[0, 0].tolist() == [80, 40, 180, round(255 * (1 - (254 / 255) ** 255))]
    with pytest.raises(ValueError, match="255"):
        recipe(*[dict(part="glass", rgba="a.png", depth_m=1)] * 256)


@pytest.mark.usefixtures("standalone_install")
def test_missing_compiler_does_not_publish_or_fall_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LISPECT", "/missing")
    spec = tmp_path / "parts.json"
    data = recipe(dict(part="glass", rgba="image.png", depth_m=1))
    spec.write_text(data.model_dump_json(exclude_defaults=True))
    Image.new("RGBA", (1, 1), "white").save(tmp_path / "image.png")
    out = tmp_path / "out"
    result = run(spec, "--pixels", str(out), code=2)
    assert "Lispect unavailable" in result["error"]
    assert not out.exists()
