"""Neutral design authoring on the bundled Studio female cage (Blender, SI units)."""

import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

SURFACE = Path(__file__).resolve().parents[1] / "surface"
sys.path.insert(0, str(SURFACE))
import groom_ir  # noqa: E402

ATLAS = {x["id"]: x for x in json.loads((SURFACE / "data/atlas.v1.json").read_bytes())["templates"]}
EYE = np.array([32.86, -121.52, 1534.43])


def material(name, color, rough=0.46, grain=0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.diffuse_color = (*color, 1)
    tree = m.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Roughness"].default_value = rough
    if grain:
        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = grain
        noise.inputs["Detail"].default_value = 3
        noise.location = (-700, -300)
        tex = tree.nodes.new("ShaderNodeTexCoord")
        tex.location = (-960, -300)
        bump = tree.nodes.new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 0.00006
        bump.inputs["Strength"].default_value = 0.28
        bump.location = (-390, -240)
        tree.links.new(tex.outputs["Object"], noise.inputs["Vector"])
        tree.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return m


def pigment(obj, mat, rgb):
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    layer = obj.data.color_attributes.new(name="Pigment", type="FLOAT_COLOR", domain="POINT")
    rgba = np.column_stack([rgb, np.ones(len(rgb))]).astype("f")
    layer.data.foreach_set("color", rgba.ravel())
    tree = mat.node_tree
    node = tree.nodes.new("ShaderNodeVertexColor")
    node.layer_name = layer.name
    node.location = (-470, 100)
    tree.links.new(node.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])


def points(obj):
    p = np.empty((len(obj.data.vertices), 3), "f")
    obj.data.vertices.foreach_get("co", p.ravel())
    return p.astype(float) * 1000


def smooth(obj):
    obj.data.polygons.foreach_set("use_smooth", np.ones(len(obj.data.polygons), dtype=bool))
    obj.data.update()


def sculpt(p, style):
    x, y, z = p.T
    a = abs(x)
    view = np.clip((-y - 56) / 58, 0, 1)
    eye = np.exp(-(((a - 33) / 23) ** 4) - ((z - 1534) / 18) ** 4) * view
    weight = np.exp(-(((z - 1465) / 66) ** 2)) * view
    q = p.copy()
    q[:, 0] += np.sign(x) * (a - 33) * eye * 0.12 - x * weight * style["jaw"]
    q[:, 1] += view * style["nose"] * np.exp(-((x / 17) ** 2) - ((z - 1502) / 23) ** 2)
    q[:, 2] += (z - 1534.43) * eye * style["eye"] + weight * style["lift"]
    return q


def prepare_body(body, style):
    # The design is neutral. Keep the source armature and animation in the master only.
    for obj in (body, bpy.data.objects["Anatomy.eye.L"], bpy.data.objects["Anatomy.eye.R"]):
        obj.animation_data_clear()
        obj.parent = None
        obj.modifiers.clear()
        if obj.data.shape_keys:
            obj.shape_key_clear()
        obj.vertex_groups.clear()
        orig = points(obj)
        obj.shape_key_add(name="Studio | rest")
        key = obj.shape_key_add(name="Portrait | proportions")
        q = sculpt(orig, style)
        key.data.foreach_set("co", np.ascontiguousarray(q * 0.001, dtype="f").ravel())
        key.value = 1
        smooth(obj)
        sub = obj.modifiers.new("Limit surface", "SUBSURF")
        sub.levels = sub.render_levels = 2
        if obj == body:
            skin(obj, orig, style)
        else:
            obj.data.materials.clear()
            obj.data.materials.append(
                material("Sclera · " + obj.name[-1], (0.76, 0.68, 0.61), 0.19)
            )
    bpy.context.view_layer.update()


