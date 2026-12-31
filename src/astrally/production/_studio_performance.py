"""Blender-only readback. No changes saved to the tested scene."""

import math

import bpy
import numpy as np
from mathutils import Matrix


def topology(scene):
    result = {}
    widgets = {p.custom_shape for rig in scene.objects if rig.pose for p in rig.pose.bones}
    for obj in scene.objects:
        if obj.type != "MESH" or obj in widgets:
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        edges = np.bincount([loop.edge_index for loop in mesh.loops], minlength=len(mesh.edges))
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        result[obj.name] = dict(
            role=obj.get("face_role", "garment" if obj.get("garment") else "body"),
            faces=len(mesh.polygons),
            triangles=len(mesh.loop_triangles),
            quads=sum(len(f.vertices) == 4 for f in mesh.polygons),
            edges_over_two_faces=int(np.count_nonzero(edges > 2)),
            degenerate_faces=sum(f.area < 1e-12 for f in mesh.polygons),
            uv_maps=len(mesh.uv_layers),
            finite=bool(np.isfinite(coords).all()),
            loose_vertices=len(mesh.vertices) - len({loop.vertex_index for loop in mesh.loops}),
        )
    return result


def positions(bound):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    parts = []
    for obj in bound:
        evaluated = obj.evaluated_get(graph)
        coords = np.empty(len(evaluated.data.vertices) * 3, dtype=np.float32)
        evaluated.data.vertices.foreach_get("co", coords)
        world = np.asarray(evaluated.matrix_world)
        parts.append(coords.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3])
    if not parts or not np.isfinite(np.concatenate(parts)).all():
        raise ValueError("Missing or nonfinite evaluated skin")
    return np.concatenate(parts)


def exercise(scene, job, out):
    results = {}
    for actor, test in job["probes"].items():
        rig = scene.objects[test["rig"]]
        bound = [
            obj
            for obj in scene.objects
            if obj.type == "MESH"
            and any(
                m.type == "ARMATURE" and m.object == rig and m.show_render and m.show_viewport
                for m in obj.modifiers
            )
        ]
        if job["scratch"]:
            for obj in scene.objects:
                if obj.type == "MESH":
                    obj.hide_render = obj.get("character_id") != actor
        neutral = positions(bound)
        span = float(np.ptp(neutral, axis=0).max())
        motions = {}
        for action in ("smile", "run", "wave"):
            controls = test[action]
            saved = {c["bone"]: rig.pose.bones[c["bone"]].matrix_basis.copy() for c in controls}
            sequence = []
            try:
                for i in range(3):
                    for c in controls:
                        bone = rig.pose.bones[c["bone"]]
                        delta = Matrix.Rotation(math.radians(c["degrees"][i]), 4, c["axis"])
                        bone.matrix_basis = saved[bone.name] @ delta
                    current = positions(bound)
                    if current.shape != neutral.shape:
                        raise ValueError("Changed vertex correspondence during rig test")
                    sequence.append(current)
                    for angle, camera in test["views"].items():
                        scene.camera = scene.objects[camera]
                        scene.render.resolution_x, scene.render.resolution_y = test["sizes"][camera]
                        scene.render.filepath = str(out / f"probe.{actor}.{action}.{angle}.{i}.png")
                        bpy.ops.render.render(write_still=True)
            finally:
                for key, matrix in saved.items():
                    rig.pose.bones[key].matrix_basis = matrix
            if not np.allclose(positions(bound), neutral, atol=1e-6, rtol=0):
                raise ValueError(f"Failed to restore neutral pose for {actor} {action}")
            steps = [
                float(np.linalg.norm(a - b, axis=1).max())
                for a, b in zip(sequence, sequence[1:], strict=False)
            ]
            if min(steps) <= span * 1e-6:
                raise ValueError(f"No skin movement for {actor} {action}")
            motions[action] = dict(max_displacements=steps, restored=True)
        results[actor] = motions
    if not results:
        raise ValueError("No rig actions exercised")
    return results


def wireframe(scene, out, name):
    # Freestyle contours and shader wireframe triangulate quads. Render the real mesh edges.
    layer = bpy.context.view_layer
    previous = layer.material_override
    clay = bpy.data.materials.new("QA clay")
    clay.use_nodes = True
    line = bpy.data.materials.new("QA edges")
    line.use_nodes = True
    line.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (
        0.003,
        0.003,
        0.003,
        1,
    )
    changed = []
    try:
        if previous:
            raise ValueError("Unexpected view layer override")
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render:
                continue
            old = obj.data
            obj.data = old.copy()
            obj.data.materials.clear()
            obj.data.materials.append(clay)
            obj.data.materials.append(line)
            mod = obj.modifiers.new("QA edges", "WIREFRAME")
            mod.use_replace = False
            mod.use_even_offset = False
            mod.thickness = scene.camera.data.ortho_scale / max(
                scene.render.resolution_x, scene.render.resolution_y
            )
            mod.material_offset = 1
            changed.append((obj, mod, old))
        scene.render.filepath = str(out / f"wire.{name}.png")
        bpy.ops.render.render(write_still=True)
    finally:
        for obj, mod, old in reversed(changed):
            obj.modifiers.remove(mod)
            trial = obj.data
            obj.data = old
            bpy.data.meshes.remove(trial)
        bpy.data.materials.remove(clay)
        bpy.data.materials.remove(line)
