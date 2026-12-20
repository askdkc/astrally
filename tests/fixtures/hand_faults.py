"""Create disposable neutral and fault poses from the optional 50-bone candidate."""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion

out = Path(sys.argv[sys.argv.index("--") + 1])
out.mkdir()
scene = bpy.context.scene
scene.frame_set(193)
rig = scene.objects["FitnessRig"]
body = scene.objects["Anatomy"]
assert len(rig.data.bones) == 50 and len(body.data.vertices) == 10582
rig.animation_data_clear()
# Match the kit reconstruction, which omitted the original shape keys.
for key in body.data.shape_keys.key_blocks:
    key.value = 0
for b in rig.data.bones:
    b.name = b.name.lower().replace(".", "_")
for m in body.modifiers:
    if m.type == "ARMATURE":
        m.use_deform_preserve_volume = False
    if m.type == "SUBSURF":
        m.show_viewport = False
bpy.context.view_layer.update()
bones = rig.pose.bones
wrist = bones["hand_r"].head.copy()
up = (bones["middle_01_r"].head - wrist).normalized()
normal = (bones["index_01_r"].head - bones["pinky_01_r"].head).cross(up).normalized()
axis = up.cross(normal).normalized()
middle = bones["middle_02_r"]
bpy.ops.mesh.primitive_cylinder_add(
    vertices=48,
    radius=0.012,
    depth=0.12,
    location=rig.matrix_world @ ((middle.head + middle.tail) / 2),
)
cylinder = bpy.context.object
cylinder.name = "TestCylinder"
cylinder.rotation_euler.x = math.pi / 2
bpy.ops.mesh.primitive_plane_add(
    size=0.26, location=rig.matrix_world @ (wrist + 0.075 * up + 0.14 * normal)
)
cover = bpy.context.object
cover.name = "Screen"
cover.rotation_euler = Matrix((axis, up, normal)).transposed().to_euler()
# A non-deform mask must not affect digit attribution.
body.vertex_groups.new(name="Cloth pins").add(list(range(len(body.data.vertices))), 1, "REPLACE")
controlled = [
    bones[f"{d}_{i:02}_r"] for d in ("index", "middle", "ring", "pinky") for i in (1, 2, 3)
]
for b in controlled:
    b.rotation_mode = "QUATERNION"
    b.matrix_basis = Matrix.Identity(4)
rest = {b.name: b.matrix.copy() for b in controlled}
for frame in range(1, 5):
    for i, b in enumerate(controlled):
        angle = (32, 40, 20.8)[i % 3] if frame == 2 else 28 if frame == 3 and i == 0 else 0
        direction = normal if frame == 3 else axis
        b.rotation_quaternion = Quaternion(
            rest[b.name].to_3x3().inverted() @ direction, math.radians(angle)
        )
        b.scale.y = 1.4 if frame == 4 and i == 1 else 1
        for prop in ("rotation_quaternion", "scale"):
            b.keyframe_insert(data_path=prop, frame=frame)
scene.frame_set(1)
bpy.ops.wm.save_as_mainfile(filepath=str(out / "faults.blend"), copy=True)
