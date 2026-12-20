"""Build opaque/static-textured cel planes and a stepped exposure sheet in Blender."""

import json
import sys
from math import radians
from pathlib import Path


def material_for(bpy, image):
    material = bpy.data.materials.new(image.name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    links = material.node_tree.links
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Closest"
    ink = nodes.new("ShaderNodeEmission")
    links.new(texture.outputs["Color"], ink.inputs[0])
    mix = nodes.new("ShaderNodeMixShader")
    links.new(texture.outputs["Alpha"], mix.inputs[0])
    links.new(nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    links.new(ink.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    return material


def step_exposures(curves):
    if not curves:
        raise ValueError("No editable exposure curves on imported StandRig cel")
    for curve in curves:
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT"


def _step_object(obj):
    action = obj.animation_data.action
    if getattr(action, "is_action_layered", False):
        from bpy_extras.anim_utils import action_get_channelbag_for_slot

        channel = action_get_channelbag_for_slot(action, obj.animation_data.action_slot)
        curves = channel.fcurves if channel else ()
    else:
        curves = action.fcurves
    step_exposures(curves)


def make_layer(bpy, scene, part, material, z, stage_size):
    x, y, w, h = part["bounds"]
    width, height = stage_size
    unit = 1 / max(width, height)
    px, py = part.get("pivot", (0, h))
    vertices = [
        ((vx - px) * unit, (vy - h + py) * unit, 0) for vx, vy in ((0, 0), (w, 0), (w, h), (0, h))
    ]
    mesh = bpy.data.meshes.new(part["id"])
    mesh.from_pydata(vertices, [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new()
    for item, coord in zip(uv.uv, [(0, 0), (1, 0), (1, 1), (0, 1)], strict=True):
        item.vector = coord
    obj = bpy.data.objects.new(part["id"], mesh)
    scene.collection.objects.link(obj)
    obj["standrig_part_id"] = part["id"]
    obj["standrig_original_name"] = part["name"]
    obj["standrig_parent_id"] = part["parent"] or ""
    obj.data.materials.append(material)
    if "pivot" in part:
        obj["standrig_pivot_px"] = (px, py)
        for frame, degrees in part["angles"]:
            obj.rotation_euler.z = -radians(degrees)
            obj.keyframe_insert(data_path="rotation_euler", index=2, frame=frame)
    for frame, dx, dy, visible in part["keys"]:
        obj.location = ((x + dx + px - width / 2) * unit, (height / 2 - y - dy - py) * unit, z)
        obj.hide_render = obj.hide_viewport = not visible
        for channel in ("location", "hide_render", "hide_viewport"):
            obj.keyframe_insert(data_path=channel, frame=frame)
    _step_object(obj)


def main():
    import bpy

    root = Path(sys.argv[sys.argv.index("--") + 1])
    plan = json.loads((root / "plan.json").read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    r = scene.render
    n, d = plan["fps"]
    if n <= 32767:
        r.fps, r.fps_base = n, d
    else:
        r.fps, r.fps_base = 120, 120 * d / n
    r.resolution_x, r.resolution_y = plan["size"]
    r.resolution_percentage = 100
    r.film_transparent = True
    r.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "Standard"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.frame_start, scene.frame_end = 1, plan["frames"]
    scene["standrig_bundle_sha256"] = plan["bundle_sha256"]
    scene["standrig_exposure_sha256"] = plan["exposure_sha256"]
    stage = bpy.data.cameras.new("Cel camera")
    stage.type, stage.ortho_scale = "ORTHO", 1
    camera = bpy.data.objects.new("Cel camera", stage)
    scene.collection.objects.link(camera)
    camera.location.z = 4
    scene.camera = camera
    materials = {}
    for depth, part in enumerate(plan["parts"]):
        file = part["image"]
        if file not in materials:
            image = bpy.data.images.load(str(root / file))
            image.pack()
            materials[file] = material_for(bpy, image)
        make_layer(bpy, scene, part, materials[file], depth * 0.01, plan["size"])
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(root / "scene.blend"))


if __name__ == "__main__":
    main()
