"""Technical wardrobe regression, no cast, no production files."""

import hashlib
import json
import math
import struct
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np

if not bpy.app.background or "--" not in sys.argv or bpy.data.filepath:
    raise ValueError("use a new background process and -- NEW_DIRECTORY")
D = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
D.mkdir()
kind = "scarf"
base = Path(__file__).resolve().parents[1] / "fab-assets/female/female_body_base.glb"
with base.open("rb") as f:
    if (
        hashlib.file_digest(f, "sha256").hexdigest()
        != "8835ba47243868562175115e52d76dad3516c07e88ec05091d809283d9137bf8"
    ):
        raise ValueError("expected the bundled body sample")
    f.seek(12)
    size, _ = struct.unpack("<II", f.read(8))
    doc = json.loads(f.read(size))
    f.read(8)
    buf = f.read()


def accessor(index):
    a = doc["accessors"][index]
    view = doc["bufferViews"][a["bufferView"]]
    width = {"VEC3": 3, "SCALAR": 1}[a["type"]]
    return np.frombuffer(
        buf,
        offset=view.get("byteOffset", 0) + a.get("byteOffset", 0),
        count=a["count"] * width,
        dtype={5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]],
    ).reshape(-1, 3)


part = doc["meshes"][0]["primitives"][0]
raw = {"v": accessor(part["attributes"]["POSITION"]), "tri": accessor(part["indices"])}

bpy.ops.wm.read_factory_settings(use_empty=True)
s = bpy.context.scene
s.render.fps = 60
s.frame_start = 1
s.frame_end = 60
s.render.engine = "BLENDER_WORKBENCH"
s.render.resolution_percentage = 100

sh = s.display.shading
sh.light = "STUDIO"
sh.color_type = "MATERIAL"
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.background_type = "WORLD"
world = bpy.data.worlds.new("Slate")
world.color = (1.0, 1.0, 1.0)
s.world = world
s.view_settings.view_transform = "Standard"
bpy.ops.object.camera_add(location=(0, -2, -0.07))
cam = bpy.context.object
cam.data.type = "ORTHO"
s.camera = cam
bpy.ops.object.armature_add()
rig = bpy.context.object
bone = rig.pose.bones[0]
bone.rotation_mode = "XYZ"
for i in range(60):
    bone.rotation_euler[1] = 0.55 * math.sin(i * 0.18)
    bone.location.x = -0.119 * math.sin(bone.rotation_euler[1])
    bone.keyframe_insert("rotation_euler", frame=i + 1)
    bone.keyframe_insert("location", frame=i + 1)


def garment(name, v, t, color):
    m = bpy.data.meshes.new(name)
    m.from_pydata(v, [], t)
    m.update()
    o = bpy.data.objects.new(name, m)
    s.collection.objects.link(o)
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    m.materials.append(mat)
    m.uv_layers.new()
    for polygon in m.polygons:
        polygon.use_smooth = True
    group = o.vertex_groups.new(name=bone.name)
    group.add(list(range(len(v))), 1.0, "REPLACE")
    mod = o.modifiers.new("Scarf rig", "ARMATURE")
    mod.object = rig
    return o


s.render.resolution_x = 940
s.render.resolution_y = 720
s.display.render_aa = "16"
sh.show_specular_highlight = False
sh.show_object_outline = True
sh.object_outline_color = (0.05, 0.014, 0.01)
cam.rotation_euler = (math.pi / 2, 0, 0)
cam.data.ortho_scale = 0.47
# Collision region of the female base. Only cuts outside the scarf are capped.

v, idx = np.unique(raw["v"], axis=0, return_inverse=True)
v[:, 2] -= 1.43
body = garment("Torso", v.tolist(), idx[raw["tri"]].tolist(), (0.25, 0.36, 0.46))
bm = bmesh.new()
bm.from_mesh(body.data)
for point, normal in [
    ((0, 0, -0.35), (0, 0, 1)),
    ((0, 0, 0.13), (0, 0, -1)),
    ((-0.202, 0, 0), (1, 0, 0)),
    ((0.202, 0, 0), (-1, 0, 0)),
]:
    bmesh.ops.bisect_plane(
        bm,
        geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
        plane_co=point,
        plane_no=normal,
        clear_inner=True,
        dist=0.000001,
    )
bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary])
bmesh.ops.triangulate(bm, faces=list(bm.faces))
bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
assert all(e.is_manifold for e in bm.edges)
bm.to_mesh(body.data)
bm.free()
body.vertex_groups[0].add(list(range(len(body.data.vertices))), 1.0, "REPLACE")
body.hide_render = True


def xyz(x, y, depth):
    return ((x - 1155) * 0.001, depth * 0.001, (284 - y) * 0.001)


