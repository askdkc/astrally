"""Blender-only authoring and separate-process inspection of original design models."""

import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def point(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def lights(scene):
    world = bpy.data.worlds.new("Pearl studio")
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.78, 0.73, 0.72, 1)
    bg.inputs[1].default_value = 0.43
    scene.world = world
    for label, loc, power, size, tint in [
        ("Key", (-1.6, -2.45, 2.82), 105, 1.5, (1, 0.89, 0.81)),
        ("Fill", (1.45, -1.65, 1.79), 52, 1.6, (0.78, 0.86, 1)),
        ("Crown", (1.1, 0.92, 2.78), 138, 1.2, (1, 0.81, 0.63)),
        ("Reflection", (-0.2, -1.21, 1.77), 6, 0.24, (1, 0.94, 0.91)),
    ]:
        light = bpy.data.lights.new(label, "AREA")
        light.energy = power
        light.color = tint
        light.shape = "DISK"
        light.size = size
        obj = bpy.data.objects.new(label, light)
        scene.collection.objects.link(obj)
        obj.location = loc
        point(obj, (0, 0, 1.39))


def camera(scene, name, azimuth, span, center):
    cam = bpy.data.cameras.new(name)
    cam.type = "ORTHO"
    cam.ortho_scale = span
    obj = bpy.data.objects.new(name, cam)
    scene.collection.objects.link(obj)
    a = math.radians(azimuth)
    obj.location = Vector(center) + Vector((math.sin(a), -math.cos(a), 0)) * 3
    point(obj, center)
    return obj


def settings(scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.max_bounces = 5
    scene.cycles.samples = 32
    scene.cycles.use_denoising = True
    scene.cycles.seed = 43
    scene.render.use_persistent_data = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.use_border = False
    scene.render.filepath = "//portrait.png"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.1


def build(job, out):
    import _design_costume
    import _design_face
    import _design_hair

    src = HERE.parent / "master/data/gym-fitness-ladies/master.blend"
    bpy.ops.wm.open_mainfile(filepath=str(src), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    scene.frame_set(1)
    body = scene.objects["Anatomy"]
    style = job["style"]
    _design_face.prepare_body(body, style)
    for o in list(bpy.data.objects):
        if not o.name.startswith("Anatomy"):
            bpy.data.objects.remove(o, do_unlink=True)
    _design_face.face_detail(body, style)
    _design_hair.hairstyle(body, style)
    _design_costume.dress(body, style)
    lights(scene)
    for name, az in job["angles"].items():
        camera(scene, "Body · " + name, az, 1.82, (0, 0, 0.85))
        camera(scene, "Head · " + name, az, 0.389, (0, -0.054, 1.496))
    for i, view in enumerate(job["views"].values()):
        camera(scene, "Registration " + str(i), view["yaw"], view["span"], view["center"])
    scene.camera = scene.objects["Head · front"]
    settings(scene)
    scene["artwork_sha256"] = job["artwork"]
    scene["design_recipe"] = json.dumps(style, ensure_ascii=False)
    scene["source"] = "Blender Studio Human Base Meshes 1.4.1 • Dan Ulrich • CC0"
    scene["scope"] = "Editable neutral design. No rig approval or production certification."
    scene.frame_start = scene.frame_end = 1
    for obj in scene.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = body
    bpy.context.view_layer.update()
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
                area.spaces.active.overlay.show_overlays = False
                area.spaces.active.shading.color_type = "MATERIAL"
    bpy.data.orphans_purge(do_recursive=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "character.blend"), check_existing=False)
    return dict(saved=True)


def inspect(job, out):
    sys.path.insert(0, str(Path(job["tools"]) / "blender-asset-qa/scripts"))
    import qa_check

    bpy.ops.wm.open_mainfile(
        filepath=str(out / "character.blend"), load_ui=False, use_scripts=False
    )
    scene = bpy.context.scene
    if (
        scene.get("artwork_sha256") != job["artwork"]
        or json.loads(scene["design_recipe"]) != job["style"]
    ):
        raise ValueError("Reopened a different design")
    if bpy.data.libraries or any(
        o.hide_render for o in scene.objects if o.type in ("MESH", "CURVES")
    ):
        raise ValueError("Linked or hidden character geometry")
    meshes = [o.name for o in scene.objects if o.type == "MESH"]
    report = dict(
        version=bpy.app.version_string,
        geometry=qa_check.run(objects=meshes, profile="render", max_tris=1_500_000),
    )
    report["objects"] = {}
    report["fibers"] = {}
    for obj in scene.objects:
        if obj.type == "MESH":
            report["objects"][obj.name] = dict(
                vertices=len(obj.data.vertices), faces=len(obj.data.polygons)
            )
        if obj.type == "CURVES":
            data = obj.data
            n = len(data.curves)
            r = np.empty(len(data.points), "f")
            data.attributes["radius"].data.foreach_get("value", r)
            r = r.reshape(n, -1)
            report["fibers"][obj.name] = dict(
                sample=obj["sample"],
                guides=obj["guide_sha256"],
                generator=obj["generator"],
                strands=n,
                tapered=bool(np.all(r[:, 0] > r[:, -1])),
            )
    captures = {}
    for group in ("Head", "Body"):
        for name, az in job["angles"].items():
            obj = scene.objects[group + " · " + name]
            scene.camera = obj
            scene.render.resolution_x, scene.render.resolution_y = (
                (384, 384) if group == "Head" else (288, 512)
            )
            scene.cycles.samples = 5
            key = group.lower() + "-" + name
            scene.render.filepath = str(out / (key + ".png"))
            bpy.ops.render.render(write_still=True)
            direction = obj.matrix_world.to_quaternion() @ Vector((0, 0, -1))
            angle = math.degrees(math.atan2(-direction.x, direction.y))
            if abs((angle - az + 180) % 360 - 180) > 0.001 or abs(direction.z) > 0.0001:
                raise ValueError("Changed camera yaw or elevation: " + key)
            captures[key] = dict(
                yaw=round(angle) % 360,
                position=list(obj.location),
                rotation=list(obj.rotation_euler),
                projection=obj.data.type,
                scale=obj.data.ortho_scale,
            )
    scene.camera = scene.objects["Head · front"]
    for label, group, width, height in [
        ("portrait", "Head", 896, 896),
        ("figure", "Body", 672, 1120),
    ]:
        scene.camera = scene.objects[group + " · front"]
        scene.render.resolution_x, scene.render.resolution_y = width, height
        scene.cycles.samples = 18
        scene.render.filepath = str(out / (label + ".png"))
        bpy.ops.render.render(write_still=True)
    for i, view in enumerate(job["views"].values()):
        scene.camera = scene.objects["Registration " + str(i)]
        scene.render.resolution_x, scene.render.resolution_y = view["size"]
        scene.cycles.samples = 5
        scene.render.filepath = str(out / f"match-{i}.png")
        bpy.ops.render.render(write_still=True)
    report["captures"] = captures
    return report


if __name__ == "__main__":
    file = Path(sys.argv[sys.argv.index("--") + 1])
    job = json.loads(file.read_bytes())
    out = file.parent
    if job["operation"] not in {"build", "inspect"}:
        raise ValueError("Unknown design action")
    result = build(job, out) if job["operation"] == "build" else inspect(job, out)
    (out / (job["operation"] + ".json")).write_text(json.dumps(result, indent=2, allow_nan=False))