def skin(obj, orig, style):
    x, y, z = orig.T
    a = abs(x)
    front = np.clip((-y - 95) / 28, 0, 1)
    rgb = np.tile(np.asarray(style["skin"], float), (len(x), 1))

    def tint(f, color):
        rgb[:] += np.clip(f, 0, 1)[:, None] * (np.array(color) - rgb)

    tint(
        front * 0.48 * np.exp(-(((a - 46) / 22) ** 2) - ((z - 1511) / 18) ** 2), (0.69, 0.22, 0.175)
    )
    tint(front * 0.43 * np.exp(-((a / 15) ** 2) - ((z - 1500) / 12) ** 2), (0.68, 0.245, 0.20))
    tint(
        front * 0.62 * np.exp(-(((a - 34) / 20) ** 4) - ((z - 1538) / 12) ** 2),
        (0.29, 0.075, 0.064),
    )
    tint(
        front * 0.52 * np.exp(-(((a - 32) / 19) ** 4) - ((z - 1527) / 6) ** 2), (0.46, 0.155, 0.145)
    )
    # Pigment follows the actual vermilion loops. Never project a view onto the face.
    u = a / 25
    arch = np.clip(1 - u * u, 0, 1)
    line = 1467.0 - 1.3 * u * u
    half = np.where(z > line, 10.6 * arch**0.82, 11.9 * arch**1.42)
    tint(
        front * np.clip((half + 1.5 - abs(z - line)) / 3, 0, 1) * np.clip((1.10 - u) * 10, 0, 1),
        (0.395, 0.075, 0.078),
    )
    tint(
        front * np.exp(-(((z - line) / 2.35) ** 2)) * np.clip(1.19 - u, 0, 1), (0.106, 0.013, 0.021)
    )
    tint(front * np.exp(-(((a - 9) / 6) ** 2) - ((z - 1491) / 3.8) ** 2), (0.12, 0.035, 0.03))
    # A fitted opaque base is always present underneath the layered costume.
    tint(((z < 1312) & (z > 805) & (a < 205)).astype(float), (0.045, 0.012, 0.019))
    m = material("Skin · rose porcelain", style["skin"], 0.43, 1550)
    s = m.node_tree.nodes["Principled BSDF"]
    s.inputs["Subsurface Weight"].default_value = 0.12
    s.inputs["Subsurface Scale"].default_value = 0.0018
    pigment(obj, m, rgb)


def iris(side, style):
    # A shallow convex cap just anterior to the separate ocular mesh.
    c = EYE.copy()
    c[0] *= side
    n = 144
    theta = np.arange(n) * np.pi * 2 / n
    vertices = [c + [0, -12.35, 0]]
    faces = []
    colors = [[0.004, 0.001, 0.002]]
    rings = np.linspace(0.2, 6.36, 45)
    for j, r in enumerate(rings):
        y = -np.sqrt(12.25**2 - r * r) - 0.09
        limbus = np.clip((6.31 - r) / 0.75, 0, 1)
        spoke = (
            0.9
            + 0.175 * np.sin(theta * 37 + r * 0.63)
            + 0.14 * np.sin(theta * 59 - r * 0.28)
            + 0.12 * np.sin(theta * 81)
        )
        k = (0.9 - 0.38 * np.sin(theta)) * spoke * limbus * np.clip((r - 2.2) / 0.48, 0, 1)
        for i, t in enumerate(theta):
            vertices.append(c + [r * np.cos(t), y, r * np.sin(t)])
            colors.append(np.array([0.009, 0.001, 0.002]) + k[i] * np.array([0.39, 0.018, 0.014]))
            h = 1 + n * j + i
            b = 1 + n * j + (i + 1) % n
            faces.append((0, h, b) if not j else (h - n, h, b, b - n))
    mesh = bpy.data.meshes.new("Radial iris")
    mesh.from_pydata((sculpt(np.array(vertices), style) * 0.001).tolist(), [], faces)
    obj = bpy.data.objects.new("Iris." + ("L" if side > 0 else "R"), mesh)
    bpy.context.collection.objects.link(obj)
    smooth(obj)
    m = material("Garnet · corneal sheen", (0.29, 0.012, 0.009), 0.18)
    s = m.node_tree.nodes["Principled BSDF"]
    s.inputs["Coat Weight"].default_value = 0.6
    s.inputs["Coat Roughness"].default_value = 0.105
    pigment(obj, m, np.array(colors))


