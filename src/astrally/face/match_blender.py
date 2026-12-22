"""Static model only. No camera-dependent materials, plates or scene switches."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

from astrally.face.region_views import LABELS, ORBIT
from astrally.production import model_guard
from astrally.scripts.cycles_device import require_metal


def inspect(scene, name):
    if scene.sequence_editor and scene.sequence_editor.strips or scene.timeline_markers:
        raise ValueError("Remove sequencer inputs and camera markers")
    if scene.unit_settings.scale_length != 1 or len(scene.view_layers) != 1:
        raise ValueError("Use one metre-scale view layer")
    if any(
        block.animation_data
        for blocks in (bpy.data.objects, bpy.data.shape_keys, bpy.data.materials, bpy.data.scenes)
        for block in blocks
    ):
        raise ValueError("Use a static, unanimated portrait copy")
    for obj in scene.objects:
        if (
            obj.constraints
            or obj.instance_type != "NONE"
            or obj.type not in {"MESH", "CAMERA", "LIGHT", "CURVE", "CURVES", "EMPTY"}
        ):
            raise ValueError(f"Unsupported portrait object: {obj.name}")
        if any(
            m.type not in {"SUBSURF", "SOLIDIFY", "BEVEL", "MIRROR", "SMOOTH"}
            or m.show_render != m.show_viewport
            for m in obj.modifiers
        ):
            raise ValueError(f"Unsupported portrait modifier on {obj.name}")
    for tree in [
        x.node_tree
        for x in [*bpy.data.materials, *bpy.data.worlds, *bpy.data.lights]
        if x.node_tree
    ]:
        if tree.animation_data or any(
            n.type
            not in {
                "OUTPUT_MATERIAL",
                "UVMAP",
                "TEX_IMAGE",
                "OUTPUT_WORLD",
                "OUTPUT_LIGHT",
                "BACKGROUND",
                "ATTRIBUTE",
                "VERTEX_COLOR",
                "BSDF_PRINCIPLED",
                "BSDF_DIFFUSE",
                "BSDF_HAIR_PRINCIPLED",
                "BSDF_HAIR",
                "TEX_NOISE",
                "BUMP",
                "MATH",
                "RGB",
                "MIX_RGB",
                "MIX",
                "VALUE",
                "VALTORGB",
                "HAIR_INFO",
                "MIX_SHADER",
                "NORMAL_MAP",
            }
            for n in tree.nodes
        ):
            raise ValueError(f"Use view-independent surface materials: {tree.name}")
        for node in tree.nodes:
            if node.type == "TEX_IMAGE":
                vector = node.inputs["Vector"]
                if (
                    not node.image
                    or node.image.source != "FILE"
                    or not node.image.packed_file
                    or not vector.is_linked
                    or vector.links[0].from_node.type != "UVMAP"
                    or not vector.links[0].from_node.uv_map
                    or node.projection != "FLAT"
                    or node.outputs["Alpha"].is_linked
                    or any(
                        link.to_node.type != "BSDF_PRINCIPLED"
                        or link.to_socket.name != "Base Color"
                        for link in node.outputs["Color"].links
                    )
                ):
                    raise ValueError("Only a packed static UV base-color map is supported")
            if node.type == "BSDF_PRINCIPLED":
                for key, expected in (
                    ("Alpha", 1),
                    ("Emission Strength", 0),
                    ("Transmission Weight", 0),
                ):
                    if node.inputs[key].is_linked or node.inputs[key].default_value != expected:
                        raise ValueError("Use an opaque non-emissive portrait")
    obj = scene.objects[name]
    if obj.type != "MESH" or obj.hide_render or not obj.visible_get() or not obj.visible_camera:
        raise ValueError("Missing visible head")
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return model_guard.measure(model_guard.triangles(evaluated))


def main():
    out = Path(sys.argv[sys.argv.index("--") + 1])
    job = json.loads((out / "job.json").read_text())
    scene = bpy.context.scene
    geometry = inspect(scene, job["head"])
    if job.get("geometry_only"):
        import numpy as np

        from astrally.face.head_blender import evaluated_points

        if scene.get("head_template", "custom") != job.get("template", "custom"):
            raise ValueError("Changed head template")
        np.save(out / "reopened.npy", evaluated_points(scene, clay=True))
        lamp = bpy.data.lights.new("Key", "AREA")
        lamp.energy = 1.05
        lamp.shape = "DISK"
        lamp.size = 0.42
        light = bpy.data.objects.new("Key", lamp)
        scene.collection.objects.link(light)
        light.location = (-0.22, -0.27, 0.25)
        light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
        scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (1, 1, 1, 1)
        scene.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.48
    devices = require_metal(scene)
    scene.cycles.samples = 8
    scene.cycles.seed = 0
    scene.cycles.use_denoising = True
    scene.render.use_persistent_data = True
    scene.render.use_sequencer = scene.render.use_compositing = scene.render.use_border = False
    scene.render.film_transparent = True
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    data = bpy.data.cameras.new("Verification")
    data.type = "ORTHO"
    data.sensor_fit = "HORIZONTAL"
    camera = bpy.data.objects.new("Verification", data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    groups = job["objects"]
    visible = {
        o.name for o in scene.objects if o.type in {"CURVES", "CURVE", "MESH"} and not o.hide_render
    }
    if visible != {o for group in groups.values() for o in group}:
        raise ValueError("Bind every renderable portrait object once")

    def fixed(v):
        w, h = v["width"], v["height"]
        scene.render.resolution_x, scene.render.resolution_y = w, h
        data.ortho_scale = w / v["px_m"]
        if job.get("geometry_only"):
            from mathutils import Matrix

            from astrally.face.head_template import frame

            axes = frame(v["yaw"], v["pitch"], v["roll"]) * [1, -1, -1]
            right, down, axis = map(Vector, axes)
            camera.location = (
                axis * 2 + (right * (w / 2 - v["cx"]) + down * (h / 2 - v["cy"])) / v["px_m"]
            )
            camera.rotation_euler = Matrix((right, -down, axis)).transposed().to_euler()
            return
        angle = math.radians(v["yaw"])
        axis = Vector((-math.sin(angle), -math.cos(angle), 0))
        right = Vector((math.cos(angle), -math.sin(angle), 0))
        camera.location = (
            axis * 2 + (right * (w / 2 - v["cx"]) + Vector((0, 0, v["cy"] - h / 2))) / v["px_m"]
        )
        camera.rotation_euler = (-axis).to_track_quat("-Z", "Y").to_euler()

    def render(name):
        scene.render.filepath = str(out / f"{name}.png")
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise ValueError(f"Missing view {name}")

    for name, v in job["cameras"].items():
        fixed(v)
        render(name)
    # Inspect the entire circumference including the unobserved side, above and below.
    scene.cycles.samples = 3
    front = job["cameras"]["front"]
    data.sensor_fit = "AUTO"
    data.ortho_scale = front["height"] / front["px_m"] * 1.06

    def turn(yaw, pitch):
        scene.render.resolution_x, scene.render.resolution_y = 320, 360
        a, e = math.radians(yaw), math.radians(pitch)
        axis = Vector((-math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
        camera.location = axis * 2 + Vector(
            (0, 0, (front["cy"] - front["height"] / 2) / front["px_m"])
        )
        camera.rotation_euler = (-axis).to_track_quat("-Z", "Y").to_euler()

    for i, angles in enumerate(ORBIT):
        turn(*angles)
        render(f"orbit-{i:02}")
    # Capture component ownership from the actual visible geometry. No author ID images.
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.render.dither_intensity = 0
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.cycles.filter_width = 0.01
    data.sensor_fit = "HORIZONTAL"
    for code, label in enumerate(LABELS, 1):
        material = bpy.data.materials.new(label)
        material.use_nodes = True
        tree = material.node_tree
        tree.nodes.clear()
        light = tree.nodes.new("ShaderNodeEmission")
        light.inputs["Color"].default_value = (*(int(bool(code & bit)) for bit in [1, 2, 4]), 1)
        tree.links.new(light.outputs[0], tree.nodes.new("ShaderNodeOutputMaterial").inputs[0])
        if job.get("template") == "studio":
            slot = scene.objects["Head"].material_slots[code - 1]
            slot.link = "OBJECT"
            slot.material = material
        for object_name in groups[label]:
            if job.get("template") == "studio" and object_name == "Head":
                continue
            body = scene.objects[object_name]
            if not body.material_slots:
                raise ValueError(f"Unassigned material on {object_name}")
            for slot in body.material_slots:
                slot.link = "OBJECT"
                slot.material = material
    for name, v in job["cameras"].items():
        fixed(v)
        render(name + "-ids")
    (out / "audit.json").write_text(
        json.dumps(
            dict(
                objects=groups,
                geometry=geometry,
                devices=devices,
                version=bpy.app.version_string,
                frame=scene.frame_current,
                cameras=job["cameras"],
            )
        )
    )


if __name__ == "__main__":
    main()
