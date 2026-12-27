"""Background Blender only. Self-contained test fixture, never edit an input file."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

if not bpy.app.background or bpy.data.filepath:
    raise RuntimeError("Start from factory defaults without a file")
out, skill = map(Path, sys.argv[sys.argv.index("--") + 1 :])
out.mkdir()
sys.path.insert(0, str(skill / "scripts"))
from sample_blender import extract  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
objects = bpy.data.objects
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 5
scene.render.fps = 24
scene.unit_settings.scale_length = 1
times = [1 + i / 8 for i in range(33)]


def write(name, data):
    with (out / name).open("x") as f:
        json.dump(data, f, indent=2, allow_nan=False)


def make(name, data=None):
    obj = objects.new(name, data)
    scene.collection.objects.link(obj)
    return obj


def mesh(name, points, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], faces)
    data.update()
    return make(name, data)


def group(obj, name, ids, weight=1.0):
    g = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    g.add(list(ids), weight, "REPLACE")


def fixture():
    deck = make("Deck")
    target = make("Ankle")
    target.parent = deck
    rig = make("Rig", bpy.data.armatures.new("Rig"))
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for names, path in [
        (["Thigh", "Shin", "Foot"], [(0, 0, 0.9), (0, 0.15, 0.48), (0, 0, 0.06), (0, 0.1, 0.06)]),
        (["Upper", "Lower"], [(0.5, -0.2, 0), (0.5, 0, 0), (0.5, 0.2, 0)]),
    ]:
        parent = None
        for name, a, b in zip(names, path[:-1], path[1:], strict=True):
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail = a, b
            if parent:
                bone.parent, bone.use_connect = parent, True
            parent = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    bones = rig.pose.bones
    ik = bones["Shin"].constraints.new("IK")
    ik.target, ik.chain_count, ik.use_stretch = target, 2, False
    bones["Foot"].constraints.new("COPY_ROTATION").target = deck
    lower = bones["Lower"]
    lower.rotation_mode = "XYZ"
    for f, x, z, angle in [
        (1, 0, 0.03, 0),
        (2, 0, 0, 30),
        (3, 0.004, 0.003, 90),
        (4, 0, 0, 30),
        (5, 0, 0.04, 0),
    ]:
        deck.location.y = 0.01 * f
        target.location = (x, 0, 0.06 + z)
        lower.rotation_euler.x = math.radians(angle)
        for obj, prop in [(deck, "location"), (target, "location"), (lower, "rotation_euler")]:
            obj.keyframe_insert(data_path=prop, frame=f)
    sole = mesh(
        "Sole",
        [(x, y, 0) for y in (-0.06, 0.08, 0.15) for x in (-0.04, 0.04)],
        [(0, 1, 3, 2), (2, 3, 5, 4)],
    )
    group(sole, "Foot", range(6))
    for j, name in enumerate(["heel.L", "ball.L", "toe.L"]):
        group(sole, name, [2 * j, 2 * j + 1])
    # Circular sections at -200, -100, 0, 100, 200 mm. One contaminated row.
    points = [
        (0.5 + 0.04 * math.cos(i * math.pi / 8), y, 0.04 * math.sin(i * math.pi / 8))
        for y in (-0.2, -0.1, 0, 0.1, 0.2)
        for i in range(16)
    ]
    tube = mesh(
        "Joint",
        points,
        [
            (j + i, j + i + 16, j + (i + 1) % 16 + 16, j + (i + 1) % 16)
            for j in range(0, 64, 16)
            for i in range(16)
        ],
    )
    for j, w in enumerate([0, 0.25, 0.5, 1, 1]):
        for name, weight in [("Upper", 1 - w), ("Lower", w)]:
            if weight:
                group(tube, name, range(j * 16, j * 16 + 16), weight)
    for obj in [sole, tube]:
        obj.modifiers.new("Skin", "ARMATURE").object = rig


def probes(sole, deck, patches):
    """Use every marked surface vertex, fixed for the full half-open plant."""
    contacts = []
    for plant, (name, span) in enumerate(patches):
        idx = sole.vertex_groups[name].index
        ids = [
            v.index
            for v in sole.data.vertices
            if any(g.group == idx and g.weight > 0.5 for g in v.groups)
        ]
        if not ids:
            raise ValueError(name)
        for i in ids:
            contacts.append(
                dict(
                    id=f"{name}.{plant}.{i}",
                    support="floor",
                    point=dict(object=sole.name, vertex=i),
                    frames=span,
                )
            )
    return dict(
        start=1,
        end=5,
        substeps=8,
        meters_per_unit=1,
        supports={"floor": dict(object=deck.name)},
        contacts=contacts,
        rotations={b.name: dict(object="Rig", bone=b.name) for b in objects["Rig"].pose.bones},
    )


def sample(t):
    scene.frame_set(int(t), subframe=t % 1)
    dg = bpy.context.evaluated_depsgraph_get()
    result = {}
    for name in ["Joint", "Sole"]:
        obj = objects[name].evaluated_get(dg)
        result[name] = [obj.matrix_world @ v.co for v in obj.data.vertices]
    return result


def checkpoint(name):
    global scene, objects
    path = str(out / (name + ".blend"))
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
    objects = bpy.data.objects
    scene = bpy.context.scene
    trace = extract(cfg)
    write(name + ".trace.json", trace)
    poses = [sample(t) for t in times]
    write(name + ".points.json", [{k: list(map(list, v)) for k, v in p.items()} for p in poses])
    return trace, poses


def section(p, row):
    pts = p["Joint"]
    return [(pts[row * 16 + i] - pts[row * 16 + i + 8]).length for i in range(8)]


def fix_weights(obj):
    # Only this row is known to belong exclusively to Upper.
    a, b = (obj.vertex_groups[n] for n in ("Upper", "Lower"))
    if a.lock_weight or b.lock_weight or obj.data.users != 1:
        raise ValueError("Protected mesh")
    for i in range(16, 32):
        w = b.weight(i)
        if w > 0 and abs(a.weight(i) + w - 1) < 1e-6:
            a.add([i], a.weight(i) + w, "REPLACE")
            b.remove([i])


def corrective(obj):
    # Equal LBS blend about local X attenuates the Z radius by cos(theta/2).
    if obj.data.shape_keys or obj.modifiers[0].use_deform_preserve_volume:
        raise ValueError("Requires plain linear skinning")
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Flex", from_mix=False)
    for i in range(32, 48):
        key.data[i].co.z *= math.sqrt(2)
    driver = key.driver_add("value").driver
    var = driver.variables.new()
    var.name, var.type = "bend", "TRANSFORMS"
    v = var.targets[0]
    v.id, v.bone_target = objects["Rig"], "Lower"
    v.transform_type, v.transform_space = "ROT_X", "LOCAL_SPACE"
    driver.expression = "min(1,max(0,(1/cos(min(1.57079633,max(0,bend))/2)-1)/0.41421356237))"


def correct_ik(trace):
    # Fixture has unit scale, a rigid horizontal deck and one simultaneous plant.
    rows = [r for r in trace["samples"] if "contacts" in r]
    if [r["frame"] for r in rows] != list(range(8, 25)):
        raise ValueError("Incomplete plant")
    anchors, offsets = {}, {}
    for row in rows:
        errors = []
        for c in cfg["contacts"]:
            k = c["id"]
            p = Vector(row["contacts"][k]["p"]) - Vector(row["supports"]["floor"]["p"])
            anchor = anchors.setdefault(k, Vector((p.x, p.y, 0)))
            errors.append(anchor - p)
        delta = sum(errors, Vector()) / len(errors)
        if delta.length > 0.006 or any((e - delta).length > 0.00001 for e in errors):
            raise ValueError("Non-rigid residual or correction too large")
        offsets[1 + row["frame"] / 8] = delta
    if max(d.length for d in offsets.values()) <= 0.0001:
        return
    ik = objects["Rig"].pose.bones["Shin"].constraints[0]
    offset = make("PlantOffset")
    offset.parent = ik.target
    ik.target = offset
    for t in range(1, 6):
        offset.location = offsets[t] if t in offsets and offsets[t].length > 1e-6 else Vector()
        offset.keyframe_insert(data_path="location", frame=t)


fixture()
cfg = probes(
    objects["Sole"], objects["Deck"], [(n, [2, 4.125]) for n in ("heel.L", "ball.L", "toe.L")]
)
write("probes.json", cfg)
_, base = checkpoint("before")
if min(section(base[16], 1)) < 0.079:
    fix_weights(objects["Joint"])
_, weighted = checkpoint("weights")
if min(section(weighted[16], 2)) < 0.079:
    corrective(objects["Joint"])
trace, shaped = checkpoint("shape")
correct_ik(trace)
_, final = checkpoint("after")
summary = {}
for label, poses in zip(
    ("before", "weights", "shape", "after"), (base, weighted, shaped, final), strict=True
):
    protected = [
        (a - b).length
        for t, p, q in zip(times, base, poses, strict=True)
        for name in p
        for i, (a, b) in enumerate(zip(p[name], q[name], strict=True))
        if (name == "Joint" and not 16 <= i < 48)
        or t in (1, 5)
        or (name == "Sole" and not 2 <= t < 4.125)
    ]
    summary[label] = dict(
        min_diameters_mm=[1000 * min(min(section(p, j)) for p in poses) for j in range(5)],
        protected_max_mm=1000 * max(protected),
    )
write("geometry.json", summary)
print(summary)
if any(abs(x - 80) > 0.01 for x in summary["after"]["min_diameters_mm"]) or any(
    row["protected_max_mm"] > 0.001 for row in summary.values()
):
    raise ValueError("Geometry regression")
