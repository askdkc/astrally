"""Background snapshot worker. Never save changes to the opened Blender file."""

import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from astrally.hand import LABELS, names, status
from astrally.hand.geometry import containment, joint_rotation, topology


def resolve(rig, side, naming):
    keys = [f"hand_{side}", *names(side)]
    actual = dict.fromkeys(keys)
    for key in keys:
        name = key
        if naming == "candidate":
            name = key.replace("hand", "Hand").replace("_", ".")[:-1] + side.upper()
        if name not in rig.pose.bones:
            raise ValueError(f"Missing bone {name}")
        actual[key] = name
    for i, key in enumerate(keys[1:]):
        parent = keys[i] if i % 3 else keys[0]
        bone = rig.pose.bones[actual[key]]
        if actual[parent] not in {p.name for p in bone.parent_recursive}:
            raise ValueError(f"{key} is not under {parent}")
    return actual


def rotation(bone):
    rest = bone.bone
    bind = rest.parent.matrix_local.inverted() @ rest.matrix_local
    pose = bone.parent.matrix.inverted() @ bone.matrix
    return (bind.inverted() @ pose).to_quaternion()


def skeleton(rig, mapping, reference, profile):
    world = rig.matrix_world
    bones = {}
    wrist, *keys = mapping
    for i, key in enumerate(keys):
        bone = rig.pose.bones[mapping[key]]
        rest = bone.bone
        head, tail = world @ bone.head, world @ bone.tail
        length = (tail - head).length
        bind = (world.to_3x3() @ (rest.tail_local - rest.head_local)).length
        if min(length, bind) < 1e-8:
            raise ValueError(f"Degenerate finger bone {key}")
        gap = (
            (head - world @ rig.pose.bones[mapping[keys[i - 1]]].tail).length * 1000
            if i % 3
            else None
        )
        q = rotation(bone)
        delta = reference[key].inverted() @ q if reference else q
        joint = ("CMC", "MCP", "IP") if i < 3 else ("MCP", "PIP", "DIP")
        bones[key] = dict(
            head=list(head),
            tail=list(tail),
            length_mm=length * 1000,
            ratio=length / bind,
            gap_mm=gap,
            local_delta_wxyz=list(q),
            joint_hint=joint[i % 3],
            deform=rest.use_deform,
            **joint_rotation(list(delta), profile.get(key)),
        )
    lengths = [k for k, b in bones.items() if abs(b["ratio"] - 1) > 0.01]
    gaps = [k for k, b in bones.items() if (b["gap_mm"] or 0) > 1]
    flagged = [k for k, b in bones.items() if b["status"] in ("flagged", "singular")]
    calibrated = all(b["status"] != "uncalibrated" for b in bones.values())
    return dict(
        wrist=list(world @ rig.pose.bones[mapping[wrist]].head),
        bones=bones,
        length_alerts=lengths,
        gap_alerts=gaps,
        axis_alerts=flagged,
        bone_length_review=status(lengths),
        joint_connection_review=status(gaps),
        joint_axis_review=status(flagged) if flagged or calibrated else "pending",
    )


