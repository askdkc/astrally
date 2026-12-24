"""Metric UVs and optional, relightable finish layers for Cycles architecture."""

from pathlib import Path

import bpy
from checkpoints import digest
from mathutils import Vector


def project(mesh, repeat, timber):
    """Project by face in object metres. Align horizontal grain with each timber."""
    uv = mesh.uv_layers.new(name="Material metres")
    axes = [Vector(v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    grain = {}
    if timber:
        # Members are disconnected even where the joinery touches.
        adjacent = [set() for _ in mesh.vertices]
        for edge in mesh.edges:
            a, b = edge.vertices
            adjacent[a].add(b)
            adjacent[b].add(a)
        for start in range(len(adjacent)):
            if start in grain:
                continue
            island = {start}
            pending = [start]
            while pending:
                new = adjacent[pending.pop()] - island
                island.update(new)
                pending.extend(new)
            points = [mesh.vertices[i].co for i in island]
            extent = [max(c) - min(c) for c in zip(*points, strict=True)]
            direction = axes[extent.index(max(extent))]
            grain.update(dict.fromkeys(island, direction))
    for face in mesh.polygons:
        normal = face.normal
        u = grain.get(face.vertices[0], axes[0])
        if abs(normal.dot(u)) > 0.95:
            u = axes[1] if abs(normal.y) < 0.95 else axes[2]
        v = normal.cross(u).normalized()
        u = v.cross(normal)
        for index in face.loop_indices:
            point = mesh.vertices[mesh.loops[index].vertex_index].co
            uv.data[index].uv = (point.dot(u) / repeat, point.dot(v) / repeat)


def bind_maps(mesh, proto, archive):
    maps = proto["textures"]
    tree = mesh.materials[0].node_tree
    bsdf = tree.nodes["Principled BSDF"]
    for i, (key, socket) in enumerate(
        (("base_color", "Base Color"), ("roughness", "Roughness"), ("normal_gl", "Normal"))
    ):
        asset = maps[key]
        path = archive / Path(asset["file"])
        if not path.resolve().is_relative_to(archive.resolve()) or digest(path) != asset["sha256"]:
            raise ValueError(f"changed architectural texture: {path}")
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.location = (-930, 530 - i * 380)
        tex.label = key
        tex.image = bpy.data.images.load(str(path), check_existing=False)
        tex.image.colorspace_settings.name = "sRGB" if i == 0 else "Non-Color"
        tex.image.pack()
        output = tex.outputs["Color"]
        if key == "normal_gl":
            normal = tree.nodes.new("ShaderNodeNormalMap")
            normal.location = (-525, -230)
            tree.links.new(output, normal.inputs["Color"])
            output = normal.outputs["Normal"]
        tree.links.new(output, bsdf.inputs[socket])


def weather(mesh, proto):
    """Layer deposits onto the existing inputs without replacing relief or UVs."""
    tree = mesh.materials[0].node_tree
    link = tree.links.new
    bsdf = tree.nodes["Principled BSDF"]
    age, wet = proto["weather"]["age"], proto["weather"]["moisture"]

    def node(kind, x, y, label=""):
        n = tree.nodes.new("ShaderNode" + kind)
        n.location = (x, y)
        n.label = label
        return n

    def feed(value, socket):
        if isinstance(value, bpy.types.NodeSocket):
            link(value, socket)
        else:
            socket.default_value = value

    def math_node(op, a, b, x, y, label=""):
        n = node("Math", x, y, label)
        n.operation = op
        n.use_clamp = True
        feed(a, n.inputs[0])
        feed(b, n.inputs[1])
        return n.outputs[0]

    def occlusion(inside, radius, y):
        ao = node("AmbientOcclusion", -1500, y, "Exposed edges" if inside else "Joints")
        ao.inside = inside
        ao.only_local = inside
        ao.samples = 4
        ao.inputs["Distance"].default_value = radius
        return ao.outputs["AO"]

    coords = node("TexCoord", -2360, -1300).outputs["Object"]
    stretch = node("VectorMath", -2110, -1640, "Vertical runoff")
    stretch.operation = "MULTIPLY"
    stretch.inputs[1].default_value = (12, 12, 0.65)
    link(coords, stretch.inputs[0])

    def noise(vector, scale, y):
        n = node("TexNoise", -1860, y)
        link(vector, n.inputs["Vector"])
        n.inputs["Scale"].default_value = scale
        n.inputs["Detail"].default_value = 4
        remap = node("MapRange", -1240, y)
        remap.inputs["From Min"].default_value = 0.44
        remap.inputs["From Max"].default_value = 0.64
        link(n.outputs["Fac"], remap.inputs[0])
        return remap.outputs[0]

    patch = noise(coords, 8, -970)
    streak = noise(stretch.outputs[0], 1, -1690)
    geometry = node("NewGeometry", -1850, -2220)
    normal = node("SeparateXYZ", -1480, -2210)
    link(geometry.outputs["True Normal"], normal.inputs[0])
    z = normal.outputs["Z"]
    open_air = occlusion(False, 0.16, -610)
    cavity = math_node("SUBTRACT", 1, open_air, -990, -610)
    edge = math_node("SUBTRACT", 1, occlusion(True, 0.012, -1350), -990, -1350)
    vertical = math_node("ABSOLUTE", z, 0, -990, -2150)
    wall = math_node("SUBTRACT", 1, vertical, -770, -2150)
    drips = math_node("MULTIPLY", wall, streak, -540, -1760)
    exposed = math_node("MULTIPLY", patch, open_air, -770, -1060)
    worn = math_node("MULTIPLY", edge, exposed, -540, -1330)
    dust = math_node("MULTIPLY", z, patch, -540, -2110)
    dirt = math_node("MULTIPLY", cavity, patch, -540, -610)
    rain = math_node("MULTIPLY", drips, open_air, -320, -1760)

    color = bsdf.inputs["Base Color"]
    rough = bsdf.inputs["Roughness"]
    pigment = color.links[0].from_socket if color.is_linked else tuple(color.default_value)
    finish = rough.links[0].from_socket if rough.is_linked else (rough.default_value,) * 3 + (1,)
    substrate = {
        "timber": (0.55, 0.29, 0.12, 1),
        "tile": (0.24, 0.24, 0.23, 1),
    }.get(proto.get("surface"), (0.48, 0.45, 0.38, 1))
    layers = [
        ("Edge wear", worn, 2.1, substrate, 0.35),
        ("Settled dust", dust, 0.48 * (1 - wet), (0.47, 0.37, 0.25, 1), 0.94),
        ("Joint dirt", dirt, 1.65, (0.047, 0.031, 0.018, 1), 0.91),
        ("Rain tracks", rain, 0.78 * wet, (0.038, 0.045, 0.032, 1), 0.18),
    ]
    for i, (name, mask, weight, tint, roughness) in enumerate(layers):
        x = 100 + 280 * i
        factor = math_node("MULTIPLY", mask, age * weight, x, -820, name)
        paint = node("MixRGB", x, 300, name)
        sheen = node("MixRGB", x, -100, name + " roughness")
        for mix in (paint, sheen):
            link(factor, mix.inputs[0])
        feed(pigment, paint.inputs[1])
        paint.inputs[2].default_value = tint
        feed(finish, sheen.inputs[1])
        sheen.inputs[2].default_value = (roughness,) * 3 + (1,)
        pigment, finish = paint.outputs[0], sheen.outputs[0]
    bsdf.location = (1320, 300)
    tree.nodes["Material Output"].location = (1680, 300)
    link(pigment, color)
    link(finish, rough)
