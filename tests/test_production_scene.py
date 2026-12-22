"""Saved, disposable geometry fixtures only. No production approval."""

import json
import os
import shutil

import pytest

from astrally.blender_bridge.runner import resolve_blender, run_blender_script
from astrally.production.gate_evidence import inspect_scene
from astrally.production.gates import Actor, Intent

BUILD = """
import sys
from pathlib import Path
import bpy
root = Path(sys.argv[-1])
s = bpy.context.scene
s.frame_end = 3
s.render.fps = 24

def save(name):
    bpy.ops.wm.save_as_mainfile(filepath=str(root / (name + ".blend")))

save("static")
s.camera.keyframe_insert("location",frame=1)
s.camera.location.x += .2
s.camera.keyframe_insert("location",frame=3)
save("travel")
bpy.data.objects["Cube"].name = "proxy.hero"
save("placeholder")
bpy.data.objects["proxy.hero"].name = "Body"
bpy.ops.mesh.primitive_plane_add()
p = bpy.context.object
m = bpy.data.materials.new("screen")
m.use_nodes = True
m.node_tree.nodes.new("ShaderNodeTexImage").image = bpy.data.images.new("still",4,4)
p.data.materials.append(m)
save("card")
bpy.data.objects.remove(p, do_unlink=True)
body = bpy.data.objects["Body"]
import json
(root / "vertex.json").write_text(json.dumps([v * 1000 for v in body.data.vertices[0].co]))
bpy.ops.object.armature_add(enter_editmode=True)
arm = bpy.context.object
arm.name = "Rig"
bone = arm.data.edit_bones.new("Jaw")
bone.head = (0,0,1)
bone.tail = (0,0,2)
bone.parent = arm.data.edit_bones[0]
bpy.ops.object.mode_set(mode="OBJECT")
for name,indices in [("Bone",list(range(7))), ("Jaw",[7])]:
    body.vertex_groups.new(name=name).add(indices,1.0,"REPLACE")
body.modifiers.new("Bind","ARMATURE").object=arm
jaw = arm.pose.bones["Jaw"]
jaw.keyframe_insert("location",frame=1)
jaw.location.x = .35
jaw.keyframe_insert("location",frame=3)
bpy.ops.mesh.primitive_cube_add(location=(2,0,0))
ground = bpy.context.object
ground.name = "Contact"
ground.location = body.data.vertices[0].co - ground.data.vertices[4].co
bpy.ops.mesh.primitive_cube_add(location=(0,0,1.5),size=.4)
hair = bpy.context.object
hair.name="Hair"
save("static_hair")
hair.shape_key_add(name="Basis")
bend = hair.shape_key_add(name="Bend")
bend.data[7].co.x += .05
bend.value = 0
bend.keyframe_insert("value",frame=1)
bend.value = 1
bend.keyframe_insert("value",frame=3)
save("rigged")
skin = bpy.data.materials.new("Skin")
skin.use_nodes = True
bsdf = skin.node_tree.nodes.get("Principled BSDF")
bsdf.subsurface_method = "RANDOM_WALK_SKIN"
bsdf.inputs["Subsurface Weight"].default_value = .5
body.data.materials.clear()
body.data.materials.append(skin)
body.shape_key_add(name="Basis")
for name in ["AU01_L", "duplicate", "empty"]:
    key = body.shape_key_add(name=name, from_mix=False)
    if name != "empty":
        key.data[0].co.x += .1
        key.data[1].co.x += .1
save("controls")
bsdf.inputs["Subsurface Weight"].default_value = 0
save("no_sss")
"""


