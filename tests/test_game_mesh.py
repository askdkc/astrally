"""Separate editable topology, evaluated cost and packed texture evidence."""

import asyncio
import json

import pytest
from PIL import Image

from astrally import creation, creation_mcp
from astrally.blender_bridge.runner import run_inline_script
from astrally.movie.project import sha256
from astrally.surface import game_mesh, textures


def recipe(*objects, **limits):
    settings = dict(uv="UVMap", max_triangles=12, min_quad_percent=100)
    return creation.Creation(
        version="astrally.creation/1",
        master="source.blend",
        parts={"pin": dict(kind="accessory", objects=list(objects), game_mesh=settings | limits)},
    )


@pytest.mark.usefixtures("standalone_install")
def test_plan_over_mcp():
    pytest.importorskip("mcp")
    spec = recipe("Pin")
    result = creation.plan(spec)
    part = result["parts"]["pin"]
    assert part["geometry"] == "Blender"
    assert part["game_mesh"]["status"] == "pending"
    assert "max_texels" not in part["game_mesh"]
    assert asyncio.run(creation_mcp.check_recipe(spec, result))["tools"] == ["astrally_check"]


@pytest.mark.parametrize(
    "bad", [dict(max_triangles=True), dict(min_quad_percent=101), dict(uv=" "), dict(max_texels=0)]
)
def test_game_settings_are_explicit(bad):
    with pytest.raises(ValueError):
        recipe("Pin", **bad)


def test_separate_game_objects():
    with pytest.raises(ValueError, match="named Blender"):
        recipe()
    with pytest.raises(ValueError, match="one owner"):
        recipe("Pin", "Pin")
    parts = recipe("Pin").parts
    with pytest.raises(ValueError, match="one owner"):
        creation.Creation(
            version="astrally.creation/1",
            parts=dict(parts, hair=dict(kind="hair", objects=["Pin"])),
        )


def test_lispect_requires_every_object_and_sums_the_cost():
    spec = recipe("A", "B", max_triangles=24, min_quad_percent=90, max_texels=512)
    channels = {key: dict(texels=64, sha256="b" * 64) for key in game_mesh.PBR}
    a = dict(
        faces=10,
        quads=10,
        triangles=12,
        valid_uv=12,
        slots=[0],
        maps={"0": channels},
        uv="UVMap",
        layout_sha256="c" * 64,
        cage_sha256="d" * 64,
    )
    b = dict(a, quads=9)
    saved = dict(game_meshes={"pin": {"A": a, "B": b}})

    def check():
        return game_mesh.verify(spec.parts, saved, "a" * 64)["game_mesh_guard"]

    proof = check()
    assert proof["obligations"] == 8 and proof["status"] == "proved"
    assert proof["totals"]["pin"] == dict(triangles=24, texels=512)
    for bad in (
        dict(quads=8),
        dict(valid_uv=11),
        *(dict(maps={"0": {k: v for k, v in channels.items() if k != omit}}) for omit in channels),
        dict(maps={"0": dict(channels, height=channels["normal"])}),
        dict(triangles=13, valid_uv=13),
    ):
        saved["game_meshes"]["pin"]["B"] = dict(b, **bad)
        with pytest.raises(ValueError, match="Lispect rejected game mesh pin"):
            check()
    saved["game_meshes"]["pin"]["B"] = dict(b, triangles=True)
    with pytest.raises(ValueError, match="triangles"):
        check()
    del saved["game_meshes"]["pin"]["B"]
    with pytest.raises(ValueError, match="coverage"):
        check()


def texture_set(root):
    def image(name, color):
        path = root / f"{name}.png"
        Image.new("RGB", (8, 8), color).save(path)
        return dict(file=path.name, sha256=sha256(path))

    maps = dict(
        base_color=image("base", "red"),
        roughness=image("rough", "grey"),
        metallic=image("metal", "black"),
        normal=image("normal", (128, 128, 255)),
    )
    doc = dict(version="astrally.surface-maps/1", maps=maps, lit_reference=image("lit", "pink"))
    path = root / "maps.json"
    path.write_text(json.dumps(doc))
    return path, doc


def test_lit_reference_is_never_a_shader_input(tmp_path):
    path, doc = texture_set(tmp_path)
    result = textures.load_maps(path)
    assert set(result["maps"]) == set(doc["maps"])
    assert result["lit_reference"]["sha256"] == sha256(tmp_path / "lit.png")
    doc["lit_reference"] = doc["maps"]["base_color"]
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="do not bind"):
        textures.load_maps(path)


