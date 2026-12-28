"""Exercise a real armature cage with small controlled errors. Blender only."""

import hashlib
import json
import runpy
import sys
from pathlib import Path

import bpy
import numpy as np

root = Path(__file__).resolve().parents[2]
api = runpy.run_path(str(root / "src/astrally/scripts/rig_repair.py"))
out = Path(sys.argv[-1])
body = bpy.data.objects["Anatomy"]
rig = body.find_armature()
body.modifiers.remove(body.modifiers[-1])
scene = bpy.context.scene
floor = bpy.data.objects.new("Test support", None)
scene.collection.objects.link(floor)
arm = rig.pose.bones["Forearm.R"]
arm.rotation_mode = "XYZ"
for t, x in [(1, 0), (2, 0.0002), (3, 0)]:
    arm.rotation_euler.x = t * 0.05
    arm.keyframe_insert(data_path="rotation_euler", frame=t)
    scene.frame_set(t)
    p, faces, _ = api["sample"](body, bpy.context.evaluated_depsgraph_get())
    sole = int(np.argmin(p[:, 2]))
    floor.location = (x, 0, p[sole, 2])
    floor.keyframe_insert(data_path="location", frame=t)
    if t == 2:
        knee = np.array(rig.matrix_world @ rig.pose.bones["Calf.R"].head)
        near = np.argsort(np.linalg.norm(p - knee, axis=1))[:100]
        ids = near[[0, 18, 45, 88]]
        volume = np.linalg.det(p[ids[1:]] - p[ids[0]]) * 1e9 / 6
        if volume < 0:
            ids[[1, 2]] = ids[[2, 1]]
        joint = dict(
            vertices=ids.tolist(),
            cells=[[0, 1, 2, 3]],
            min_ratio=0.999,
            reference_mm3={"2": float(abs(volume) * 1.003)},
        )
source = out / "source.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(source), copy=True)
plan = out / "plan.json"
cfg = dict(
    sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    body=body.name,
    garments=[],
    apply=True,
    start=1,
    end=3,
    protected=[1, 3],
    max_mm=1,
    max_edge_strain=0.10,
    tolerance_mm=0.01,
    clearance_mm=0.1,
    contacts=[dict(start=1, end=4, support=floor.name, vertices=[sole])],
    joints=[joint],
)
plan.write_text(json.dumps(cfg))
api["run"](source, plan, out / "test")
report = json.loads((out / "test/report.json").read_text())
assert report["status"] == "candidate"
for stage in ["before", "after"]:
    row = report[stage]["2"]
    print(stage, row["contacts"], row["joints"], len(row["self_hits"]), report["protected_max_mm"])
assert report["before"]["3"]["contacts"]["0"]["travel_mm"][0] > 0.39
assert report["after"]["3"]["contacts"]["0"]["travel_mm"][0] < 0.001
assert abs(report["after"]["2"]["joints"]["0"]["ratio"] - 1) < 0.0001

# A separate analytical fixture with a crossing triangle on top and cloth below.
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def mesh(name, points, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], faces)
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    return obj


rig = bpy.data.objects.new("TestRig", bpy.data.armatures.new("TestRig"))
scene.collection.objects.link(rig)
points = [(x, y, z) for z in (-1, 1) for x, y in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]
points.extend([(0, 0.1, 0.999), (0.2, 0.1, 1.001), (0, 0.3, 1.001)])
obj = mesh(
    "Body",
    points,
    [
        (3, 2, 1, 0),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
        (8, 9, 10),
    ],
)
obj.modifiers.new("Skin", "ARMATURE").object = rig
mesh("Cloth", [(0, 0, -0.999), (0.1, 0, -1.001), (0, 0.1, -1.001)], [(0, 1, 2)])
source = out / "cross.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(source), copy=True)
cfg.update(
    body="Body",
    sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    garments=["Cloth"],
    garment_masks={"Cloth": [0]},
    contacts=[],
    joints=[],
    self_targets={"2": [dict(vertices=[8], world_m=[[0, 0.1, 1.001]])]},
    max_mm=3,
)
plan = out / "cross.json"
plan.write_text(json.dumps(cfg))
api["run"](source, plan, out / "collision")
report = json.loads((out / "collision/report.json").read_text())
for stage in ["before", "after"]:
    row = report[stage]["2"]
    print(stage, row)
    assert bool(row["self_hits"]) == (stage == "before")
    assert bool(row["garments"]["Cloth"]["intersections"]) == (stage == "before")
    assert bool(row["garments"]["Cloth"]["inside"]) == (stage == "before")
assert report["before"]["1"] == report["after"]["1"]
assert report["before"]["3"] == report["after"]["3"]

# The cloth starts clear. Expanding the lower cage at a fractional time would
# push its bottom face through vertex 0 without a second surface query.
bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
cloth = bpy.data.objects["Cloth"]
for v, co in zip(
    cloth.data.vertices,
    [(-0.9, -0.8, -1.0003), (-0.7, -0.8, -1.003), (-0.9, -0.6, -1.003)],
    strict=True,
):
    v.co = co
cloth.data.update()
source = out / "coupled.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(source), copy=True)
cfg.update(
    sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    substeps=2,
    protected=[1, 2, 3],
    protected_vertices={"Cloth": [1, 2]},
    joints=[
        dict(
            vertices=[0, 1, 3, 4],
            cells=[[0, 1, 2, 3]],
            min_ratio=0.999,
            reference_mm3={"1.5": 8e9 / 6 * 1.001**3},
        )
    ],
    self_targets={},
)
plan = out / "coupled.json"
plan.write_text(json.dumps(cfg))
# The top face moves into the crossing triangle. Keep this as a rejection test.
try:
    api["run"](source, plan, out / "new-crossing")
except ValueError as exc:
    assert "New self intersection" in str(exc)
else:
    raise AssertionError("Accepted a new crossing")
assert not (out / "new-crossing/candidate.blend").exists()

# Independent closed triangulated box for the cloth-only interaction.
bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
obj = bpy.data.objects["Body"]
data = bpy.data.meshes.new("Closed")
faces = [tuple(t.vertices) for t in obj.data.loop_triangles if max(t.vertices) < 8]
data.from_pydata(points[:8], [], faces)
data.update()
obj.data = data
source = out / "closed.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(source), copy=True)
cfg["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
plan = out / "closed.json"
plan.write_text(json.dumps(cfg))
api["run"](source, plan, out / "coupled")
report = json.loads((out / "coupled/report.json").read_text())
assert report["status"] == "candidate"
assert [(e["mesh"], e["frame"]) for e in report["edits"]] == [("Body", 1.5), ("Cloth", 1.5)]
for stage in ("before", "after"):
    garment = report[stage]["1.5"]["garments"]["Cloth"]
    assert not garment["inside"] and not garment["intersections"]
assert report["protected_max_mm"] <= 0.001
