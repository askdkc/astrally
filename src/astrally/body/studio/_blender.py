"""Blender-only worker. Open an empty scene in a separate background process."""

import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import face, groom, paint, portrait, wardrobe  # noqa: E402

style_id, pose_path, output_dir, *options = sys.argv[sys.argv.index("--") + 1 :]


def linear(u):
    return u / 12.92 if u < 0.04045 else ((u + 0.055) / 1.055) ** 2.4


def material(col):
    if col in mats:
        return mats[col]
    m = bpy.data.materials.new(col)
    m.use_nodes = True
    rgba = [linear(int(col[i : i + 2], 16) / 255) for i in [1, 3, 5]] + [1.0]
    m.diffuse_color = rgba
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = rgba
    bs.inputs["Roughness"].default_value = 0.72
    bs.inputs["Specular IOR Level"].default_value = 0.18
    m.use_backface_culling = False
    mats[col] = m
    return m


def painted_material(col, family, variant):
    key = f"{family}-{variant}-{col[1:]}"
    if key in mats:
        return mats[key]
    rgb = paint.pixels(
        art, family, np.array([int(col[i : i + 2], 16) for i in (1, 3, 5)], dtype="f"), variant
    )
    h, w = rgb.shape[:2]
    image = bpy.data.images.new(key, width=w, height=h, alpha=False)
    rgba = np.ones((h, w, 4), dtype="f")
    rgba[:, :, :3] = rgb / 255.0
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    image.filepath_raw = str(Path(output_dir) / "textures" / (key + ".png"))
    image.file_format = "PNG"
    image.save()
    image.pack()
    m = material(col).copy()
    m.name = key
    node = m.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.location = (-400, 320)
    bs = m.node_tree.nodes.get("Principled BSDF")
    m.node_tree.links.new(node.outputs[0], bs.inputs["Base Color"])
    mats[key] = m
    return m


def mesh(name, verts, faces, col, layout=None):
    g = bpy.data.meshes.new(name)
    g.from_pydata(np.asarray(verts).tolist(), [], [list(map(int, face)) for face in faces])
    g.update()
    if g.validate(verbose=False):
        raise ValueError("invalid mesh: " + name)
    g.polygons.foreach_set("use_smooth", np.ones(len(g.polygons), dtype=bool))
    if (
        "--rounded" in options
        and collection.name.startswith("01")
        and name not in ("Skin", "Neck")
        and not name.startswith("Ear")
    ):
        g.normals_split_custom_set_from_vertices(
            portrait.shading_normals(verts, landmarks).tolist()
        )
    ob = bpy.data.objects.new(name, g)
    collection.objects.link(ob)
    mapped = paint.mapping(name, verts, faces, landmarks, layout) if art is not None else None
    if mapped:
        family, variant, coords = mapped
        uv = g.uv_layers.new(name="Artwork")
        uv.data.foreach_set("uv", np.ascontiguousarray(coords, dtype="f").ravel())
        g.materials.append(painted_material(col, family, variant))
    else:
        g.materials.append(material(col))
    return ob


def group(label):
    global collection
    collection = bpy.data.collections.new(label)
    bpy.context.scene.collection.children.link(collection)


