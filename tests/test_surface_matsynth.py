import argparse
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.procedural.compiler import build, load
from astrally.surface import cli, matsynth
from astrally.surface.textures import load_maps


@pytest.fixture
def generator(monkeypatch):
    def run(args, **kwargs):
        _, command, name, _, pixels, _, directory = args
        assert command == "preset"
        assert name == "old_stone_wall"
        assert pixels == "1024"
        for tag, mode in (("diff", "RGB"), ("nor_gl", "RGB"), ("rough", "L"), ("disp", "I;16")):
            Image.new(mode, (1024, 1024)).save(Path(directory) / f"{name}_{tag}_1k.png")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(matsynth.shutil, "which", lambda *a, **kw: __file__)
    monkeypatch.setattr(matsynth.subprocess, "run", run)


def test_matsynth_cli_to_surface_and_architecture(tmp_path, generator, monkeypatch):
    p = argparse.ArgumentParser()
    cli.register(p.add_subparsers())
    out = tmp_path / "maps" / "wall"
    args = p.parse_args(
        [
            "surface",
            "matsynth",
            "preset",
            "old_stone_wall",
            str(out),
            "--recipe-root",
            str(tmp_path),
        ]
    )
    assert args.func(args) == 0
    report = read_json(out / "matsynth.json")
    assert report["maps_sha256"] == sha256(out / "maps.json")
    data = load_maps(out / "maps.json")
    assert data["normal_y"] == "opengl" and data["height_mm"] == 0
    assert {k: v["intent"] for k, v in data["maps"].items()} == {
        "base_color": "sRGB",
        "normal": "Non-Color",
        "roughness": "Non-Color",
        "height": "Non-Color",
    }
    shop = read_json(out / "shopfront.json")
    assert shop["repeat_m"] == 2
    assert shop["normal_gl"]["file"] == "maps/wall/old_stone_wall_nor_gl_1k.png"
    doc = read_json(Path(__file__).resolve().parents[1] / "examples/procedural/shopfront.json")
    doc["generators"]["shop"]["textures"] = {"stone": shop}
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(doc))
    assert args.func(args) == 2
    assert report == read_json(out / "matsynth.json")
    monkeypatch.undo()
    build(path, tmp_path / "world")
    assert "shop/stone" in load(tmp_path / "world")["prototypes"]


def test_matsynth_fails_before_running(tmp_path, monkeypatch):
    out = tmp_path / "maps"
    monkeypatch.setattr(matsynth.shutil, "which", lambda *a, **kw: None)
    with pytest.raises(ValueError, match="unknown"):
        matsynth.generate("../private.preset", out)
    with pytest.raises(ValueError, match="size"):
        matsynth.generate("pine_bark", out, size=4096)
    with pytest.raises(ValueError, match="install"):
        matsynth.generate("pine_bark", out)
    assert not out.exists()


def test_matsynth_rejects_low_precision_height(tmp_path, generator, monkeypatch):
    original = subprocess.run

    def broken(args, **kw):
        result = original(args, **kw)
        Image.new("L", (1024, 1024)).save(tmp_path / "wall/old_stone_wall_disp_1k.png")
        return result

    monkeypatch.setattr(subprocess, "run", broken)
    with pytest.raises(ValueError, match="disp"):
        matsynth.generate("old_stone_wall", tmp_path / "wall")
    assert not (tmp_path / "wall/maps.json").exists()


@pytest.mark.blender
def test_real_matsynth_packed_in_reopened_blend(tmp_path):
    from astrally.blender_bridge.runner import run_inline_script
    from astrally.surface.textures import apply

    if not matsynth.executable():
        pytest.skip("install xirtus/Matsynth for the integration test")
    out = tmp_path / "wall"
    report = matsynth.generate("old_stone_wall", out, size=256, review=True)
    assert len(report["review"]) == 3
    scene = tmp_path / "plane.blend"
    result = run_inline_script(f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_plane_add(size=2)
obj = bpy.context.object
obj.name = 'Wall'
obj.data.materials.append(bpy.data.materials.new('Original'))
bpy.ops.wm.save_as_mainfile(filepath={str(scene)!r})
""")
    assert result.success, result.stdout + result.stderr
    proof = apply(
        scene,
        "Wall",
        0,
        "rubber_joint",
        out / "maps.json",
        tmp_path / "textured",
        "UVMap",
        (2000, 2000),
    )
    assert proof["reopened"] and proof["texture_set_sha256"] == report["maps_sha256"]
    assert set(proof["channels"]) == {"base_color", "roughness", "height", "normal"}
