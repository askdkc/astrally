"""Blender-only geometry and skinning operations for the fixed studio worker."""

import math

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def coords(obj):
    values = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
    obj.data.vertices.foreach_get("co", values.ravel())
    return values.astype(float)


def evaluated(obj):
    bpy.context.view_layer.update()
    return coords(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()))


def surface(name, vertices, faces, colors):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices.tolist(), [], faces)
    if mesh.validate():
        raise ValueError("Invalid reconstructed topology")
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    pigment = mesh.color_attributes.new(name="Pigment", type="FLOAT_COLOR", domain="POINT")
    rgb = np.broadcast_to(np.asarray(colors, dtype=float), vertices.shape)
    rgba = np.column_stack([rgb, np.ones(len(vertices))]).astype(np.float32)
    pigment.data.foreach_set("color", rgba.ravel())
    mat = bpy.data.materials.new(name + " cel")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = nodes.new("ShaderNodeBsdfToon")
    shader.inputs["Size"].default_value = 0.52
    shader.inputs["Smooth"].default_value = 0.04
    color = nodes.new("ShaderNodeVertexColor")
    color.layer_name = pigment.name
    links.new(color.outputs["Color"], shader.inputs["Color"])
    links.new(shader.outputs[0], nodes.get("Material Output").inputs["Surface"])
    mesh.materials.append(mat)
    return obj


def unwrap(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(island_margin=0.003)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    if not obj.data.uv_layers:
        raise ValueError("Missing UV after unwrap")


def sculpt(scene, recipe):
    for name, actor in recipe["actors"].items():
        design = recipe["design"][name]
        mesh = actor["mesh"]
        points = np.asarray(mesh["vertices"], dtype=float)
        lo = points.min(0)
        extent = np.ptp(points, axis=0)
        if extent.min() < 1e-6:
            raise ValueError("Missing depth in reconstruction")
        unit = (points - lo) / extent
        for brush in design["brushes"]:
            distance = np.linalg.norm(unit - brush["center"], axis=1) / brush["radius"]
            falloff = np.maximum(0, 1 - distance**2) ** 3
            points += falloff[:, None] * np.asarray(brush["offset"]) * extent
        rgb = np.asarray(mesh.get("colors_srgb", actor["color"])) / 255.0
        body = surface(
            name,
            points,
            mesh["faces"],
            np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4),
        )
        body["character_id"] = name
        body["minimum"] = lo.tolist()
        body["extent"] = extent.tolist()
        if design.get("neck_cut_z") is not None:
            import bmesh

            cut = lo[2] + design["neck_cut_z"] * extent[2]
            bm = bmesh.new()
            try:
                bm.from_mesh(body.data)
                result = bmesh.ops.bisect_plane(
                    bm,
                    geom=[*bm.verts, *bm.edges, *bm.faces],
                    plane_co=(0, 0, cut),
                    plane_no=(0, 0, 1),
                    clear_outer=True,
                    dist=1e-7,
                )
                rim = [
                    e
                    for e in result["geom_cut"]
                    if isinstance(e, bmesh.types.BMEdge) and e.is_boundary
                ]
                if not rim or not bmesh.ops.holes_fill(bm, edges=rim, sides=0)["faces"]:
                    raise ValueError("Open or missing neck join")
                bm.to_mesh(body.data)
                body.data.update()
            finally:
                bm.free()
        unwrap(body)
        for component in design.get("components", []):
            part = surface(
                name + "." + component["name"],
                lo + np.asarray(component["vertices"]) * extent,
                component["faces"],
                component["color"],
            )
            part["character_id"] = name
            part["face_role"] = component["role"]
            unwrap(part)
        for g in design["garments"]:
            garment = surface(
                name + "." + g["name"],
                lo + np.asarray(g["draped"]) * extent,
                g["triangles"],
                g["color"],
            )
            garment["character_id"] = name
            garment["garment"] = g["name"]
            uv = garment.data.uv_layers.new(name="PatternMetres")
            for loop in garment.data.loops:
                uv.data[loop.index].uv = g["flat_m"][loop.vertex_index]
        for key, view in actor["views"].items():
            az, el = math.radians(view["azimuth"]), math.radians(view["elevation"])
            axis = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
            target = Vector(view["target"])
            cam = bpy.data.objects.new(key, bpy.data.cameras.new(key))
            bpy.context.collection.objects.link(cam)
            if cam.name != key:
                raise ValueError("Duplicate projection name")
            cam.location = target + axis * max(extent) * 3
            cam.rotation_euler = (-axis).to_track_quat("-Z", "Y").to_euler()
            cam.data.type = "ORTHO"
            cam.data.ortho_scale = view["scale"]
            cam["character_id"] = name
            scene.camera = cam
    bpy.ops.object.light_add(type="SUN")
    sun = bpy.context.object
    sun.name = "Studio key"
    sun.rotation_euler = (0.8, -0.65, 0.1)
    sun.data.energy = 3
    scene.render.film_transparent = True


