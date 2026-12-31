"""Exercise the part plan, solid gate and one-process assembly on saved inputs."""

import json
import subprocess
import sys

import pytest

from astrally import creation, sculta
from astrally.blender_bridge.runner import run_inline_script
from astrally.creation import Component, Creation, assemble, check_solids
from astrally.movie.project import sha256


@pytest.mark.usefixtures("standalone_install")
def test_plan_without_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRALLY_SCULTA", "/unavailable")
    monkeypatch.setenv("BLENDER_PATH", "/unavailable")
    parts = {kind: dict(kind=kind) for kind in creation.REVIEWS}
    parts["approved"] = dict(kind="accessory", objects=["Charm"])
    spec = tmp_path / "creation.json"
    spec.write_text(json.dumps(dict(version="astrally.creation/1", parts=parts)))
    args = [sys.executable, "-m", "astrally.cli", "--json", "create-3d", str(spec), "--plan"]
    plan = json.loads(subprocess.check_output(args, text=True))
    assert plan["finish"] == "Blender"
    assert plan["blender_review"]["workflow"] == "blender-loop"
    assert "OKLCH" in plan["color_quality"]["palette"]
    assert "Non-Color" in plan["color_quality"]["surface"]
    assert {k for k, v in plan["parts"].items() if v["geometry"] == "Sculta"} == {
        "mechanical",
        "architecture",
        "prop",
        "accessory",
    }
    assert all(row["review"] for row in plan["parts"].values())
    surface = plan["surface_plan"]
    assert set(surface["parts"]) == set(parts) - {"rig", "shot", "fx"}
    assert "silhouette" in surface["geometry"]
    assert "displacement" in surface["relief"] and "bump" in surface["relief"]
    assert "roughness" in surface["material"]
    assert "exposure" in surface["lighting"]
    assert list(tmp_path.iterdir()) == [spec]


def test_plan_without_surfaces():
    parts = {kind: dict(kind=kind) for kind in ("rig", "shot", "fx")}
    report = creation.plan(Creation(version="astrally.creation/1", parts=parts))
    assert report["contour_review"]["mcp"] == "astrally_contour"
    assert "board contour" in report["contour_review"]["tool"]
    assert "surface_plan" not in report
    assert set(report["parts"]) == set(parts)


@pytest.mark.parametrize(
    "row",
    [
        dict(kind="typo"),
        dict(kind="cloth", source="hair.sculta"),
        dict(kind="prop", source="master.blend"),
        dict(kind="accessory", objects=["Buckle"], source="b.sculta"),
        dict(kind="prop", positions_m=[[1, 0, 0], [1, 0, 0]]),
        dict(kind="prop", size_m=[1, 2, float("nan")]),
    ],
)
def test_invalid_route(row):
    with pytest.raises(ValueError):
        Component(**row)


def test_unsafe_or_incomplete_input(tmp_path, monkeypatch):
    # Check local input validation independently of any saved desktop bridge preference.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("ASTRALLY_BLENDER_MCP", raising=False)
    folder = tmp_path / "scene"
    folder.mkdir()
    outside = tmp_path / "panel.sculta"
    outside.write_text("panel=box(1,2,3)")
    output = folder / "staged.blend"
    recipe = Creation(version="astrally.creation/1", parts={"panel": dict(kind="prop")})
    with pytest.raises(ValueError, match="size_m"):
        assemble(recipe, folder, output, None, 30)
    part = recipe.parts["panel"]
    part.size_m = [1, 2, 3]
    part.source = "../panel.sculta"
    with pytest.raises(ValueError, match="local"):
        assemble(recipe, folder, output, None, 30)
    part.source = "panel.sculta"
    (folder / part.source).write_text(outside.read_text())
    (folder / "panel.transfer.glb").touch()
    with pytest.raises(ValueError, match="rig transfers"):
        assemble(recipe, folder, output, None, 30)
    assert not output.exists()


def test_solid_quality_report():
    panel = dict(
        watertight=True,
        consistent_winding=True,
        non_manifold_edges=0,
        non_manifold_verts=0,
        boundary_edges=0,
        degenerate_faces=0,
        nan_verts=0,
        signed_volume=1,
    )
    report = dict(parts={"panel": panel}, boolean_approximate=False)
    check_solids(report)
    with pytest.raises(ValueError, match="exact"):
        check_solids(dict(report, boolean_approximate=True))
    for key in panel:
        bad = dict(panel)
        bad[key] = not panel[key] if isinstance(panel[key], bool) else 1 - panel[key]
        with pytest.raises(ValueError, match="post"):
            check_solids(dict(report, parts={"panel": panel, "post": bad}))


