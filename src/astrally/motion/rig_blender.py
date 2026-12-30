"""Blender 5 worker. Input vectors are in the upright armature's rest axes."""

import json
import math
import sys
from pathlib import Path
from time import perf_counter

import bpy
import numpy as np
from bpy_extras.anim_utils import action_ensure_channelbag_for_slot


def controls(scene, job):
    rigs = [
        obj
        for obj in scene.objects
        if obj.type == "ARMATURE" and (not job["rig"] or obj.name == job["rig"])
    ]
    if len(rigs) != 1 or rigs[0].library:
        raise ValueError("Specify one local armature with --rig")
    rig = rigs[0]
    bones = rig.pose.bones
    selected = []
    for side, option in zip("LR", ("left", "right"), strict=True):
        names = (
            [job[option]]
            if job[option]
            else [
                f"{stem}{sep}{side}"
                for stem in ("breast", "breast_01", "Breast")
                for sep in (".", "_")
            ]
        )
        matches = [bones[name] for name in names if name in bones]
        if len(matches) != 1:
            raise ValueError(f"Specify one {side} control with --{option}")
        bone = matches[0]
        if (
            bone.bone.use_connect
            or not bone.bone.use_local_location
            or any(bone.lock_location)
            or bone.constraints
            or bone.bone.inherit_scale != "FULL"
        ):
            raise ValueError(f"Need a free local translation control: {bone.name}")
        selected.append(bone)
    if (
        not selected[0].parent
        or selected[0] == selected[1]
        or selected[0].parent != selected[1].parent
    ):
        raise ValueError("Choose two distinct controls with a shared thorax parent")
    return rig, selected


def new_action(rig, paths):
    ad = rig.animation_data_create()
    if ad.nla_tracks or any(d.data_path in paths for d in ad.drivers):
        raise ValueError("Resolve NLA tracks and target location drivers before baking")
    if ad.action:
        original = ad.action
        if not ad.action_slot or len(original.layers) != 1 or len(original.layers[0].strips) != 1:
            raise ValueError("Expected one active slotted action layer and strip")
        slot = ad.action_slot.identifier
        original.use_fake_user = True
        ad.action = original.copy()
        ad.action_slot = next(s for s in ad.action.slots if s.identifier == slot)
    else:
        ad.action = bpy.data.actions.new("NatuPy")
        ad.action_slot = ad.action.slots.new("OBJECT", rig.name)
    ad.action.name = "NatuPy " + rig.name
    bag = action_ensure_channelbag_for_slot(ad.action, ad.action_slot)
    if any(curve.data_path in paths for curve in bag.fcurves):
        raise ValueError("Target location already animated. Use undriven child controls")
    return bag


def write_curves(bag, paths, frames, values):
    coords = np.empty((len(frames), 2), dtype=np.float32)
    coords[:, 0] = frames
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    modes = np.full(len(frames), linear, dtype=np.int32)
    for side, path in enumerate(paths):
        for axis in range(3):
            curve = bag.fcurves.ensure(path, index=axis)
            keys = curve.keyframe_points
            keys.add(len(frames))
            coords[:, 1] = values[:, side, axis]
            keys.foreach_set("co", coords.ravel())
            keys.foreach_set("interpolation", modes)
            curve.update()


def readback(rig, paths, frames, values, scale):
    ad = rig.animation_data
    bag = action_ensure_channelbag_for_slot(ad.action, ad.action_slot)
    coords = np.empty((len(frames), 2), dtype=np.float32)
    count, error = 0, 0.0
    for side, path in enumerate(paths):
        for axis in range(3):
            keys = bag.fcurves.find(path, index=axis).keyframe_points
            if len(keys) != len(frames):
                raise ValueError("Missing keys after reopening")
            keys.foreach_get("co", coords.ravel())
            if not np.isfinite(coords).all() or not np.array_equal(coords[:, 0], frames):
                raise ValueError("Saved frame mismatch")
            count += len(keys)
            error = max(error, float(np.max(np.abs(coords[:, 1] - values[:, side, axis]))))
    return dict(keys=count, max_error_m=error * scale, action=ad.action.name)


def main(folder):
    job = json.loads((folder / "job.json").read_text())
    offsets = np.load(folder / "offsets.npy", allow_pickle=False)
    scene = bpy.context.scene
    rig, bones = controls(scene, job)
    name = rig.name
    names = [b.name for b in bones]
    paths = [b.path_from_id("location") for b in bones]
    start = scene.frame_start if job["start"] is None else job["start"]
    end = start + len(offsets) - 1
    if start < scene.frame_start or end > scene.frame_end:
        raise ValueError("Samples must fit the scene range")
    if not math.isclose(scene.render.fps / scene.render.fps_base, job["fps"], rel_tol=1e-6):
        raise ValueError("Scene fps must match NatuPy fps")
    scales = rig.matrix_world.to_scale()
    if rig.matrix_world.to_3x3().determinant() <= 0 or not math.isclose(
        min(scales), max(scales), rel_tol=1e-6
    ):
        raise ValueError("Use positive uniform rig scale")
    scale = scene.unit_settings.scale_length * scales[0]
    # Body left/up/forward -> Blender X/Z/-Y, then undo each rest bone's roll.
    xyz = offsets[:, :, [0, 2, 1]] * np.array([1, -1, 1]) / scale
    values = np.empty_like(xyz)
    for i, bone in enumerate(bones):
        values[:, i] = xyz[:, i] @ np.asarray(bone.bone.matrix_local.to_3x3()) + bone.location[:]
    if not np.isfinite(values.astype(np.float32)).all():
        raise ValueError("Unrepresentable local offsets")
    frames = np.arange(start, end + 1, dtype=np.float32)
    bag = new_action(rig, paths)
    begin = perf_counter()
    write_curves(bag, paths, frames, values)
    elapsed = perf_counter() - begin
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=job["out"], copy=True)
    bpy.ops.wm.open_mainfile(filepath=job["out"], load_ui=False, use_scripts=False)
    saved = bpy.context.scene.objects[name]
    result = readback(saved, paths, frames, values, scale)
    result.update(rig=name, controls=names, start=start, end=end, write_seconds=elapsed)
    (folder / "result.json").write_text(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[-1]))
