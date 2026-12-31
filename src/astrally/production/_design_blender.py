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
    bg.inputs[0].default_value = (0.88, 0.83, 0.81, 1)
    bg.inputs[1].default_value = 0.33
    path = world.node_tree.nodes.new("ShaderNodeLightPath")
    mix = world.node_tree.nodes.new("ShaderNodeMixRGB")
    mix.inputs[1].default_value = (0.88, 0.83, 0.81, 1)
    mix.inputs[2].default_value = (1.78, 1.63, 1.52, 1)
    world.node_tree.links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
    world.node_tree.links.new(mix.outputs[0], bg.inputs[0])
    scene.world = world
    for label, loc, power, size, tint in [
        ("Key", (-1.6, -2.45, 2.82), 76, 1.35, (1, 0.89, 0.81)),
        ("Fill", (1.45, -1.65, 1.79), 29, 1.8, (0.78, 0.86, 1)),
        ("Crown", (1.1, 0.92, 2.78), 86, 1.3, (1, 0.81, 0.63)),
        ("Reflection", (-0.2, -1.21, 1.77), 2, 0.16, (1, 0.94, 0.91)),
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


def tailor_pose(scene):
    """Keep the body, its neutral key and every pattern on the same relaxed pose."""

    def adjust(v, arm):
        x, y, z = v.T * 1000
        a = abs(x)
        # Reduce separation from the waist progressively, from shoulder to wrist.
        s = np.interp(
            z,
            [0, 405, 680, 770, 940, 1210, 1310, 1395],
            [0.85, 0.83, 0.85, 0.86, 0.87, 0.90, 0.86, 1],
        )
        wrist = np.clip((1190 - z) / 360, 0, 1) * np.clip((a - 190) / 85, 0, 1)
        wrist *= np.clip((z - 570) / 105, 0, 1)
        finger = np.clip((805 - z) / 120, 0, 1) * np.clip((a - 275) / 65, 0, 1)
        if not arm:
            wrist.fill(0)
            finger.fill(0)
        xx = x * s - np.sign(x) * (46 * wrist + 41 * finger**1.65)
        yy = y + finger * (0.42 * (-70 - y) - 14)
        zz = z + finger**2 * 12 - 42 * wrist
        zz -= np.clip((a - 72) / 125, 0, 1) * 16 * np.exp(-(((z - 1340) / 82) ** 2))
        zz -= 44 * np.exp(-(((z - 392) / 142) ** 2))
        if not arm:
            zz += 24 * np.exp(-(((z - 747) / 100) ** 2))
        return np.stack((xx, yy, zz), axis=-1) * 0.001

    for ob in scene.objects:
        if ob.type not in ("MESH", "CURVE") or not (
            ob.name == "Anatomy" or ob.get("role") == "garment"
        ):
            continue
        arm = ob.name == "Anatomy" or ob.name.startswith(("Sleeve", "Cuff |", "Wrist |"))
        if ob.type == "MESH":
            for data in [ob.data.vertices] + (
                [b.data for b in ob.data.shape_keys.key_blocks] if ob.data.shape_keys else []
            ):
                xyz = np.empty((len(data), 3), dtype="f")
                data.foreach_get("co", xyz.ravel())
                data.foreach_set("co", np.ascontiguousarray(adjust(xyz, arm), dtype="f").ravel())
            ob.data.update()
        else:
            for spline in ob.data.splines:
                xyzw = np.empty((len(spline.points), 4), dtype="f")
                spline.points.foreach_get("co", xyzw.ravel())
                xyzw[:, :3] = adjust(xyzw[:, :3], arm)
                spline.points.foreach_set("co", xyzw.ravel())


def fit_scales(scene, ratios):
    """Fit the assembled figure in 3D, including all independent fibers and trims."""
    # Bound changes to the cage. Transition on the neck below any guide roots.
    head = np.clip(ratios["head"] * 1.42 / ((1 - ratios["head"]) * 0.236), 0.96, 1.047)

    def fit(p):
        z = p[:, 2].copy()
        neck = np.clip((z - 1.37) / 0.052, 0, 1)
        k = 1 + (head - 1) * neck**2 * (3 - 2 * neck)
        p[:, 0] *= k
        p[:, 1] = -0.046 + (p[:, 1] + 0.046) * k
        p[:, 2] = 1.434 + (z - 1.434) * k

    for ob in scene.objects:
        if ob.type == "MESH":
            for row in [ob.data.vertices] + (
                [key.data for key in ob.data.shape_keys.key_blocks] if ob.data.shape_keys else []
            ):
                points = np.empty((len(row), 3), "f")
                row.foreach_get("co", points.ravel())
                fit(points)
                row.foreach_set("co", points.ravel())
            ob.data.update()
        if ob.type == "CURVES":
            points = np.empty((len(ob.data.points), 3), "f")
            ob.data.position_data.foreach_get("vector", points.ravel())
            fit(points)
            ob.data.position_data.foreach_set("vector", points.ravel())
        if ob.type == "CURVE":
            for spline in ob.data.splines:
                points = np.empty((len(spline.points), 4), "f")
                spline.points.foreach_get("co", points.ravel())
                fit(points)
                spline.points.foreach_set("co", points.ravel())
    scene["head_scale"] = float(head)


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
    tailor_pose(scene)
    if "construction" in style:
        fit_scales(scene, style["construction"])
    lights(scene)
    for name, az in job["angles"].items():
        camera(scene, "Body · " + name, az, 1.82, (0, 0, 0.85))
        camera(scene, "Head · " + name, az, 0.449, (0, -0.054, 1.481))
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


def lash_coverage(scene, xyz, job):
    """Projected tip clusters after occlusion by mesh surfaces, excluding lid ink."""
    graph = bpy.context.evaluated_depsgraph_get()
    tips = xyz[:, -1]
    result = {}
    for label in job["angles"]:
        cam = scene.objects["Head · " + label]
        inv = cam.matrix_world.inverted()
        ray = cam.matrix_world.to_quaternion() @ Vector((0, 0, 1))
        projected = []
        for tip in tips:
            p = Vector(tip)
            hit, *_ = scene.ray_cast(graph, p + ray * 0.00001, ray, distance=1.0)
            if not hit:
                projected.append((inv @ p).x * 1000)
        ordered = np.sort(projected)
        result[label] = dict(
            exposed_tips=len(ordered),
            groups=int(bool(len(ordered))) + int(np.count_nonzero(np.diff(ordered) > 0.6)),
        )
    return result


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
    skin = scene.objects["Anatomy"].evaluated_get(bpy.context.evaluated_depsgraph_get())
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
            xyz = np.empty(len(data.points) * 3, "f")
            data.position_data.foreach_get("vector", xyz)
            roots = np.unique(xyz.reshape(n, -1, 3)[:, 0], axis=0)
            distances = []
            for root in roots:
                hit, v, _, _ = skin.closest_point_on_mesh(Vector(root))
                if not hit:
                    raise ValueError("Unmeasurable fiber root")
                distances.append((Vector(root) - v).length * 1000)
            report["fibers"][obj.name] = dict(
                roots_measured=len(roots),
                max_root_gap_mm=max(distances),
                sample=obj["sample"],
                guides=obj["guide_sha256"],
                generator=obj["generator"],
                strands=n,
                tapered=bool(np.all(r[:, 0] > r[:, -1])),
            )
            if " lashes." in obj.name:
                report["fibers"][obj.name]["projected_tips_0_6mm"] = lash_coverage(
                    scene, xyz.reshape(n, -1, 3), job
                )
    captures = {}
    for group in ("Head", "Body"):
        for name, az in job["angles"].items():
            obj = scene.objects[group + " · " + name]
            scene.camera = obj
            scene.render.resolution_x, scene.render.resolution_y = (
                (384, 384) if group == "Head" else (288, 512)
            )
            scene.cycles.samples = 9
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
        ("portrait", "Head", 1280, 1280),
        ("figure", "Body", 900, 1500),
    ]:
        scene.camera = scene.objects[group + " · front"]
        scene.render.resolution_x, scene.render.resolution_y = width, height
        scene.cycles.samples = 44
        scene.render.filepath = str(out / (label + ".png"))
        bpy.ops.render.render(write_still=True)
    for i, view in enumerate(job["views"].values()):
        scene.camera = scene.objects["Registration " + str(i)]
        scene.render.resolution_x, scene.render.resolution_y = view["size"]
        scene.cycles.samples = 9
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
