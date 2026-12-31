"""Fixed Blender worker. The only model-controlled input is validated scene data."""

import json
import math
import sys
from pathlib import Path


def point(obj, target):
    direction = Vector(target) - obj.location
    if direction.length < 1e-5:
        raise ValueError("Camera and target coincide")
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def build(scene, recipe):
    for part in recipe["parts"]:
        name = part["name"]
        if name in bpy.data.objects:
            raise ValueError(f"Duplicate object {name}")
        shape = part["shape"]
        if shape == "cube":
            bpy.ops.mesh.primitive_cube_add()
        elif shape == "sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32)
        elif shape == "cylinder":
            bpy.ops.mesh.primitive_cylinder_add(vertices=64)
        elif shape == "cone":
            bpy.ops.mesh.primitive_cone_add(vertices=64)
        elif shape == "torus":
            bpy.ops.mesh.primitive_torus_add(major_segments=64, minor_segments=24)
        else:
            raise ValueError("Unknown geometry")
        obj = bpy.context.object
        obj.name = name
        obj.dimensions = part["size"]
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        obj.location = part["position"]
        obj.rotation_euler = [math.radians(x) for x in part["rotation"]]
        if part["bevel"]:
            bevel = obj.modifiers.new("Edge radius", "BEVEL")
            bevel.width = part["bevel"]
            bevel.segments = 4
        mat = bpy.data.materials.new(name + " surface")
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        color = [*part["color"], 1]
        mat.diffuse_color = color
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = part["roughness"]
        shader.inputs["Metallic"].default_value = part["metallic"]
        if part.get("emission"):
            shader.inputs["Emission Color"].default_value = color
            shader.inputs["Emission Strength"].default_value = part["emission"]
        obj.data.materials.append(mat)

    for view in recipe["cameras"]:
        if view["name"] in bpy.data.objects:
            raise ValueError("Cannot replace a pinned camera")
        bpy.ops.object.camera_add(location=view["position"])
        cam = bpy.context.object
        cam.name = view["name"]
        point(cam, view["target"])
        if view["ortho"]:
            cam.data.type = "ORTHO"
            cam.data.ortho_scale = view["ortho"]
        cam.data.lens = view["lens"]
        scene.camera = cam
    for light in recipe["lights"]:
        bpy.ops.object.light_add(type="AREA", location=light["position"])
        lamp = bpy.context.object
        lamp.data.energy = light["power"]
        lamp.data.size = light["size"]
        lamp.data.color = light["color"]
        point(lamp, light["target"])
    for key in recipe["keys"]:
        obj = scene.objects[key["name"]]
        if key["bone"]:
            obj = obj.pose.bones[key["bone"]]
        obj.rotation_mode = "XYZ"
        obj.location = key["position"]
        obj.rotation_euler = [math.radians(x) for x in key["rotation"]]
        for channel in ("location", "rotation_euler"):
            obj.keyframe_insert(data_path=channel, frame=key["frame"])


def audit(scene, job):
    from importlib.util import module_from_spec, spec_from_file_location

    def tool(skill, name, **kwargs):
        path = Path(job["tools"]) / skill / "scripts" / (name + ".py")
        spec = spec_from_file_location(name, path)
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.run(**kwargs)

    meshes = [o for o in scene.objects if o.type == "MESH"]
    if not meshes or not any(not o.hide_render and o.data.polygons for o in meshes):
        raise ValueError("No visible editable geometry")
    if not any(min(o.dimensions) > 1e-6 for o in meshes if not o.hide_render):
        raise ValueError("Missing three-dimensional volume")
    report = tool(
        "blender-asset-qa", "qa_check", objects=[o.name for o in meshes], profile="render"
    )
    rigs = {}
    for rig in (o for o in scene.objects if o.type == "ARMATURE"):
        bound = [
            o.name
            for o in meshes
            if any(
                m.type == "ARMATURE" and m.object == rig and m.show_render and m.show_viewport
                for m in o.modifiers
            )
        ]
        if not bound or len([b for b in rig.data.bones if b.use_deform]) < 2:
            raise ValueError(f"Unbound or incomplete armature: {rig.name}")
        rigs[rig.name] = tool(
            "blender-character-rigging",
            "rig_check",
            armature=rig.name,
            meshes=bound,
            profile="game",
        )
    if job["kind"] == "character" and job.get("stage") != "sculpt" and not rigs:
        raise ValueError("Character adapter requires a skinned armature")
    return dict(
        version=bpy.app.version_string,
        geometry=report,
        rigs=rigs,
        cameras=[o.name for o in scene.objects if o.type == "CAMERA"],
    )


