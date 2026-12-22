"""Build a geometry-only Blender master with editable quad meshes and local shape keys."""

import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

from astrally.face import head_template, studio_head


def evaluated_points(scene, *, clay):
    studio = scene.get("head_template") == "studio"
    _, faces, _, *roles = (studio_head if studio else head_template).template()
    deps = bpy.context.evaluated_depsgraph_get()
    coords = []
    for name, (n, q) in faces.items():
        obj = scene.objects[name].evaluated_get(deps)
        mesh = obj.data
        if (
            obj.hide_render
            or not obj.visible_camera
            or not scene.objects[name].visible_get()
            or len(mesh.vertices) != n
            or len(mesh.loops) != q.size
        ):
            raise ValueError(f"{name}: expected visible head template")
        if clay:
            shared = studio and name == "Head"
            if (
                mesh.uv_layers
                or mesh.color_attributes
                or len(obj.material_slots) != (6 if shared else 1)
            ):
                raise ValueError(f"{name}: expected untextured geometry")
            for slot in obj.material_slots:
                mat = slot.material
                if not mat.use_nodes or sorted(node.type for node in mat.node_tree.nodes) != [
                    "BSDF_PRINCIPLED",
                    "OUTPUT_MATERIAL",
                ]:
                    raise ValueError(f"{name}: expected visible clay template")
            if shared:
                labels = np.empty(len(q), "i")
                mesh.polygons.foreach_get("material_index", labels)
                if not np.array_equal(labels + 1, roles[0]):
                    raise ValueError("Changed Studio anatomical labels")
        indices = np.empty(q.size, "i")
        mesh.loops.foreach_get("vertex_index", indices)
        if not np.array_equal(indices, q.ravel()):
            raise ValueError("Unexpected head topology")
        points = np.empty(n * 3, "f")
        mesh.vertices.foreach_get("co", points)
        matrix = np.asarray(obj.matrix_world)
        coords.append(points.reshape(n, 3) @ matrix[:3, :3].T + matrix[:3, 3])
    return np.concatenate(coords) * [1000, -1000, -1000]


def check_texture_source(scene, receipt):
    from astrally.scripts.file_digest import file_sha256

    if not receipt or scene.get("shape_reference") != receipt["reference_lock"]:
        raise ValueError("A template head needs a verified eight-view fit before texture")
    if file_sha256(receipt["points"]) != receipt["sha256"]:
        raise ValueError("Changed head geometry evidence")
    target = np.load(receipt["points"], allow_pickle=False)
    current = evaluated_points(scene, clay=False)
    if current.shape != target.shape or not np.allclose(current, target, rtol=0, atol=0.0001):
        raise ValueError("Head or bob changed after geometry fit")


def build(out):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    kind = json.loads((out / "fitted/shape.json").read_text()).get("template", "custom")
    scene["head_template"] = kind
    module = studio_head if kind == "studio" else head_template
    base, faces, owners, *roles = module.template()
    if kind == "studio":
        scene["studio_source_sha256"] = studio_head.SOURCE
        scene["studio_asset"] = (
            "Human Base Meshes v1.4.1 / Body Female - Realistic / Dan Ulrich / CC0"
        )
    v = np.load(out / "fitted/vertices.npy", allow_pickle=False)
    params = json.loads((out / "fitted/parameters.json").read_text())
    scene["head_parameters_mm"] = json.dumps(params)
    scene["shape_reference"] = json.loads((out / "fitted/shape.json").read_text())["reference_lock"]
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = 768
    scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (0.32, 0.32, 0.32)
    scene.view_settings.view_transform = "Standard"
    mat = bpy.data.materials.new("Untextured clay")
    mat.diffuse_color = (0.52, 0.49, 0.45, 1.0)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Roughness"].default_value = 0.72
    scene.world.use_nodes = True
    scene.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.38
    offset = 0
    objects = {}
    coords = v * np.float32([0.001, -0.001, -0.001])
    for name, (count, q) in faces.items():
        mesh = bpy.data.meshes.new(name)
        mesh.vertices.add(count)
        region = slice(offset, offset + count)
        mesh.vertices.foreach_set("co", coords[region].ravel())
        mesh.loops.add(q.size)
        mesh.loops.foreach_set("vertex_index", q.ravel())
        mesh.polygons.add(len(q))
        mesh.polygons.foreach_set("loop_start", np.arange(0, q.size, 4, dtype="i"))
        mesh.polygons.foreach_set("use_smooth", np.ones(len(q), bool))
        mesh.update(calc_edges=True)
        mesh.materials.append(mat)
        if kind == "studio" and name == "Head":
            for _ in range(5):
                mesh.materials.append(mat)
            mesh.polygons.foreach_set("material_index", (roles[0].astype("i") - 1))
            mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        objects[name] = (obj, region)
        offset += count
    # Local sliders for inspection. Source parameters regenerate all seam neighbours together.
    for key, axis, field, limit in module.controls(base, owners):
        if key not in {
            "pinna_angle_l",
            "pinna_angle_r",
            "pinna_height_l",
            "pinna_height_r",
            "pinna_width_l",
            "pinna_width_r",
            "chin_y",
            "chin_d",
            "nose_d",
            "lips_y",
            "jaw_l_x",
            "jaw_r_x",
            "eye_l_x",
            "eye_r_x",
            "ear_r_x",
            "ear_l_x",
            "helix_r_d",
            "helix_l_d",
            "lobule_l_y",
            "lobule_r_y",
            "bob_width",
            "bob_height",
            "part_x",
            "nape_y",
            "fringe_y",
            "bob_tuck_l_d",
            "bob_tuck_r_d",
        }:
            continue
        for obj, region in objects.values():
            if np.max(np.abs(field[region])) < 0.01:
                continue
            if not obj.data.shape_keys:
                obj.shape_key_add(name="Basis")
            changed = coords[region].copy()
            changed[:, axis] += field[region] * limit * [0.001, -0.001, -0.001][axis]
            sk = obj.shape_key_add(name=key, from_mix=False)
            sk.slider_min = -1
            sk.value = 0.0
            sk.data.foreach_set("co", changed.ravel())
    data = bpy.data.cameras.new("Front")
    data.type = "ORTHO"
    data.ortho_scale = 0.32
    obj = bpy.data.objects.new("Front", data)
    scene.collection.objects.link(obj)
    obj.location = (0, -2, -0.016)
    obj.rotation_euler = Vector((0, 1, 0)).to_track_quat("-Z", "Y").to_euler()
    scene.camera = obj
    scene.view_layers[0].objects.active = objects["Head"][0]
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.region_3d.view_perspective = "CAMERA"
                space.overlay.show_overlays = False
                space.shading.type = "SOLID"
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "model.blend"), compress=True)


if __name__ == "__main__":
    build(Path(sys.argv[-1]))
