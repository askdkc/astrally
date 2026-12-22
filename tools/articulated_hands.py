"""Rebuild the optional finger rig from the unmodified Gym Fitness Ladies master.

Run inside factory-startup Blender. The diagnostic pose markers are independent
studies. Test fixtures are hidden from rendering and never used as production art.
"""

import hashlib
import json
import sys
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

SOURCE = "c0bbc0a161043ccd54fb68c58c5d6102c234b1c5b0825e2167d2f1ac650585ec"
# Cross-section centres in mm. Wrist chart: ulnar, distal, dorsal.
CENTRES = {
    "thumb": [(-31, 8, -10), (-59, 21, -13), (-76, 40, -15), (-89, 53, -16)],
    "index": [(-46, 77, 15), (-60, 106, 16), (-68, 124, 11), (-71, 135, 10)],
    "middle": [(-20, 80, 17), (-29, 115, 21), (-36, 137, 14), (-39, 155, 11)],
    "ring": [(3, 79, 13), (0, 110, 17), (-5, 134, 9), (-8, 150, 4)],
    "pinky": [(27, 73, 6), (33, 101, 6), (34, 119, 3), (34, 132, 1)],
}
REST = np.array(list(CENTRES.values()), float)
AXES = np.array(
    [
        [-0.05011149, 0.98975815, -0.13366991],
        [-0.35347968, -0.14275146, -0.9244858],
        [-0.93409893, 0.00092224, 0.35701288],
    ]
)
WRIST = np.array([-0.354, -0.042, 0.837])


def chart(side):
    sign = np.array([-1, 1, 1]) if side == "l" else np.ones(3)
    return WRIST * sign, AXES * sign


def smooth(x):
    t = x.clip(0, 1)
    return t * t * (3 - 2 * t)


def weights(points):
    # Project onto the closest digit, then partition the wrist's original weight
    # across neighbouring joints with continuous falloff along the chain.
    delta = np.diff(REST, axis=1)
    lengths = np.linalg.norm(delta, axis=2)
    direction = delta / lengths[:, :, None]
    rel = points[:, None, None, :] - REST[:, :3]
    projections = (rel * direction).sum(3)
    distances = np.linalg.norm(rel - projections.clip(0, lengths)[..., None] * direction, axis=3)
    digit, segment = np.divmod(distances.reshape(len(points), 15).argmin(1), 3)
    index = (np.arange(len(points)), digit, segment)
    along = projections[index] + np.cumsum(lengths, 1)[digit, segment] - lengths[digit, segment]
    share = smooth((along + np.where(digit == 0, 12, 8)) / np.where(digit == 0, 31, 19))
    share *= np.where(digit == 0, smooth((-points[:, 0] - 27) / 18), 1)
    share *= smooth((33 - distances[index]) / 12)
    width = np.where(digit == 0, 6, 12)
    first = smooth((along - lengths[digit, 0] + width) / (2 * width))
    second = smooth((along - lengths[digit, 0] - lengths[digit, 1] + 5) / 10)
    return digit, share[:, None] * np.stack([1 - first, first - second, second], 1)


def bind(body, rig, side):
    origin, basis = chart(side)
    wrist = "hand_" + side
    rig.data.bones["Hand." + side.upper()].name = wrist
    bpy.ops.object.mode_set(mode="EDIT")
    bones = rig.data.edit_bones
    groups = []
    for name, centres in CENTRES.items():
        parent = bones[wrist]
        chain = []
        path = origin + np.asarray(centres) @ basis / 1000
        for k in range(3):
            bone = bones.new(f"{name}_{k + 1:02}_{side}")
            bone.head, bone.tail = path[k], path[k + 1]
            bone.parent = parent
            bone.use_connect = k > 0
            bone.align_roll(Vector(-basis[2]))
            chain.append(body.vertex_groups.new(name=bone.name))
            parent = bone
        groups.append(chain)
    bpy.ops.object.mode_set(mode="OBJECT")
    group = body.vertex_groups[wrist]
    original = [
        (v.index, g.weight)
        for v in body.data.vertices
        for g in v.groups
        if g.group == group.index and g.weight > 0
    ]
    points = np.array([body.data.vertices[i].co[:] for i, _ in original])
    local = (points - origin) @ basis.T * 1000
    digits, shares = weights(local)
    # Spread CMC opposition over the thenar eminence. Keep the original
    # wrist/finger partition exact and pin the distal joints and wrist seam.
    links = {idx: [] for idx, _ in original}
    for edge in body.data.edges:
        i, j = edge.vertices
        if i in links and j in links:
            links[i].append(j)
            links[j].append(i)
    thumb = np.zeros(len(body.data.vertices))
    free = {}
    for k, (idx, weight) in enumerate(original):
        if digits[k] == 0:
            thumb[idx] = shares[k, 0]
        x, y, _ = local[k]
        if (
            -56 < x < 0
            and -6 < y < 60
            and weight > 0.95
            and shares[k, 1:].sum() == 0
            and (digits[k] == 0 or shares[k, 0] == 0)
        ):
            free[k] = idx
    for _ in range(7):
        last = thumb.copy()
        for idx in free.values():
            thumb[idx] = 0.4 * last[idx] + 0.6 * np.mean(last[links[idx]])
    for k, idx in free.items():
        digits[k] = 0
        shares[k, 0] = thumb[idx]
    for (idx, weight), d, part in zip(original, digits, shares, strict=True):
        if part.sum() <= 0:
            continue
        group.add([idx], max(0.0, weight * (1 - part.sum())), "REPLACE")
        for target, fraction in zip(groups[d], part, strict=True):
            if fraction > 0:
                target.add([idx], weight * fraction, "REPLACE")