def snapshot(obj, graph, mappings, deform_groups=()):
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
    try:
        mesh.calc_loop_triangles()
        vertices = np.array([evaluated.matrix_world @ v.co for v in mesh.vertices])
        faces = np.array([tri.vertices[:] for tri in mesh.loop_triangles], dtype=np.int64)
        if not len(faces) or not np.isfinite(vertices).all():
            raise ValueError(f"Empty or invalid evaluated mesh {obj.name}")
        parts = {}
        for side, mapping in mappings.items():
            lookup = {
                name: (1 if i == 0 else 2 + (i - 1) // 3) for i, name in enumerate(mapping.values())
            }
            groups = {
                g.index: lookup.get(g.name, 0)
                for g in evaluated.vertex_groups
                if g.name in deform_groups
            }
            weights = np.zeros((len(vertices), 7))
            for v in mesh.vertices:
                for g in v.groups:
                    if g.group in groups:
                        weights[v.index, groups[g.group]] += g.weight
            ids = weights[faces].sum(axis=1).argmax(axis=1)
            if not set(range(1, 7)) <= set(ids):
                raise ValueError(f"Missing palm or finger surface weights on {side}")
            parts[side] = ids.astype(np.uint8)
        return vertices, faces, parts
    finally:
        evaluated.to_mesh_clear()


def tree(vertices, faces):
    return BVHTree.FromPolygons(vertices.tolist(), faces.tolist(), all_triangles=True)


def gaps(surface, vertices, faces, ids):
    """Sample distances from each weight region to a prop. No grip verdict."""
    result = {}
    for index, name in enumerate(LABELS[1:], 1):
        indices = np.unique(faces[ids == index])
        distance, vertex = min(
            (surface.find_nearest(vertices[i].tolist())[3], int(i)) for i in indices
        )
        result[name] = dict(vertex=vertex, distance_mm=distance * 1000)
    return result


def measure_frame(scene, body, rig, mappings, refs, job, root):
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = rig.evaluated_get(graph)
    frame = scene.frame_current
    mode = job["mode"]
    drawing = mode in ("review", "occlusion", "multiview", "lineart")
    collisions = mode in ("review", "collision")
    anatomy = mode in ("review", "anatomy")
    data = dict(
        frame=frame,
        blender=bpy.app.version_string,
        armature=rig.name,
        body=body.name,
        hands={},
        modifiers=[m.name for m in body.modifiers if m.show_viewport],
    )
    for side, mapping in mappings.items():
        data["hands"][side] = dict(
            side=side,
            mapping=mapping,
            rig_review="passed",
            **skeleton(evaluated, mapping, refs.get(side), job["profile"]),
        )
    if mode == "pose":
        return data
    deform_groups = {b.name for b in evaluated.data.bones if b.use_deform}
    vertices, faces, parts = snapshot(body, graph, mappings, deform_groups)
    data["mesh"] = topology(vertices, faces)
    data["mesh"]["topology_sha256"] = sha256(faces.astype("<i8").tobytes()).hexdigest()
    if anatomy or collisions:
        surface = tree(vertices, faces)
    if anatomy:
        for row in data["hands"].values():
            row.update(
                containment(
                    vertices,
                    faces,
                    row["bones"],
                    lambda p: surface.find_nearest(p.tolist())[3],
                    data["mesh"],
                )
            )
    if collisions:
        pairs = [
            (i, j)
            for i, j in surface.overlap(surface)
            if i < j and not set(faces[i]).intersection(faces[j])
        ]
        data["body_self_pairs"] = pairs
        for side, row in data["hands"].items():
            ids = parts[side]
            hits = [(i, j) for i, j in pairs if ids[i] or ids[j]]
            counts = Counter("/".join(sorted((LABELS[ids[i]], LABELS[ids[j]]))) for i, j in hits)
            row.update(
                self_pairs=hits,
                self_parts=dict(counts),
                self_collision_review=status(hits),
                prop_pairs={},
                prop_nearest={},
            )
    arrays = dict(vertices=vertices, faces=faces, **parts)
    for k, name in enumerate(job["props"], 7):
        obj = scene.objects.get(name)
        if not obj or obj.type != "MESH" or obj == body:
            raise ValueError(f"Expected a separate mesh prop {name!r}")
        if job["study"] and name.startswith("Study.") and obj.get("pose_frame") != frame:
            raise ValueError(f"{name} does not match the study frame")
        points, tris, _ = snapshot(obj, graph, {})
        if collisions:
            prop_surface = tree(points, tris)
            hits = surface.overlap(prop_surface)
            for side, row in data["hands"].items():
                row["prop_nearest"][name] = gaps(prop_surface, vertices, faces, parts[side])
                row["prop_pairs"][name] = [(i, j) for i, j in hits if parts[side][i]]
        if drawing:
            arrays[f"v{k}"], arrays[f"f{k}"] = points, tris
    if collisions and job["props"]:
        for row in data["hands"].values():
            row["prop_collision_review"] = status(any(row["prop_pairs"].values()))
    if drawing:
        np.savez(root / f"{frame}.npz", **arrays)
    return data


def main():
    root = Path(sys.argv[sys.argv.index("--") + 1])
    job = json.loads((root / "job.json").read_text())
    bpy.ops.wm.open_mainfile(filepath=job["source"], load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    body = scene.objects.get(job["body"])
    if not body or body.type != "MESH" or scene.unit_settings.scale_length != 1:
        raise ValueError("Expected named body mesh in metre-scale scene")
    rigs = [
        m.object for m in body.modifiers if m.type == "ARMATURE" and m.show_viewport and m.object
    ]
    if len(rigs) != 1:
        raise ValueError("Expected one active body armature")
    rig = rigs[0]
    subs = [m for m in body.modifiers if m.type == "SUBSURF" and m.show_viewport]
    if job["surface"] == "base":
        for mod in subs:
            mod.show_viewport = False
    elif job["surface"] == "smooth":
        if subs:
            raise ValueError("Subdivision already active. Use the evaluated surface")
        body.modifiers.new("Hand review", "SUBSURF").levels = 1
    mappings = {s: resolve(rig, s, job["naming"]) for s in job["sides"]}
    refs = {}
    frames = job["frames"] or [scene.frame_current]
    if job["study"]:
        marker = scene.timeline_markers.get("Hands / " + job["study"])
        if marker is None or frames != [marker.frame]:
            raise ValueError("Named study missing or moved in the selected rig")
    if job["reference"] is not None:
        scene.frame_set(job["reference"])
        if scene.frame_current != job["reference"]:
            raise ValueError("Reference frame outside Blender range")
        evaluated = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
        for side, mapping in mappings.items():
            refs[side] = {k: rotation(evaluated.pose.bones[mapping[k]]) for k in names(side)}
    for frame in frames:
        scene.frame_set(frame)
        if scene.frame_current != frame:
            raise ValueError("Frame outside Blender range")
        data = measure_frame(scene, body, rig, mappings, refs, job, root)
        (root / f"{frame}.json").write_text(json.dumps(data, allow_nan=False))
    (root / "frames.json").write_text(json.dumps(frames))


if __name__ == "__main__":
    main()
