"""In Blender, import a measured hair OBJ with colour attributes and harmonic wind."""

import hashlib
import json
import math
import sys
from pathlib import Path

import bpy


def studio_palette(mesh, attr):
    """Recolour StudioHead hair while retaining its five distinct ramp palettes."""
    base = mesh.materials[0].diffuse_color[:3]
    for i, source in enumerate(mesh.materials):
        material = source.copy()
        mesh.materials[i] = material
        tree = material.node_tree
        ramp = next(n for n in tree.nodes if n.type == "VALTORGB")
        emission = next(n for n in tree.nodes if n.type == "EMISSION")
        node = tree.nodes.new("ShaderNodeVertexColor")
        node.layer_name = attr.name
        gain = tree.nodes.new("ShaderNodeVectorMath")
        gain.operation = "DIVIDE"
        gain.inputs[1].default_value = base
        mix = tree.nodes.new("ShaderNodeVectorMath")
        mix.operation = "MULTIPLY"
        tree.links.new(ramp.outputs[0], gain.inputs[0])
        tree.links.new(gain.outputs[0], mix.inputs[0])
        tree.links.new(node.outputs[0], mix.inputs[1])
        tree.links.new(mix.outputs[0], emission.inputs[0])


def bind(obj, layer, wind, units_per_m=1.0):
    mesh = obj.data
    if "linear_rgb" in layer:
        attr = mesh.color_attributes.new(name="HairPigment", type="FLOAT_COLOR", domain="POINT")
        for dst, rgb in zip(attr.data, layer["linear_rgb"], strict=True):
            dst.color = (*rgb, 1)
        if len(mesh.materials) == 5 and mesh.materials[0].name.startswith("Hair • Silk"):
            studio_palette(mesh, attr)
        else:
            material = bpy.data.materials.new(obj.name + " pigment")
            material.use_nodes = True
            tree = material.node_tree
            node = tree.nodes.new("ShaderNodeVertexColor")
            node.layer_name = attr.name
            tree.links.new(
                node.outputs["Color"], tree.nodes.get("Principled BSDF").inputs["Base Color"]
            )
            mesh.materials.clear()
            mesh.materials.append(material)
            for poly in mesh.polygons:
                poly.material_index = 0
        seen = mesh.attributes.new("Observed", "BOOLEAN", "POINT")
        seen.data.foreach_set("value", layer["observed"])
    if "groove_m" in layer:
        if not mesh.shape_keys:
            obj.shape_key_add(name="Basis", from_mix=False)
        groove = obj.shape_key_add(name="InkGroove", from_mix=False)
        for point, (x, y, z) in zip(groove.data, layer["groove_m"], strict=True):
            point.co.x += x * units_per_m
            point.co.y -= z * units_per_m
            point.co.z += y * units_per_m
        groove.value = 1
    if not wind:
        return
    scene = bpy.context.scene
    if not mesh.shape_keys:
        obj.shape_key_add(name="Basis", from_mix=False)
    # StudioHead already animates these two secondary channels. Preserve
    # their keyframes for comparison but give the spatial field sole control.
    for key in mesh.shape_keys.key_blocks:
        if key.name in {"Lag.Yaw", "Lag.Pitch"}:
            key.mute = True
    for index, name in enumerate(("WindSin", "WindCos")):
        key = obj.shape_key_add(name=name, from_mix=False)
        key.slider_min = -1
        for point, coef in zip(key.data, layer["wind_x_m"], strict=True):
            point.co.x += coef[index] * units_per_m
        for f in range(scene.frame_start, scene.frame_end + 1):
            seconds = (f - scene.frame_start) * scene.render.fps_base / scene.render.fps
            key.value = math.sin(2 * math.pi * wind["hz"] * seconds + index * math.pi / 2)
            key.keyframe_insert(data_path="value", frame=f)


def import_hair(folder):
    data = (folder / "hair.obj").read_bytes()
    fields = (
        json.loads((folder / "fields.json").read_text())
        if (folder / "fields.json").exists()
        else None
    )
    if fields and (
        fields["version"] != "astrally.hair-fields/1"
        or hashlib.sha256(data).hexdigest() != fields["mesh_sha256"]
    ):
        raise ValueError("fields do not match OBJ")
    blocks = {}
    offset = 0
    for line in data.decode().splitlines():
        op, *values = line.split()
        if op == "o":
            vertices, faces = [], []
            base = offset
            blocks[values[0]] = vertices, faces
        elif op == "v":
            x, y, z = map(float, values)
            vertices.append((x, -z, y))
            offset += 1
        elif op == "f":
            faces.append([int(i) - 1 - base for i in values])
        else:
            raise ValueError("expected reconstructed hair OBJ")
    for name, (vertices, faces) in blocks.items():
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces)
        if mesh.validate():
            raise ValueError("invalid mesh")
        mesh.polygons.foreach_set("use_smooth", [True] * len(faces))
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        if fields:
            bind(obj, fields["locks"][name], fields["wind"])
    bpy.context.scene.frame_set(bpy.context.scene.frame_start)


if __name__ == "__main__":
    source, out = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    if out.exists() or out.suffix != ".blend" or bpy.data.filepath:
        raise ValueError("start with factory defaults and a fresh .blend output")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_end = 48
    import_hair(source)
    bpy.ops.wm.save_as_mainfile(filepath=str(out.resolve()))
