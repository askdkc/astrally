"""Private Blender worker. Only the verifier chooses this script and its output paths."""

import hashlib
import json
import math
import runpy
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector


def load(source):
    if source.suffix == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(source))
        scene = bpy.context.scene
        scene.world = bpy.data.worlds.new("Face studio")
        scene.world.color = (0.8, 0.8, 0.8)
        scene.view_settings.view_transform = "Standard"
    if bpy.data.libraries or any(bpy.utils.blend_paths(packed=False)):
        raise ValueError("Pack all dependencies before face verification")
    images = {}
    for image in bpy.data.images:
        if image.type == "RENDER_RESULT":
            continue
        if image.source != "FILE" or not image.packed_file:
            raise ValueError("Expected packed still textures")
        images[image.name] = hashlib.sha256(image.packed_file.data).hexdigest()
    return images


def check_geometry(scene, labels):
    meshes = {o.name: o for o in scene.objects if o.type == "MESH" and not o.hide_render}
    if meshes.keys() != labels.keys():
        raise ValueError("Register every render mesh including occluders")
    if any(
        o.type not in {"MESH", "LIGHT", "CAMERA", "ARMATURE", "EMPTY"}
        or o.is_instancer
        or o.is_holdout
        for o in scene.objects
    ):
        raise ValueError("Unsupported instance, holdout or non-mesh scene")
    guard = runpy.run_path(str(Path(__file__).with_name("model_guard.py")))
    graph = bpy.context.evaluated_depsgraph_get()
    geometry = {}
    for name, obj in meshes.items():
        if labels[name] == "other":
            continue
        if not obj.visible_camera or obj.name not in bpy.context.view_layer.objects:
            raise ValueError(f"Disabled camera visibility for {name}")
        evaluated = obj.evaluated_get(graph)
        row = guard["measure"](guard["triangles"](evaluated))
        # Open features may follow the face, but a flat card must never supply their IDs.
        if not row["normal_spread_ppm"]:
            raise ValueError(f"Flat face part: {name}")
        if labels[name] == "face" and guard["failure"](row):
            raise ValueError(f"Expected a volumetric head with opposing surfaces: {name}")
        geometry[name] = row
    return geometry


def check_materials():
    for tree in [*bpy.data.node_groups, *(m.node_tree for m in bpy.data.materials if m.node_tree)]:
        for node in tree.nodes:
            if node.type in {"CAMERA", "SCRIPT", "BSDF_GLASS", "BSDF_REFRACTION", "LIGHT_PATH"}:
                raise ValueError(f"Unsupported face shader: {node.type}")
            if node.type == "TEX_COORD" and any(
                node.outputs[k].is_linked for k in ("Camera", "Window", "Reflection")
            ):
                raise ValueError("Camera-dependent mapping is not a face surface")
            if node.type == "BSDF_PRINCIPLED":
                transmission = node.inputs["Transmission Weight"]
                if transmission.is_linked or transmission.default_value:
                    raise ValueError("Refractive coverage is unmeasured")


def configure(scene, job):
    if scene.timeline_markers or len(bpy.data.scenes) != 1:
        raise ValueError("Use a single scene without camera cuts")
    if len(scene.view_layers) != 1:
        raise ValueError("Expected one view layer")
    scene.frame_set(job["frame"], subframe=0)
    check_materials()
    geometry = check_geometry(scene, job["objects"])
    r = scene.render
    r.engine = "CYCLES"
    r.film_transparent = True
    r.use_border = r.use_sequencer = r.use_compositing = r.use_motion_blur = False
    r.use_freestyle = r.use_stamp = False
    r.resolution_percentage = 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1
    r.dither_intensity = 0
    r.use_file_extension = True
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.seed = 0
    scene.cycles.use_animated_seed = scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    layer = scene.view_layers[0]
    layer.use_pass_cryptomatte_object = True
    layer.pass_cryptomatte_depth = 8
    layer.use_pass_cryptomatte_accurate = True
    layer.use_pass_combined = True
    if layer.material_override or layer.samples:
        raise ValueError("Unsupported view layer overrides")
    camera = bpy.data.objects.new("Verification", bpy.data.cameras.new("Orthographic"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    scene.camera = camera
    return camera, geometry


def register_camera(camera, job, view):
    cam = view["camera"]
    w, h = view["size"]
    yaw, pitch, roll = (math.radians(cam[k]) for k in ("yaw", "pitch", "roll"))
    axes = Matrix(job["basis"]).transposed()
    orientation = (
        axes
        @ Matrix.Rotation(yaw, 3, "Z")
        @ Matrix.Rotation(math.pi / 2 - pitch, 3, "X")
        @ Matrix.Rotation(roll, 3, "Z")
    )
    if job["projection"] == "study":
        # Existing study sheets use head rotations (extrinsic XYZ) in X-right/Y-up/Z-forward.
        orientation = (
            axes
            @ Matrix.Rotation(math.pi / 2 + pitch, 3, "X")
            @ Matrix.Rotation(-yaw, 3, "Y")
            @ Matrix.Rotation(-roll, 3, "Z")
        )
    ppm = cam["pixels_per_mm"] * 1000
    offset = Vector(((w / 2 - cam["x"]) / ppm, (cam["y"] - h / 2) / ppm, 5))
    transform = orientation.to_4x4()
    transform.translation = Vector(job["center"]) + orientation @ offset
    camera.matrix_world = transform
    camera.data.ortho_scale = max(w, h) / ppm


def render(scene, camera, stem, size):
    r = scene.render
    r.resolution_x, r.resolution_y = size
    r.image_settings.media_type = "MULTI_LAYER_IMAGE"
    r.image_settings.file_format = "OPEN_EXR_MULTILAYER"
    r.image_settings.color_depth = "32"
    r.image_settings.exr_codec = "ZIP"
    r.filepath = str(stem) + ".exr"
    bpy.context.view_layer.update()
    if scene.camera != camera or bpy.ops.render.render(write_still=True) != {"FINISHED"}:
        raise ValueError("Failed to render registered camera")
    r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    r.image_settings.color_depth = "8"
    bpy.data.images["Render Result"].save_render(str(stem) + ".png", scene=scene)
    return dict(matrix=[list(row) for row in camera.matrix_world], scale=camera.data.ortho_scale)


def main(folder):
    job = json.loads((folder / "job.json").read_text())
    images = load(folder / job["model"])
    scene = bpy.context.scene
    camera, geometry = configure(scene, job)
    cameras = {}
    for direction, view in job["views"].items():
        register_camera(camera, job, view)
        cameras[direction] = render(scene, camera, folder / direction, view["size"])
    record = dict(
        blender=bpy.app.version_string,
        build=bpy.app.build_hash.decode(),
        packed_images=images,
        geometry=geometry,
        seed=scene.cycles.seed,
        motion_blur=scene.render.use_motion_blur,
        film_transparent=scene.render.film_transparent,
        compositor=scene.render.use_compositing,
        display=scene.display_settings.display_device,
        look=scene.view_settings.look,
        exposure=scene.view_settings.exposure,
        gamma=scene.view_settings.gamma,
        fps=scene.render.fps / scene.render.fps_base,
        cameras=cameras,
        frame=scene.frame_current,
        layer=scene.view_layers[0].name,
        engine=scene.render.engine,
        device=scene.cycles.device,
        samples=scene.cycles.samples,
        transform=scene.view_settings.view_transform,
        scene=scene.name,
    )
    (folder / "render.json").write_text(json.dumps(record))


main(Path(sys.argv[-1]))