@pytest.mark.blender
@pytest.mark.skipif(not shutil.which(resolve_blender()), reason="Blender required")
def test_real_saved_scene_audit(tmp_path):
    script = tmp_path / "build.py"
    script.write_text(BUILD)
    result = run_blender_script(script, [str(tmp_path)], blender_args=["--factory-startup"])
    assert result.success, result.stdout + result.stderr
    plan = Intent(
        version="astrally.production/1",
        project="probe",
        request="Animate a camera.",
        method="3d",
        rationale="Volume",
        requirements={"travel": "Move camera"},
        references={},
        cast={},
        moving_camera=True,
        frames=3,
        fps=24,
        width=1920,
        height=1080,
    )
    assert inspect_scene(tmp_path / "travel.blend", plan, 10)["camera_poses"] == 3
    for name, message in (
        ("static", "camera travel"),
        ("placeholder", "Placeholder"),
        ("card", "textured plane"),
    ):
        with pytest.raises(ValueError, match=message):
            inspect_scene(tmp_path / f"{name}.blend", plan, 10)

    plan.cast = {
        "lead": Actor(body="Body", rig="Rig", hands=False, hair="Hair", hair_dynamics=True)
    }
    points = {"lead": [{"a": ["Body", 0], "b": ["Contact", 4]}] * 3}
    rigged = tmp_path / "rigged.blend"
    assert inspect_scene(rigged, plan, 10, points)["dynamic_hair"] == ["lead"]
    landmarks = {
        "lead": dict(
            origin_mm=[0, 0, 0],
            vertices={"tip": 0},
            landmarks_mm={"tip": json.loads((tmp_path / "vertex.json").read_text())},
        )
    }
    inspect_scene(rigged, plan, 6, face_landmarks=landmarks)
    landmarks["lead"].update(skin_material="Skin", controls={"AU01_L": "AU01_L"})
    inspect_scene(tmp_path / "controls.blend", plan, 6, face_landmarks=landmarks)
    with pytest.raises(ValueError, match="Random Walk"):
        inspect_scene(tmp_path / "no_sss.blend", plan, 6, face_landmarks=landmarks)
    for key in ("empty", "duplicate"):
        landmarks["lead"]["controls"]["AU01_R"] = key
        with pytest.raises(ValueError, match="Empty or invalid|Duplicate face control"):
            inspect_scene(tmp_path / "controls.blend", plan, 6, face_landmarks=landmarks)
    del landmarks["lead"]["controls"], landmarks["lead"]["skin_material"]
    landmarks["lead"]["landmarks_mm"]["tip"][0] += 1
    with pytest.raises(ValueError, match="facial landmark"):
        inspect_scene(rigged, plan, 6, face_landmarks=landmarks)
    with pytest.raises(ValueError, match="static"):
        inspect_scene(tmp_path / "static_hair.blend", plan, 10, points)
    with pytest.raises(ValueError, match="contact"):
        inspect_scene(rigged, plan, 10, {"lead": [None] * 3})
    with pytest.raises(ValueError, match="Broken physical contact"):
        inspect_scene(rigged, plan, 10, {"lead": [{"a": ["Body", 0], "b": ["Contact", 5]}] * 3})
    plan.cast["lead"].hands = True
    with pytest.raises(ValueError, match="articulated thumb"):
        inspect_scene(rigged, plan, 8)


@pytest.mark.blender
@pytest.mark.skipif(os.getenv("RUN_WORLD_METAL") != "1", reason="Cycles Metal")
def test_scene_to_reviewed_cut(tmp_path, monkeypatch):
    import subprocess

    from production_fixture import authorize, fixture, populate

    from astrally.direct import shot
    from astrally.movie.assets import write_json
    from astrally.movie.project import read_json, sha256
    from astrally.production import gates

    script = tmp_path / "build.py"
    script.write_text(
        BUILD.split('save("static")')[0]
        + """
obj = bpy.data.objects["Cube"]
obj.keyframe_insert("location",frame=1)
obj.location.x += 1
obj.keyframe_insert("location",frame=3)
save("animated")
"""
    )
    result = run_blender_script(script, [str(tmp_path)], blender_args=["--factory-startup"])
    assert result.success, result.stdout + result.stderr
    keys = fixture(tmp_path, monkeypatch, frames=3, method="3d")
    source = tmp_path / "animated.blend"
    recipe = tmp_path / "recipe.json"
    write_json(
        recipe,
        dict(
            version="astrally.render/1",
            backend="blender",
            width=96,
            height=64,
            fps=24,
            pivot=[0, 0, 0],
            yaw=[0, 0, 0],
            direction="Test",
            origin="Test",
            reference=dict(file="shot.png", sha256=sha256(tmp_path / "shot.png")),
            source=dict(
                kind="blend", samples=2, scene=dict(file=source.name, sha256=sha256(source))
            ),
        ),
    )
    preview = tmp_path / "test.mov"
    cut = tmp_path / "cut.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=96x64:r=24:d=0.125",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=0.125",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            str(preview),
        ],
        check=True,
    )
    populate(tmp_path, recipe, preview, cut, masters={"render_receipt": "render/receipt.json"})
    for n in range(6, 11):
        path = tmp_path / f"gates/{n:02}.json"
        row = read_json(path)
        row["files"]["source"] = source.name
        write_json(path, row)
    out = tmp_path / "render"
    for n in range(1, 12):
        authorize(tmp_path, n, keys)
    shot.render(recipe, out, None)
    shutil.copyfile(preview, cut)
    with pytest.raises(ValueError, match="below 95%"):
        gates.check(tmp_path, 12, prepare=True)
    cut.rename(tmp_path / "rejected.mov")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(out / "movie.mp4"),
            "-i",
            str(preview),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c",
            "copy",
            str(cut),
        ],
        check=True,
    )
    authorize(tmp_path, 12, keys)
    assert authorize(tmp_path, 13, keys)["certified"]
    verified = gates.check(tmp_path)
    assert verified["files"][12]["cut"] == sha256(cut)
    assert verified["lispect"]["theorems"] == 13
    assert verified["lispect"]["obligations"] == 26