def groom(name, guides, sample, mat, radius, spread=0, children=1):
    """Use the actual guide hierarchy. Preserve lid anchors exactly for short fibers."""
    profile = groom_ir.normalize_profile(ATLAS[sample])
    xyz = np.ascontiguousarray(guides, dtype=float) / 1000
    k = len(xyz)
    packet = groom_ir.generate(profile, simulations=k, strands=k * children, authored_xyz=xyz)
    rows = packet.strands
    base = packet.styles[packet.render_parent]
    # The generic spread is in scalp millimetres. Lid groups are already distributed.
    rows[:, :, :3] = base[:, :, :3] + spread * (rows[:, :, :3] - base[:, :, :3])
    rows[:, :, 3] *= radius / rows[0, 0, 3] * 0.001
    data = bpy.data.hair_curves.new(name)
    data.add_curves([rows.shape[1]] * len(rows))
    data.position_data.foreach_set(
        "vector", np.ascontiguousarray(rows[:, :, :3], dtype="f").ravel()
    )
    r = data.attributes.get("radius") or data.attributes.new("radius", "FLOAT", "POINT")
    r.data.foreach_set("value", np.ascontiguousarray(rows[:, :, 3], dtype="f").ravel())
    data.materials.append(mat)
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj["sample"] = sample
    obj["generator"] = "astrally.surface.groom_ir.generate"
    obj["guide_sha256"] = hashlib.sha256(xyz.astype("<f4").tobytes()).hexdigest()
    obj["strand_count"] = len(rows)
    return obj


def face_detail(body, style):
    rng = np.random.default_rng(32)
    ink = material("Lash · charcoal", (0.010, 0.0035, 0.004), 0.46)
    brow = material("Brow · espresso", (0.035, 0.013, 0.009), 0.53)
    v = points(body)
    upper = [6689, 6701, 6695, 7286, 6700, 6696, 6697, 6698, 6702]
    lower = [6688, 6690, 6691, 7288, 6692, 6693, 7290, 6694, 7887, 6702]
    evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())

    def anchor(p):
        found, hit, _, _ = evaluated.closest_point_on_mesh(Vector(p * 0.001))
        if not found:
            raise ValueError("Missing skin attachment")
        return np.array(hit) * 1000

    for side, suffix in [(-1, "R"), (1, "L")]:
        iris(side, style)
        t = np.linspace(0, 1, 10)
        for up, ids in [(True, upper), (False, lower)]:
            ref = sculpt(v[ids] * [side, 1, 1], style)
            strands = []
            for u in np.linspace(0.08, 0.99, 93 if up else 49):
                p = np.array([np.interp(u, np.linspace(0, 1, len(ref)), a) for a in ref.T])
                root = anchor(p)
                length = (4.8 + 4.4 * u if up else 2.3 + 2 * u) * rng.uniform(0.68, 1.08)
                tangent = np.stack(
                    (
                        side * (u - 0.24 + rng.normal(0, 0.10)) * t,
                        -t * 0.96,
                        (0.20 * t + 0.65 * t * t) if up else -0.68 * t,
                    ),
                    axis=1,
                )
                strands.append(root + length * tangent)
            groom(
                ("Upper" if up else "Lower") + " lashes." + suffix,
                strands,
                "upper_real" if up else "lower_real",
                ink,
                0.092 if up else 0.055,
            )
        strands = []
        for u in np.linspace(0, 1, 260):
            x = side * (13 + 44 * u)
            z = (
                1550
                + 7 * np.sin(np.pi * (0.85 * u + 0.10))
                - 5 * u
                + style["brow"]
                + rng.normal(0, 1.25) * (1 - 0.6 * u)
            )
            ok, p, _, _ = evaluated.ray_cast(
                Vector([x * 0.001, -0.24, z * 0.001]), Vector((0, 1, 0))
            )
            if not ok:
                continue
            root = np.array(p) * 1000
            tip = anchor(root + [side * (3 + 4 * u), 0, 4 - 7 * u])
            strands.append(
                root + (tip - root) * t[:, None] + np.sin(np.pi * t[:, None]) * [0, -0.5, 0.65]
            )
        groom("Brow." + suffix, strands, "upper_real", brow, 0.079)