def weights(obj, rig, joints):
    xyz = coords(obj)
    deform = [rig.data.bones[j["name"]] for j in joints]
    groups = [obj.vertex_groups.new(name=b.name) for b in deform]
    height = rig["height"]
    for start in range(0, len(xyz), 4096):
        pts = xyz[start : start + 4096]
        scores = []
        for joint, bone in zip(joints, deform, strict=True):
            a = np.asarray(bone.head_local)
            delta = np.asarray(bone.tail_local) - a
            t = np.clip((pts - a) @ delta / (delta @ delta), 0, 1)
            dist2 = np.sum((pts - a - t[:, None] * delta) ** 2, axis=1)
            scores.append(dist2 / (height * joint["radius"]) ** 2)
        values = np.stack(scores, axis=1)
        nearest = np.argsort(values, axis=1)[:, :4]
        dist = np.take_along_axis(values, nearest, axis=1)
        w = np.exp(-0.5 * (dist - dist[:, 0:1]))
        w[w < 0.001] = 0
        w /= w.sum(axis=1, keepdims=True)
        for i, (ids, ws) in enumerate(zip(nearest, w, strict=True)):
            for index, weight in zip(ids, ws, strict=True):
                if weight > 0:
                    groups[index].add([start + i], float(weight), "REPLACE")
    mod = obj.modifiers.new("Skin", "ARMATURE")
    mod.object = rig
    mod.use_deform_preserve_volume = True


def bind(scene, recipe):
    for name, actor in recipe["design"].items():
        body = scene.objects[name]
        lo, extent = np.array(body["minimum"]), np.array(body["extent"])
        bpy.ops.object.armature_add(enter_editmode=True, location=(0, 0, 0))
        rig = bpy.context.object
        rig.name = name + "-armature"
        rig["height"] = float(extent[2])
        rig["actor"] = name
        bones = rig.data.edit_bones
        root = bones[0]
        root.name = "ROOT"
        root.use_deform = False
        root.tail = (0, 0, extent[2] * 0.06)
        for item in actor["joints"]:
            bone = bones.new(item["name"])
            bone.head = lo + np.asarray(item["head"]) * extent
            bone.tail = lo + np.asarray(item["tail"]) * extent
            bone.parent = bones[item["parent"]]
            bone["axis"] = item["axis"]
            bone["flex"] = item["flex"]
        bpy.ops.object.mode_set(mode="OBJECT")
        for obj in scene.objects:
            if obj.type == "MESH" and obj.get("character_id") == name:
                weights(obj, rig, actor["joints"])
        for bone in rig.pose.bones:
            if bone.name != "ROOT":
                bone.rotation_mode = "XYZ"
                axis = "XYZ".index(bone.bone["axis"])
                limit = math.radians(bone.bone["flex"])
                constraint = bone.constraints.new("LIMIT_ROTATION")
                constraint.owner_space = "LOCAL"
                suffix = "xyz"[axis]
                setattr(constraint, "use_limit_" + suffix, True)
                setattr(constraint, "min_" + suffix, -limit)
                setattr(constraint, "max_" + suffix, limit)


def fabric(scene, actor, design):
    if not design["garments"]:
        return {}
    body = scene.objects[actor]
    bvh = BVHTree.FromPolygons(
        evaluated(body).tolist(), [p.vertices[:] for p in body.data.polygons]
    )
    report = {}
    for pattern in design["garments"]:
        name = pattern["name"]
        cloth = scene.objects[actor + "." + name]
        pos = evaluated(cloth)
        tri = pos[np.asarray(pattern["triangles"])]
        flat = np.asarray(pattern["flat_m"])[np.asarray(pattern["triangles"])]
        ref = flat[:, 1:] - flat[:, :1]
        area = np.abs(np.linalg.det(ref)) * 0.5
        stretch = (
            np.linalg.svd(np.linalg.inv(ref) @ (tri[:, 1:] - tri[:, :1]), compute_uv=False)[:, 0]
            - 1
        )
        fraction = float(area[stretch > pattern["strain_limit"]].sum() / area.sum())
        gaps = []
        for pt in np.concatenate([pos, tri.mean(axis=1)]):
            near, normal, _, dist = bvh.find_nearest(Vector(pt))
            gaps.append(dist if (Vector(pt) - near).dot(normal) >= 0 else -dist)
        report[name] = dict(
            strained_area=fraction,
            max_gap=max(gaps),
            min_gap=min(gaps),
            passed=fraction <= pattern["max_strained_fraction"]
            and min(gaps) >= -1e-5
            and max(gaps) <= pattern["clearance_m"],
        )
    return report


def stress(scene, recipe):
    result = {}
    for rig in list(scene.objects):
        actor = rig.get("actor")
        if rig.type != "ARMATURE" or not actor:
            continue
        from _studio_performance import positions

        bound = [o for o in scene.objects if o.type == "MESH" and o.get("character_id") == actor]
        neutral = positions(bound)
        tests = {}
        for bone in rig.pose.bones:
            if not bone.bone.use_deform:
                continue
            axis = "XYZ".index(bone.bone["axis"])
            for sign in (-1, 1):
                angle = bone.bone["flex"] * sign
                bone.rotation_euler[axis] = math.radians(angle)
                try:
                    moved = positions(bound)
                    displacement = float(np.linalg.norm(neutral - moved, axis=1).max())
                    if not np.isfinite(moved).all() or displacement < rig["height"] * 1e-6:
                        raise ValueError(f"No measurable deformation: {bone.name}")
                    cloth = fabric(scene, actor, recipe["design"][actor])
                    tests[f"{bone.name}:{sign}"] = dict(
                        angle=angle, displacement=displacement, fabric=cloth
                    )
                finally:
                    bone.rotation_euler[axis] = 0
                if not np.allclose(positions(bound), neutral, atol=1e-6, rtol=0):
                    raise ValueError(f"Bind pose not restored: {bone.name}")
        if len(tests) != 2 * len(recipe["design"][actor]["joints"]):
            raise ValueError("Incomplete joint coverage")
        result[actor] = tests
    return result