@pytest.mark.blender
@pytest.mark.skipif(not sculta.executable(), reason="requires Sculta")
def test_saved_mixed_assembly_and_dimension_rejection(tmp_path):
    master, output = tmp_path / "master.blend", tmp_path / "stage.blend"
    result = run_inline_script(f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
obj = bpy.context.object
obj.name = "Performer"
obj.shape_key_add(name="Basis")
obj.shape_key_add(name="Smile")
obj.keyframe_insert(data_path="location", frame=1)
bpy.ops.wm.save_as_mainfile(filepath={str(master)!r})
""")
    assert result.success, result.stdout + result.stderr
    from test_portrait_guard import fixture

    before = sha256(master)
    (tmp_path / "panel.sculta").write_text(
        'units("mm")\npanel=box(100,60,6)\npost=box(3,3,3,at=(150,0,0))'
    )
    panel = dict(kind="architecture", source="panel.sculta", size_m=[0.2015, 0.06, 0.006])
    recipe = Creation(
        version="astrally.creation/1",
        master=master.name,
        character_art=fixture(tmp_path, master),
        parts={
            "performer": dict(kind="character", objects=["Performer"]),
            "floor": dict(**panel, positions_m=[[0, 0, 0], [1, 0, 0]]),
            "extra": dict(**panel, positions_m=[[2, 0, 0]]),
        },
    )
    report = assemble(recipe, tmp_path, output, None, 60)
    assert sha256(master) == before
    assert sha256(output) == report["sha256"]
    assert len(report["solids"]) == len(report["reopened"]["size_m"]) == 1
    assert report["reopened"]["placements"] == {"floor": 2, "extra": 1}
    assert report["visual_review"] == "pending"
    checked = run_inline_script(f"""
import bpy
bpy.ops.wm.open_mainfile(filepath={str(output)!r}, use_scripts=False)
obj = bpy.context.scene.objects["Performer"]
assert "Smile" in obj.data.shape_keys.key_blocks and obj.animation_data.action
items = [o for o in bpy.context.scene.objects if o.instance_type == "COLLECTION"]
assert len(items) == 3 and len({{o.instance_collection for o in items}}) == 1
assert len(items[0].instance_collection.objects) == 2
""")
    assert checked.success, checked.stdout + checked.stderr
    with pytest.raises(ValueError, match="fresh"):
        assemble(recipe, tmp_path, output, None, 60)
    failed = tmp_path / "failed.blend"
    recipe.parts["extra"].size_m = [1, 2, 3]
    with pytest.raises(ValueError, match="extra: expected size_m"):
        assemble(recipe, tmp_path, failed, None, 60)
    recipe.parts["performer"].objects = ["Missing"]
    with pytest.raises(ValueError, match="Missing master object"):
        assemble(recipe, tmp_path, failed, None, 60)
    assert not failed.exists() and not list(tmp_path.glob(".astrally-*.blend"))
    assert sha256(master) == before


def test_anyhair_is_optional_and_keeps_blender_ownership():
    parts = {
        "locks": {"kind": "hair", "authoring": "anyhair", "objects": ["Locks"]},
        "existing": {"kind": "hair", "authoring": "humanoit"},
        "plain": {"kind": "hair"},
    }
    result = creation.plan(Creation(version="astrally.creation/1", parts=parts))["parts"]
    assert all(row["geometry"] == "Blender" for row in result.values())
    assert "handoff" not in result["plain"]
    assert result["existing"]["handoff"]["authoring"] == "Humanoit"
    assert result["locks"]["handoff"]["status"] == "review_required"
    assert "astrally anyhair" in result["locks"]["handoff"]["tool"]


def test_unimate_keeps_blender_ownership_and_other_handoffs():
    parts = {
        "actor": {"kind": "character", "authoring": "humanoit", "performance": "unimate"},
        "wings": {"kind": "rig", "performance": "unimate"},
        "plain": {"kind": "rig"},
    }
    result = creation.plan(Creation(version="astrally.creation/1", parts=parts))["parts"]
    assert result["actor"]["handoff"]["authoring"] == "Humanoit"
    assert "performance" not in result["plain"]
    for name in ("actor", "wings"):
        assert result[name]["geometry"] == "Blender"
        motion = result[name]["performance"]
        assert motion["source"] == "UniMate"
        assert motion["released_weights"] == "CC BY-NC 4.0"
        assert motion["status"] == "review_required"
        assert any("unimate-check" in step for step in motion["steps"])


def test_humanoit_and_performance_handoff_is_operational_plan():
    recipe = Creation(version="astrally.creation/1", parts={
        "actor": {"kind": "character", "authoring": "humanoit"},
        "hands": {"kind": "rig", "authoring": "humanoit-hands"},
        "expressions": {"kind": "face", "performance": "dialogue-cues"},
        "plain": {"kind": "face"},
    })
    report = creation.plan(recipe)["parts"]
    assert "GLB" in report["actor"]["handoff"]["transfer"]
    assert report["actor"]["geometry"] == "Blender"
    assert report["actor"]["handoff"]["status"] == "review_required"
    assert report["hands"]["handoff"]["tool"] == "astrally humanoit"
    assert "sound" in report["expressions"]["performance"]["separate_channels"]
    assert "performance" not in report["plain"]


@pytest.mark.parametrize("row", [
    {"kind": "architecture", "authoring": "humanoit"},
    {"kind": "cloth", "authoring": "humanoit-hands"},
    {"kind": "character", "authoring": "anyhair"},
    {"kind": "prop", "authoring": "anyhair"},
    {"kind": "prop", "performance": "dialogue-cues"},
    {"kind": "face", "performance": "unimate"},
    {"kind": "prop", "performance": "unimate"},
    {"kind": "shot", "performance": "unimate"},
])
def test_component_handoffs_reject_incompatible_routes(row):
    with pytest.raises(ValueError):
        Component(**row)


def test_hair_views_plan():
    parts = {"fringe": {"kind": "hair", "authoring": "hair-views"}}
    row = creation.plan(Creation(version="astrally.creation/1", parts=parts))["parts"]["fringe"]
    assert row["geometry"] == "Blender"
    assert "groom reconstruct" in row["handoff"]["tool"]
    assert "--stations" in row["handoff"]["revise"]
    with pytest.raises(ValueError, match="requires a hair"):
        Component(kind="face", authoring="hair-views")