def pose(rig, frame, angles):
    for side in ("l", "r"):
        sign = 1 if side == "r" else -1
        for name, (bend, spread, twist, mid, tip) in zip(CENTRES, angles, strict=True):
            for k, value in enumerate((bend, mid, tip), 1):
                bone = rig.pose.bones[f"{name}_{k:02}_{side}"]
                bone.rotation_mode = "XYZ"
                bone.rotation_euler = (
                    radians(value),
                    radians(twist) * sign if k == 1 else 0,
                    radians(spread) * sign if k == 1 else 0,
                )
                bone.keyframe_insert("rotation_euler", frame=frame, group=bone.name)


def fixture(body, side, key, study):
    origin, basis = chart(side)
    center = origin + np.array(study["center"]) @ basis / 1000
    if key == "hold":
        # Paired hand from the opposite side of the very same evaluated pose.
        mesh = body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        offset, partner = chart("l" if side == "r" else "r")
        coords = (np.array([v.co[:] for v in mesh.vertices]) - offset) @ partner.T
        subset = np.flatnonzero(
            (coords[:, 1] > -0.18) & (abs(coords[:, 0]) < 0.115) & (abs(coords[:, 2]) < 0.105)
        )
        ids = {idx: j for j, idx in enumerate(subset)}
        polys = [
            [ids[i] for i in p.vertices] for p in mesh.polygons if all(i in ids for i in p.vertices)
        ]
        data = bpy.data.meshes.new("Partner")
        data.from_pydata((center - coords[subset] @ basis).tolist(), [], polys)
        data.update()
        obj = bpy.data.objects.new("Partner", data)
        bpy.context.collection.objects.link(obj)
    else:
        axis = Vector(np.array(study["axis"]) @ basis).normalized()
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=96,
            radius=study["radius"] / 1000,
            depth=0.17 if key == "microphone" else 0.15,
            location=center,
        )
        obj = bpy.context.object
        obj.rotation_euler = axis.to_track_quat("Z", "Y").to_euler()
    obj.name = f"Study.{key}.{side}"
    obj.hide_render = True
    obj.hide_set(True)
    obj["pose_frame"] = study["frame"]


def refine(body):
    # Freeze one subdivision level in bind space. Evaluate the same linear
    # stencil for the Basis and every relative key before restoring skinning.
    armature = next(m for m in body.modifiers if m.type == "ARMATURE")
    finish = next(m for m in body.modifiers if m.type == "SUBSURF")
    armature.show_viewport = False
    keys = list(body.data.shape_keys.key_blocks)[1:]
    values = [(key.name, key.value, key.slider_max) for key in keys]

    def evaluate():
        dg = bpy.context.evaluated_depsgraph_get()
        return bpy.data.meshes.new_from_object(
            body.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg
        )

    for key in keys:
        key.value = 0
    base = evaluate()
    shapes = []
    for key in keys:
        key.value = 1
        sample = evaluate()
        coords = np.empty(3 * len(base.vertices), "f4")
        sample.vertices.foreach_get("co", coords)
        shapes.append(coords)
        bpy.data.meshes.remove(sample)
        key.value = 0
    body.modifiers.remove(finish)
    body.data = base
    body.shape_key_add(name="Basis", from_mix=False)
    for (name, value, maximum), coords in zip(values, shapes, strict=True):
        key = body.shape_key_add(name=name, from_mix=False)
        key.data.foreach_set("co", coords)
        key.slider_max = maximum
        key.value = value
    armature.show_viewport = True
    bpy.context.view_layer.update()


def main():
    src, recipe, out = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    if hashlib.sha256(src.read_bytes()).hexdigest() != SOURCE or out.exists():
        raise ValueError("Need original Gym Fitness Ladies and a fresh destination")
    studies = json.loads(recipe.read_text())
    bpy.ops.wm.open_mainfile(filepath=str(src.resolve()), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    scene.frame_set(1)
    body = scene.objects["Anatomy"]
    rig = scene.objects["FitnessRig"]
    bpy.context.view_layer.objects.active = rig
    for side in ("l", "r"):
        bind(body, rig, side)
    refine(body)
    scene.timeline_markers.new("Hands / open", frame=25)
    for frame in (1, 25, 30):
        pose(rig, frame, [[0] * 5] * 5)
    for key, study in studies.items():
        pose(rig, study["frame"], study["angles"])
        scene.timeline_markers.new("Hands / " + key, frame=study["frame"])
    scene.frame_end = 30
    for key, study in studies.items():
        if "center" in study:
            scene.frame_set(study["frame"])
            for side in ("l", "r"):
                fixture(body, side, key, study)
    scene.frame_set(1)
    bpy.ops.object.select_all(action="DESELECT")
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    scene["hand_scope"] = "Technical pose studies only. Contact and drawing approval pending."
    bpy.ops.wm.save_as_mainfile(filepath=str(out.resolve()), compress=True, copy=True)


if __name__ == "__main__":
    main()