@pytest.mark.blender
def test_reopened_game_mesh_and_texture_revision(tmp_path):
    src = tmp_path / "source.blend"
    result = run_inline_script(f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 1))
obj = bpy.context.object
obj.name = 'Pin'
bpy.ops.wm.save_as_mainfile(filepath={str(src)!r})
""")
    assert result.success, result.stdout + result.stderr
    original = sha256(src)
    spec = recipe("Pin")
    staged = tmp_path / "staged.blend"
    proof = creation.assemble(spec, tmp_path, staged, None, 60)
    assert proof["game_mesh_guard"]["source_sha256"] == sha256(staged)
    assert proof["game_mesh_guard"]["totals"]["pin"]["texels"] is None
    path, doc = texture_set(tmp_path)
    out = tmp_path / "texture"
    applied = textures.apply(staged, "Pin", 0, "cotton", path, out, "UVMap", (10, 10))
    assert applied["lit_reference_sha256"] == doc["lit_reference"]["sha256"]
    assert set(applied["channels"]) == set(doc["maps"])
    spec = recipe("Pin", max_texels=256)
    spec.master = "texture/textured.blend"
    target = tmp_path / "final.blend"
    result = creation.assemble(spec, tmp_path, target, None, 60)
    measured = result["reopened"]["game_meshes"]["pin"]["Pin"]
    assert measured["cage_sha256"] == applied["layout_sha256"]
    assert measured["quads"] == 6 and measured["valid_uv"] == 12
    assert result["game_mesh_guard"]["totals"]["pin"] == dict(triangles=12, texels=256)
    assert result["visual_review"] == "pending"
    assert original == sha256(src)
    stale = tmp_path / "stale.blend"
    broken = tmp_path / "broken.blend"
    swapped = tmp_path / "swapped.blend"
    missing = tmp_path / "missing.blend"
    subdivided = tmp_path / "subdivided.blend"
    edited = run_inline_script(f"""
import bpy
bpy.ops.wm.open_mainfile(filepath={str(target)!r}, use_scripts=False)
mesh = bpy.data.objects["Pin"].data
uv = mesh.uv_layers["UVMap"].data
uv[-1].uv.x += 0.001
bpy.ops.wm.save_as_mainfile(filepath={str(stale)!r})
for i in mesh.polygons[-1].loop_indices:
    uv[i].uv = (0,0)
bpy.ops.wm.save_as_mainfile(filepath={str(broken)!r})
bpy.ops.wm.open_mainfile(filepath={str(target)!r}, use_scripts=False)
mat = bpy.data.objects["Pin"].material_slots[0].material
nodes = mat.node_tree.nodes["Astrally optical stack"].node_tree.nodes
metal = nodes["Astrally map: metallic"]
metal.image = nodes["Astrally map: roughness"].image
bpy.ops.wm.save_as_mainfile(filepath={str(swapped)!r})
nodes.remove(metal)
bpy.ops.wm.save_as_mainfile(filepath={str(missing)!r})
bpy.ops.wm.open_mainfile(filepath={str(target)!r}, use_scripts=False)
bpy.data.objects["Pin"].modifiers.new("Detail", "SUBSURF").levels = 1
bpy.ops.wm.save_as_mainfile(filepath={str(subdivided)!r})
""")
    assert edited.success, edited.stdout + edited.stderr
    rejected = tmp_path / "rejected.blend"
    for scene, issue in (
        (stale, "stale layout"),
        (broken, "collapsed"),
        (swapped, "changed metallic"),
        (missing, "Lispect rejected.*missing.*metallic"),
        (subdivided, "Lispect rejected.*48/12"),
    ):
        spec.master = scene.name
        with pytest.raises(ValueError, match=issue):
            creation.assemble(spec, tmp_path, rejected, None, 60)
        assert not rejected.exists()
    spec.master = target.name
    spec.parts["pin"].game_mesh.max_texels = 255
    with pytest.raises(ValueError, match="Lispect rejected.*256/255"):
        creation.assemble(spec, tmp_path, rejected, None, 60)
    assert not rejected.exists()
    with pytest.raises(RuntimeError, match="texture material failed"):
        textures.apply(broken, "Pin", 0, "cotton", path, tmp_path / "bad", "UVMap", (10, 10))
    assert "collapsed" in (tmp_path / "bad/blender.log").read_text()
    assert not list(tmp_path.glob(".astrally-*.blend"))