def draw(style):
    global mats, art, landmarks
    mats = {}
    rounded = "--rounded" in options
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    d = Path(output_dir)
    art = None
    if "--texture" in options:
        (d / "textures").mkdir()
        source = bpy.data.images.load(str(d / "front.png"))
        source.colorspace_settings.name = "Non-Color"
        buf = np.empty(len(source.pixels), dtype="f")
        source.pixels.foreach_get(buf)
        art = buf.reshape(source.size[1], source.size[0], 4)[::-1, :, :3] * 255
        bpy.data.images.remove(source)
    data = np.load(pose_path, allow_pickle=False)

    def blender(v):
        return v[:, [0, 2, 1]].astype(float) * [1, 1, -1]

    xyz = blender(data["pred_vertices"])
    j = blender(data["pred_keypoints_3d"])
    landmarks = j
    faces = data["faces"]
    visible = wardrobe.skin_mask(style, xyz, j)
    # Exposed skin ends at the base of the independently sculpted head.
    ear = j[3:5].mean(0)
    visible &= xyz[:, 2] < ear[2] - 0.114
    visible &= xyz[:, 2] < j[5:7, 2].mean() - (0.02 if style == "A" else 0.125)
    ids = faces[visible[faces].any(1)]
    use, remap = np.unique(ids, return_inverse=True)
    group("01  Face and exposed skin")
    mesh("Skin", xyz[use], remap.reshape(-1, 3), "#f7cda5" if style == "A" else "#dc9567")
    skin = "#f7cda5" if style == "A" else "#dc9567"
    # Bridge the retained shoulders to the base of the head independently of jaw shape.
    q = np.linspace(0, np.pi * 2, 64, endpoint=False)
    rings = []
    if style == "B":
        # The exposed collarbone and neck are one continuous tapered surface.
        for z, rx, ry, y in [
            (-0.276, 0.109, 0.074, 0.016),
            (-0.229, 0.114, 0.092, 0.017),
            (-0.201, 0.100, 0.081, 0.016),
            (-0.182, 0.071, 0.062, 0.015),
        ]:
            rings.append(
                ear + np.stack((rx * np.sin(q), y - ry * np.cos(q), np.full_like(q, z)), 1)
            )
    for z, rx, ry, y in [
        (-0.203 if style == "A" else -0.169, 0.048, 0.047, 0.017),
        (-0.162, 0.046, 0.044, 0.017),
        (-0.129, 0.039, 0.039, 0.012),
        (-0.09, 0.036, 0.039, 0.003),
        (-0.063, 0.038, 0.045, -0.002),
        (-0.037, 0.039, 0.043, -0.005),
        (-0.012, 0.035, 0.039, -0.007),
        (0.01, 0.029, 0.034, -0.01),
    ]:
        rings.append(ear + np.stack((rx * np.sin(q), y - ry * np.cos(q), np.full_like(q, z)), 1))
    if rounded:
        # Continuous taper from the fitted neckline to the narrow jaw.
        for ring in rings:
            h = ring[0, 2] - ear[2]
            t = np.interp(h, [-0.19, -0.13, -0.08, 0], [0, 0.49, 1, 1])
            ring[:, 0] = ear[0] + (ring[:, 0] - ear[0]) * (1 - 0.25 * t)
            ring[:, 1] = ear[1] + (ring[:, 1] - ear[1]) * (1 - 0.27 * t) - 0.006 * t
    ix = np.arange(64 * (len(rings) - 1)).reshape(-1, 64)
    nx = np.roll(ix, -1, axis=1)
    mesh("Neck", np.vstack(rings), np.stack((ix, nx, nx + 64, ix + 64), -1).reshape(-1, 4), skin)
    face.build(style, j, mesh, rounded=rounded)
    group("02  Groom")
    groom.build(style, j, mesh, rounded=rounded)
    group("03  Sportswear")
    wardrobe.build(style, xyz, j, mesh)
    group("04  Review")
    bpy.ops.object.camera_add(location=(0, -5, 0.87))
    camera = bpy.context.object
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 2.0
    camera.rotation_euler = (np.pi * 0.5, 0, 0)
    scene.camera = camera
    for pos, power in [((-3, -4, 5), 430), ((4, -3, 3), 250), ((1, 2, 4), 500)]:
        bpy.ops.object.light_add(type="AREA", location=pos)
        light = bpy.context.object
        light.data.energy = power
        light.data.shape = "DISK"
        light.data.size = 4
        light.rotation_euler = (
            (Vector((0, 0, 0.86)) - light.location).to_track_quat("-Z", "Y").to_euler()
        )
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (0.42, 0.44, 0.48)
    scene.render.resolution_x = 640
    scene.render.resolution_y = 1280
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 6
    scene["study"] = (
        "Static diagnostic. ViT-H paired posture. Hair, sportswear and shoe volume inferred."
    )
    scene["shape_id"] = style
    bpy.ops.object.select_all(action="DESELECT")
    for ar in bpy.context.screen.areas:
        if ar.type == "VIEW_3D":
            ar.spaces.active.region_3d.view_perspective = "CAMERA"
            ar.spaces.active.shading.color_type = "TEXTURE" if art is not None else "MATERIAL"
    bpy.ops.wm.save_as_mainfile(filepath=str(d / "look.blend"))
    bpy.ops.wm.open_mainfile(filepath=str(d / "look.blend"))
    print("LOOK", style, len([o for o in bpy.context.scene.objects if o.type == "MESH"]))
    bpy.ops.export_scene.gltf(
        filepath=str(d / "look.glb"),
        export_format="GLB",
        export_animations=False,
        export_lights=False,
        export_cameras=False,
        export_yup=True,
        export_materials="EXPORT",
    )


draw(style_id)
