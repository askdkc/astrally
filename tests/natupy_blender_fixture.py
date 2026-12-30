"""Headless Blender integration fixture and matched key-writing benchmark."""

import json
import runpy
import sys
from pathlib import Path
from time import perf_counter

import bpy
import numpy as np

worker = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "src/astrally/motion/rig_blender.py")
)
folder = Path(sys.argv[-1])
scene = bpy.context.scene
if "--check" in sys.argv:
    rig = scene.objects["Armature"]
    assert "Original" in bpy.data.actions and rig.animation_data.action.name.startswith("NatuPy")
    track = json.loads((folder / "track.json").read_text())
    for i, row in enumerate(track["displacements_m"], 1):
        scene.frame_set(i)
        parent = rig.pose.bones[0]
        for side in "LR":
            child = rig.pose.bones["breast_" + side]
            delta = child.head - parent.head - child.bone.head_local
            x, y, z = row[side]["N3"]
            assert np.allclose(delta, [x, -z, y], atol=1e-7)
    assert abs(parent.location.z - 0.12) < 1e-6
    (folder / "checked").touch()
    sys.exit(0)
scene.render.fps = 30
bpy.ops.object.armature_add(enter_editmode=True)
rig = bpy.context.object
root = rig.data.edit_bones[0]
for side, sign in zip("LR", (1, -1), strict=True):
    b = rig.data.edit_bones.new("breast_" + side)
    b.head = (0.1 * sign, 0, 0.5)
    b.tail = (0.1 * sign, -0.1, 0.5)
    b.roll = sign * 0.7
    b.parent = root
bpy.ops.object.mode_set(mode="POSE")
root = rig.pose.bones[0]
root.keyframe_insert("location", frame=1)
root.location.z = 0.12
root.keyframe_insert("location", frame=4)
rig.animation_data.action.name = "Original"
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.wm.save_as_mainfile(filepath=str(folder / "input.blend"))
bones = [rig.pose.bones["breast_" + s] for s in "LR"]
paths = [b.path_from_id("location") for b in bones]
results = []
for n in (120, 3600, 36000) if "--bench" in sys.argv else ():
    frames = np.arange(1, n + 1, dtype=np.float32)
    values = np.sin(frames[:, None, None] * 0.1 + np.arange(6).reshape(1, 2, 3)) * 0.01
    times = {}
    for mode in ("bulk", "standard"):
        rig.animation_data_clear()
        bag = worker["new_action"](rig, paths)
        begin = perf_counter()
        if mode == "bulk":
            worker["write_curves"](bag, paths, frames, values)
        else:
            for frame, row in enumerate(values, 1):
                for bone, location in zip(bones, row, strict=True):
                    bone.location = location
                    bone.keyframe_insert("location", frame=frame)
            for curve in bag.fcurves:
                for key in curve.keyframe_points:
                    key.interpolation = "LINEAR"
                curve.update()
        times[mode] = perf_counter() - begin
        check = worker["readback"](rig, paths, frames, values, 1)
        assert check["keys"] == 6 * n and check["max_error_m"] < 1e-6
    results.append(dict(frames=n, **times, speedup=times["standard"] / times["bulk"]))
    (folder / "bench.json").write_text(json.dumps(results))