def main(job):
    if job["source"]:
        bpy.ops.wm.open_mainfile(filepath=job["source"], load_ui=False, use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    if bpy.data.libraries or any(
        i.source in {"FILE", "SEQUENCE", "MOVIE", "TILED"} and not i.packed_file
        for i in bpy.data.images
    ):
        raise ValueError("Pack all scene data and remove linked libraries before staging")
    if (
        scene.sequence_editor and len(scene.sequence_editor.strips)
    ) or scene.compositing_node_group:
        raise ValueError("The 3D adapter requires raw camera output without compositor or VSE")
    out = Path(job["out"])
    if job["action"] == "inventory":
        return dict(
            objects={o.name: o.type for o in scene.objects},
            bones={o.name: list(o.pose.bones.keys()) for o in scene.objects if o.pose},
            camera=scene.camera.name if scene.camera else None,
        )
    if job.get("scratch"):
        sys.path.insert(0, str(Path(__file__).parent))
        import _studio_skin as skin

        if job["action"] == "bind":
            skin.bind(scene, job["recipe"])
            bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"), check_existing=False)
            return dict(saved=True)
    if job["action"] in ("build", "sculpt"):
        if job["action"] == "sculpt":
            skin.sculpt(scene, job["recipe"])
        else:
            build(scene, job["recipe"])
        if not job["source"]:
            world = bpy.data.worlds.new("Studio")
            world.color = tuple(job["recipe"].get("background", [0.13, 0.13, 0.13]))
            scene.world = world
            scene.view_settings.view_transform = "Standard"
        scene.frame_start, scene.frame_end = 1, job["frames"]
        scene.render.fps, scene.render.fps_base = job["fps"], 1.0
        scene.render.resolution_x, scene.render.resolution_y = job["size"]
        scene.render.resolution_percentage = 100
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = job["samples"]
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.seed = 0
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"), check_existing=False)
        return dict(saved=True)
    scene.frame_set(1)
    bpy.context.view_layer.update()
    report = audit(scene, job)
    if job["kind"] == "character":
        sys.path.insert(0, str(Path(__file__).parent))
        import _studio_performance as performance

        report["topology"] = performance.topology(scene)
    if job.get("scratch"):
        report["fabric"] = {
            name: skin.fabric(scene, name, design)
            for name, design in job["recipe"]["design"].items()
        }
        if job.get("stage") == "rig":
            report["stress"] = skin.stress(scene, job["recipe"])
    if job["action"] == "audit":
        return report
    if job["kind"] == "film" and (
        scene.frame_start != 1
        or scene.frame_end != job["frames"]
        or scene.render.fps / scene.render.fps_base != job["fps"]
    ):
        raise ValueError("Saved scene timing changed")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = job["samples"]
    scene.render.resolution_percentage = 100
    scene.render.use_border = False
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 30
    scene.render.use_file_extension = True
    if job.get("registered_face"):
        scene.render.film_transparent = True
        scene.render.dither_intensity = 0
        scene.render.use_motion_blur = scene.render.use_freestyle = scene.render.use_stamp = False
        scene.cycles.seed = 0
        scene.cycles.use_animated_seed = scene.cycles.use_adaptive_sampling = False
        scene.cycles.use_denoising = False
        if scene.cycles.samples != 8:
            raise ValueError("Face replay sample count mismatch")
        layer = scene.view_layers[0]
        layer.use_pass_cryptomatte_object = True
        layer.pass_cryptomatte_depth = 8
        layer.use_pass_cryptomatte_accurate = True
    default = scene.camera
    for target in job["targets"]:
        scene.frame_set(target["frame"])
        if job["kind"] != "film":
            cam = scene.objects.get(target["id"])
            if cam is None and len(job["targets"]) == 1:
                cam = default
            if not cam or cam.type != "CAMERA":
                raise ValueError("Missing target camera " + target["id"])
            if target["id"] in job["projections"]:
                expected = job["projections"][target["id"]]
                angle = math.radians(expected["azimuth"])
                axis = Vector((-math.sin(angle), math.cos(angle), 0))
                rot = cam.matrix_world.to_quaternion()
                direction = rot @ Vector((0, 0, -1))
                offset = Vector(expected["target"]) - cam.matrix_world.translation
                if (
                    cam.data.type != "ORTHO"
                    or (direction - axis).length > 1e-4
                    or abs(cam.data.ortho_scale - expected["scale"]) > 1e-4
                    or offset.cross(axis).length > 1e-4
                    or offset.dot(axis) <= 0
                    or (rot @ Vector((0, 1, 0))).z < 0.99999
                    or abs(cam.data.shift_x) + abs(cam.data.shift_y) > 1e-6
                ):
                    raise ValueError("Changed character projection " + target["id"])
            scene.camera = cam
            if job.get("scratch"):
                for obj in scene.objects:
                    if obj.type == "MESH":
                        obj.hide_render = obj.get("character_id") != cam.get("character_id")
        if not scene.camera:
            raise ValueError("No active camera")
        scene.render.resolution_x, scene.render.resolution_y = target["size"]
        scene.render.filepath = str(out / (target["id"] + ".png"))
        bpy.ops.render.render(write_still=True)
        if target["id"] in job.get("wire", []):
            performance.wireframe(scene, out, target["id"])
        if job.get("scratch") and target == job["targets"][0]:
            sun = scene.objects["Studio key"]
            old = sun.rotation_euler.copy()
            for label, az in (("left", -1.0), ("right", 1.0), ("rear", math.pi)):
                sun.rotation_euler = (1.05, 0, az)
                scene.render.filepath = str(out / ("light-" + label + ".png"))
                bpy.ops.render.render(write_still=True)
            sun.rotation_euler = old
    if job.get("probes"):
        report["performance"] = performance.exercise(scene, job, out)
    return report


if __name__ == "__main__":
    import bpy
    from mathutils import Vector

    config = Path(sys.argv[sys.argv.index("--") + 1])
    result = main(json.loads(config.read_text()))
    (config.parent / "report.json").write_text(json.dumps(result, allow_nan=False))