def surface(name, grid, color):
    rows = len(grid)
    n = len(grid[0])
    t = []
    for j in range(rows - 1):
        for i in range(n - 1):
            k = j * n + i
            t.append([k, k + n, k + n + 1, k + 1])
    o = garment(name, [v for row in grid for v in row], t, color)
    for loop in o.data.loops:
        i = loop.vertex_index
        o.data.uv_layers[0].data[loop.index].uv = (i % n / (n - 1), 1 - i // n / (rows - 1))
    return o


orange = (0.98, 0.202, 0.048)
# Cloth band around the neck. A folded rolled rim and an inset rear arc.
outline = [
    (1144, 268, 284, -148),
    (1116, 246, 286, -127),
    (1082, 232, 283, -93),
    (1055, 226, 273, -67),
    (1039, 223, 258, -46),
    (1029, 220, 245, -26),
    (1027, 217, 237, -3),
    (1044, 210, 237, 32),
    (1063, 206, 243, 52),
    (1100, 209, 241, 76),
    (1155, 213, 241, 86),
]
outline = outline + [(2310 - x, a, b, d) for x, a, b, d in outline[-2::-1]]


def smooth(rows):
    a = np.array(rows, float)
    for _ in range(2):
        a = np.vstack(
            [
                a[0],
                np.stack(
                    [0.75 * a[:-1] + 0.25 * a[1:], 0.25 * a[:-1] + 0.75 * a[1:]], axis=1
                ).reshape(-1, a.shape[1]),
                a[-1],
            ]
        )
    return a


band = smooth(smooth(outline))


def fold(x, d, u):
    f = math.exp(-(((x - 1155) / 60) ** 2))
    if d > 0:
        return 4 * math.sin(math.pi * u) * min(1, d / 55) ** 2
    return (
        min(1, -d / 50) ** 2
        * f
        * (-5 * math.sin(math.pi * u) + 4.7 * math.sin(4 * math.pi * u + abs(x - 1155) * 0.03))
    )


# Sweep a flattened section normal to the path in the horizontal plane.
# A continuous underside keeps the return smooth in both three-quarter views.
def rolled_band():
    tangent = np.gradient(band[:, [0, 3]], axis=0)
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    points = []
    faces = []
    sides = 40
    for j, ((x, a, b, d), (dx, dy)) in enumerate(zip(band, tangent, strict=True)):
        for k in range(sides):
            angle = 2 * math.pi * k / sides
            u = (1 + math.cos(angle)) / 2
            width = 3 + 3 * math.exp(-(((d + 18) / 48) ** 2))
            offset = width * math.sin(angle)
            points.append(xyz(x - dy * offset, a + (b - a) * u, d + dx * offset + fold(x, d, u)))
            if j:
                i = (j - 1) * sides + k
                nxt = (j - 1) * sides + (k + 1) % sides
                faces.append([i, nxt, nxt + sides, i + sides])
    obj = garment("Bias band", points, faces, orange)
    for loop in obj.data.loops:
        j, k = divmod(loop.vertex_index, sides)
        obj.data.uv_layers[0].data[loop.index].uv = (j / (len(band) - 1), k / sides)


rolled_band()
knot = smooth([(265, 9), (267, 17), (274, 20), (281, 19), (290, 15), (298, 13), (301, 7)])
surface(
    "Knot",
    [
        [
            xyz(
                1155 + r * math.sin(a),
                y + 1.6 * math.cos(2 * a),
                -155 - (10 + 4 * math.cos(5 * a)) * math.cos(a),
            )
            for a in np.linspace(-math.pi, math.pi, 42)
        ]
        for y, r in knot
    ],
    orange,
)
controls = [
    (287, 1136, 1152),
    (304, 1115, 1153),
    (320, 1100, 1154.55),
    (340, 1088, 1154.55),
    (360, 1081, 1153),
    (380, 1077, 1149),
    (400, 1077, 1140),
    (420, 1079, 1128),
    (440, 1082, 1116),
    (460, 1086, 1106),
    (480, 1091, 1100),
    (494, 1095, 1097),
]
config = dict(
    first=1, last=60, body="Torso", substeps=8, samples_per_frame=4, iterations=28, layers=[]
)
for sign, name in [(1, "Port"), (-1, "Starboard")]:
    grid = []
    for y, left, right in smooth(controls)[::2]:
        if y > 477:
            break
        t = (y - 290) / 204
        row = []
        for u in np.linspace(0, 1, 7):
            x = 1155 + (left + u * (right - left) - 1155) * sign
            if sign == -1:
                x -= (
                    np.interp(t, [0, 0.18, 0.42, 0.65, 0.8, 1], [0, 2.1, 3, 3.4, 2.8, 1]) * (1 - u)
                    + np.interp(t, [0, 0.28, 0.46, 0.66, 0.82, 1], [0, 0.4, 3.5, 8.4, 6, 2]) * u
                )
            else:
                x += np.interp(t, [0, 0.24, 0.51, 0.72, 1], [0, 0.4, 0.85, 0.8, 0]) * u
            depth = (
                -150
                - 3 * math.sin(math.pi * t)
                + min(1, (right - left) / 30)
                * (
                    4.7 * math.cos(math.tau * u + 1.3 * t)
                    + 6 * math.sin(4 * math.pi * u) * math.exp(-t * 7)
                )
            )
            row.append(xyz(x, y, depth))
        grid.append(row)
    n = 7
    v = [x for row in grid for x in row] + [xyz(1096 if sign == 1 else 1211, 495, -149)]
    t = [[i, i + n, i + n + 1, i + 1] for i in range(len(v) - n - 1) if i % n != n - 1]
    t.extend([[i, len(v) - 1, i + 1] for i in range(len(v) - n - 1, len(v) - 2)])
    o = garment(name, v, t, orange)
    for loop in o.data.loops:
        i = loop.vertex_index
        o.data.uv_layers[0].data[loop.index].uv = (
            0.5 if i == len(v) - 1 else i % n / (n - 1),
            1 - i // n / len(grid),
        )
    config["layers"].append(
        dict(
            name=name, pins=list(range(21)), fabric=dict(thickness=0.0005, bending_rigidity=0.00026)
        )
    )
s.frame_set(1)
with (D / (kind + "-config.json")).open("x") as f:
    json.dump(config, f)
bpy.ops.wm.save_as_mainfile(filepath=str(D / (kind + ".blend")), copy=True)
