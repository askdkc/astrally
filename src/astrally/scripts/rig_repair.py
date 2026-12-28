"""Bounded post-skin corrections on a copy of a trusted, self-contained Blender rig."""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def bulk(items, field, dtype):
    values = np.empty((len(items), 3), dtype)
    items.foreach_get(field, values.ravel())
    return values


def sample(obj, graph):
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.data
    require(len(mesh.vertices) == len(obj.data.vertices) and len(mesh.polygons), obj.name)
    matrix = np.array(evaluated.matrix_world, dtype=np.float64)
    linear = matrix[:3, :3]
    require(np.linalg.det(linear) > 1e-10, "Mirrored or singular mesh")
    points = bulk(mesh.vertices, "co", np.float32) @ linear.T + matrix[:3, 3]
    require(np.isfinite(points).all(), "Invalid vertex")
    triangles = bulk(mesh.loop_triangles, "vertices", np.int32)
    return points, triangles, linear


def normals(points, faces):
    a, b, c = faces.T
    return np.cross(points[b] - points[a], points[c] - points[a])


def surface(points, faces):
    return BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)


def self_hits(tree, faces):
    return sorted(
        (i, j) for i, j in tree.overlap(tree) if i < j and not set(faces[i]).intersection(faces[j])
    )


def indices(ids, count):
    require(
        ids and all(type(i) is int and 0 <= i < count for i in ids) and len(set(ids)) == len(ids),
        "Invalid vertex mask",
    )
    return np.array(ids)


def contacts(cfg, frame, points, graph, anchors, row, propose):
    for k, patch in enumerate(cfg["contacts"]):
        if not patch["start"] <= frame < patch["end"]:
            continue
        obj = bpy.context.scene.objects[patch["support"]].evaluated_get(graph)
        matrix = np.array(obj.matrix_world, dtype=np.float64)
        rotation = matrix[:3, :3]
        require(
            np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6)
            and np.linalg.det(rotation) > 0,
            "Expected a rigid support frame",
        )
        ids = indices(patch["vertices"], len(points))
        local = (points[ids] - matrix[:3, 3]) @ rotation
        origin, previous, travel = anchors.setdefault(k, (local, local, np.zeros(len(ids))))
        travel += np.linalg.norm(local[:, :2] - previous[:, :2], axis=1)
        anchors[k] = origin, local, travel
        residual = origin - local
        residual[:, 2] = -local[:, 2]
        row["contacts"][str(k)] = dict(
            xy_mm=(1000 * np.linalg.norm(residual[:, :2], axis=1)).tolist(),
            height_mm=(1000 * local[:, 2]).tolist(),
            travel_mm=(1000 * travel).tolist(),
        )
        if (
            cfg["apply"]
            and frame not in cfg["protected"]
            and np.max(np.linalg.norm(residual, axis=1)) * 1000 > cfg["tolerance_mm"]
        ):
            require(
                np.max(np.linalg.norm(residual - residual[0], axis=1)) * 1000
                <= cfg["tolerance_mm"],
                "Inconsistent plant, split heel/ball/toe intervals",
            )
            propose(ids, residual @ rotation.T)


def joints(cfg, frame, points, row, propose):
    for k, joint in enumerate(cfg["joints"]):
        reference = joint["reference_mm3"].get(str(frame))
        if reference is None:
            continue
        ids = indices(joint["vertices"], len(points))
        patch = points[ids]
        # A registered tetrahedral cage. Cells must not overlap.
        cells = np.asarray(joint["cells"])
        require(
            cells.ndim == 2
            and cells.shape[1] == 4
            and cells.dtype.kind == "i"
            and cells.min() >= 0
            and cells.max() < len(ids)
            and len(np.unique(cells)) == len(ids),
            "Invalid cage",
        )
        a, b, c, d = patch[cells].transpose(1, 0, 2)
        volumes = np.linalg.det(np.stack((b - a, c - a, d - a), axis=1)) * 1e9 / 6
        require(
            np.all(volumes > 0) and np.isfinite(reference) and reference > 0,
            "Inverted joint cell or missing volume",
        )
        volume = float(volumes.sum())
        row["joints"][str(k)] = dict(volume_mm3=volume, ratio=volume / reference)
        if volume < reference * joint["min_ratio"]:
            propose(ids, (patch - patch.mean(axis=0)) * ((reference / volume) ** (1 / 3) - 1))


def garment(tree, points, faces, clearance, propose):
    cloth = surface(points, faces)
    hits = sorted(tree.overlap(cloth))
    inside, corrections = [], []
    for i, point in enumerate(points):
        near, normal, _, distance = tree.find_nearest(Vector(point))
        require(near is not None and normal.length > 0, "Ambiguous body surface")
        if (Vector(point) - near).dot(normal) < 0:
            inside.append(i)
            corrections.append(np.array(near) - point + np.array(normal) * clearance)
    if inside and propose is not None:
        propose(inside, corrections)
    return dict(inside=inside, intersections=hits, self_hits=self_hits(cloth, faces))


def proposal(cfg, changes, frame, samples, name):
    def add(ids, delta):
        if not cfg["apply"] or frame in cfg["protected"]:
            return
        if name != cfg["body"]:
            mask = indices(cfg["garment_masks"][name], len(samples[name][0]))
            require(set(ids) <= set(mask), "Garment correction outside mask")
        locked = cfg.get("protected_vertices", {}).get(name, [])
        require(not set(ids).intersection(locked), "Protected vertex in correction")
        patch = changes.setdefault((name, frame), {})
        for i, d in zip(ids, delta, strict=True):
            require(i not in patch, "Overlapping edits")
            require(np.linalg.norm(d) * 1000 <= cfg["max_mm"], "Correction exceeds budget")
            patch[int(i)] = d

    return add


def sample_times(cfg):
    # Binary fractions preserve the frame key across Blender and JSON.
    steps = cfg.get("substeps", 1)
    for tick in range(cfg["start"] * steps, cfg["end"] * steps + 1):
        yield tick // steps if tick % steps == 0 else tick / steps


def scan(cfg):
    scene = bpy.context.scene
    body = cfg["body"]
    names = [body, *cfg["garments"]]
    require(
        len(set(names)) == len(names) and scene.unit_settings.scale_length == 1,
        "Expected distinct metre-scale meshes",
    )
    objects = {name: scene.objects[name] for name in names}
    skin = [m for m in objects[body].modifiers if m.type == "ARMATURE"]
    require(len(skin) == 1, "Expected one armature modifier")
    rig = skin[0].object
    require(rig and rig.type == "ARMATURE", "Body requires an armature")
    anchors, records, changes = {}, {}, {}
    for name, ids in cfg.get("protected_vertices", {}).items():
        require(name in objects, "Unknown protected mesh")
        indices(ids, len(objects[name].data.vertices))
    for frame in sample_times(cfg):
        scene.frame_set(int(frame // 1), subframe=frame % 1)
        graph = bpy.context.evaluated_depsgraph_get()
        samples = {n: sample(o, graph) for n, o in objects.items()}
        points, faces, _ = samples[body]
        tree = surface(points, faces)
        row = dict(contacts={}, joints={}, self_hits=self_hits(tree, faces), garments={})
        skeleton = rig.evaluated_get(graph)
        pose = np.array(
            [np.array(skeleton.matrix_world), *(np.array(b.matrix) for b in skeleton.pose.bones)]
        )
        records[frame] = row, samples, pose

        move = proposal(cfg, changes, frame, samples, body)
        contacts(cfg, frame, points, graph, anchors, row, move)
        joints(cfg, frame, points, row, move)
        # Only a supplied same-pose target can disambiguate which side should move.
        involved = {int(v) for pair in row["self_hits"] for f in pair for v in faces[f]}
        for target in cfg.get("self_targets", {}).get(str(frame), []):
            ids = indices(target["vertices"], len(points))
            require(involved.issuperset(ids), "Target outside self-intersection")
            goal = np.asarray(target["world_m"])
            require(goal.shape == (len(ids), 3), "Invalid self target")
            move(ids, goal - points[ids])
        # Keep the audit on the original surface. Solve cloth against the proposed
        # post-skin body, including new penetrations caused by volume recovery.
        patch = changes.get((body, frame))
        target_tree = tree
        if patch and cfg["garments"]:
            target = points.copy()
            target[list(patch)] += list(patch.values())
            target_tree = surface(target, faces)
        for name in cfg["garments"]:
            args = (*samples[name][:2], cfg["clearance_mm"] / 1000)
            move_cloth = proposal(cfg, changes, frame, samples, name)
            row["garments"][name] = garment(tree, *args, None if patch else move_cloth)
            if patch:
                garment(target_tree, *args, move_cloth)
    return records, changes


def install(name, corrections, records, steps):
    obj = bpy.context.scene.objects[name]
    require(
        not obj.library and not obj.data.library and obj.data.users == 1,
        "Shared or linked geometry",
    )
    group = bpy.data.node_groups.new("Astrally local repair", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        group.interface.new_socket(
            name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
        )
    node, link = group.nodes.new, group.links.new
    geometry = node("NodeGroupInput").outputs[0]
    time = node("GeometryNodeInputSceneTime")
    time.location = (-1200, 0)
    for frame, patch in corrections:
        points, _, linear = records[frame][1][name]
        offsets = np.zeros(points.shape, np.float32)
        offsets[list(patch)] = np.asarray(list(patch.values())) @ np.linalg.inv(linear).T
        attr = obj.data.attributes.new(f"astrally_delta_{frame}", "FLOAT_VECTOR", "POINT")
        attr.data.foreach_set("vector", offsets.ravel())
        read = node("GeometryNodeInputNamedAttribute")
        read.data_type = "FLOAT_VECTOR"
        read.inputs["Name"].default_value = attr.name
        read.location = (-600, -100 * len(group.nodes))
        # Linear hat basis. Zero at both adjacent samples and everywhere beyond.
        difference = node("ShaderNodeMath")
        difference.operation = "SUBTRACT"
        difference.inputs[1].default_value = frame
        difference.location = read.location + Vector((-420, -180))
        link(time.outputs["Frame"], difference.inputs[0])
        distance = node("ShaderNodeMath")
        distance.operation = "ABSOLUTE"
        distance.location = difference.location + Vector((200, 0))
        link(difference.outputs[0], distance.inputs[0])
        hat = node("ShaderNodeMath")
        hat.operation = "MULTIPLY_ADD"
        hat.use_clamp = True
        hat.inputs[1].default_value = -steps
        hat.inputs[2].default_value = 1
        hat.location = read.location + Vector((0, -180))
        link(distance.outputs[0], hat.inputs[0])
        weight = hat.outputs[0]
        scale = node("ShaderNodeVectorMath")
        scale.location = read.location + Vector((210, 0))
        scale.operation = "SCALE"
        link(read.outputs["Attribute"], scale.inputs[0])
        link(weight, scale.inputs["Scale"])
        move = node("GeometryNodeSetPosition")
        move.location = scale.location + Vector((210, 0))
        link(geometry, move.inputs["Geometry"])
        link(scale.outputs[0], move.inputs["Offset"])
        geometry = move.outputs[0]
    output = node("NodeGroupOutput")
    output.location = move.location + Vector((220, 0))
    link(geometry, output.inputs[0])
    obj.modifiers.new("Astrally local repair", "NODES").node_group = group


def verify(cfg, before, after, changes):
    protected = 0.0
    worst_strain = 0.0
    worst_step = 0.0
    previous = {}
    for frame, (row, samples, pose) in before.items():
        new, current, bones = after[frame]
        require(np.allclose(pose, bones, atol=1e-6, rtol=0), "Pose drift")
        require(set(new["self_hits"]) <= set(row["self_hits"]), "New self intersection")
        for name, old in row["garments"].items():
            result = new["garments"][name]
            for key in old:
                require(set(result[key]) <= set(old[key]), "Garment regression")
            if (name, frame) in changes:
                require(not result["inside"] and not result["intersections"], "Unresolved garment")
        for k, contact in row["contacts"].items():
            for key, values in contact.items():
                limit = np.abs(values) + 0.001
                require(np.all(np.abs(new["contacts"][k][key]) <= limit), "Contact regression")
        for k, joint in row["joints"].items():
            ratio = new["joints"][k]["ratio"]
            require(abs(1 - ratio) <= abs(1 - joint["ratio"]) + 1e-5, "Volume regression")
        if (cfg["body"], frame) in changes:
            if cfg.get("self_targets", {}).get(str(frame)):
                faces = samples[cfg["body"]][1]
                remaining = {int(v) for pair in new["self_hits"] for f in pair for v in faces[f]}
                for target in cfg["self_targets"][str(frame)]:
                    require(remaining.isdisjoint(target["vertices"]), "Self repair failed")
            for contact in new["contacts"].values():
                require(
                    max(contact["xy_mm"] + list(map(abs, contact["height_mm"])))
                    <= cfg["tolerance_mm"] + 0.001,
                    "Plant residual",
                )
            for k, joint in new["joints"].items():
                require(
                    joint["ratio"] >= cfg["joints"][int(k)]["min_ratio"] - 1e-5, "Volume residual"
                )
        for name, (p, faces, _) in samples.items():
            q, triangles, _ = current[name]
            require(np.array_equal(faces, triangles), "Topology changed")
            delta = q - p
            if name in previous:
                step = np.linalg.norm(delta - previous[name], axis=1).max() * 1000
                worst_step = max(worst_step, float(step))
                require(worst_step <= cfg.get("max_step_mm", np.inf), "Correction step too large")
            previous[name] = delta.copy()
            patch = changes.get((name, frame), {})
            if patch:
                ids = list(patch)
                require(
                    np.max(np.linalg.norm(delta[ids] - list(patch.values()), axis=1)) <= 1e-6,
                    "Correction did not evaluate",
                )
                touched = np.zeros(len(p), dtype=bool)
                touched[ids] = True
                local = faces[touched[faces].any(axis=1)]
                edges = np.roll(local, 1, axis=1)
                lengths = np.linalg.norm(p[local] - p[edges], axis=2)
                require(np.all(lengths > 1e-10), "Degenerate triangle in patch")
                strain = np.abs(np.linalg.norm(q[local] - q[edges], axis=2) / lengths - 1)
                worst_strain = max(worst_strain, float(strain.max(initial=0)))
                require(worst_strain <= cfg["max_edge_strain"], "Edge stretch exceeds budget")
                delta[ids] = 0
                a, b = normals(p, faces), normals(q, faces)
                changed = np.any(a != b, axis=1)
                require(np.all(np.sum(a[changed] * b[changed], axis=1) > 0), "Face flipped")
            protected = max(protected, float(np.linalg.norm(delta, axis=1).max() * 1000))
    require(protected <= 0.001, "Protected vertices moved")
    return protected, worst_strain, worst_step


def validate(cfg):
    start, end = cfg["start"], cfg["end"]
    require(
        type(cfg["apply"]) is bool and type(start) is type(end) is int and start <= end,
        "Invalid sample interval",
    )
    steps = cfg.get("substeps", 1)
    require(type(steps) is int and steps in (1, 2, 4, 8, 16), "Invalid substeps")
    if "max_step_mm" in cfg:
        require(0 < cfg["max_step_mm"] < np.inf, "Invalid correction step")
    require(0 < cfg["max_edge_strain"] < 1, "Invalid edge strain limit")
    for key in ("max_mm", "tolerance_mm", "clearance_mm"):
        require(0 < cfg[key] < float("inf"), key)

    def on_grid(t):
        return type(t) in (int, float) and start <= t <= end and (float(t) * steps).is_integer()

    require(all(on_grid(t) for t in cfg["protected"]), "Invalid protected frame")
    for patch in cfg["contacts"]:
        require(
            start <= patch["start"] < patch["end"] <= end + 1
            and on_grid(patch["start"])
            and (on_grid(patch["end"]) or patch["end"] == end + 1),
            "Invalid contact interval",
        )
    for joint in cfg["joints"]:
        require(0 < joint["min_ratio"] <= 1 and joint["reference_mm3"], "Invalid reference")
    for table in [cfg.get("self_targets", {}), *(j["reference_mm3"] for j in cfg["joints"])]:
        require(
            all(
                on_grid(float(t)) and str(int(float(t)) if float(t).is_integer() else float(t)) == t
                for t in table
            ),
            "Invalid target frame",
        )


def run(source, plan, out):
    cfg = json.loads(plan.read_text())
    validate(cfg)
    require(source.suffix == ".blend" and not out.exists(), "Use a .blend and a fresh output")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    require(cfg["sha256"] == digest, "Source hash mismatch")
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    require(
        not bpy.data.libraries and not bpy.app.autoexec_fail,
        "External libraries or blocked drivers",
    )
    for name in [cfg["body"], *cfg["garments"]]:
        obj = scene.objects[name]
        require(
            obj.type == "MESH"
            and all(
                m.type == "ARMATURE" and m.show_viewport and m.show_render for m in obj.modifiers
            ),
            "Use a fixed-topology armature cage",
        )
    if cfg["apply"]:
        require(
            not any(
                path.startswith("//")
                for path in bpy.utils.blend_paths(absolute=False, packed=False)
            ),
            "Pack relative dependencies before saving a copy",
        )
    original_frame = scene.frame_current, scene.frame_subframe
    before, changes = scan(cfg)
    report = dict(
        scope="sampled frames, active evaluated pose, listed meshes only",
        substeps=cfg.get("substeps", 1),
        untested_meshes=sorted(
            o.name
            for o in scene.objects
            if o.type == "MESH" and o.name not in [cfg["body"], *cfg["garments"]]
        ),
        rig=scene.objects[cfg["body"]].find_armature().name,
        actions=sorted(a.name for a in bpy.data.actions),
        source_sha256=digest,
        plan=cfg,
        blender=bpy.app.version_string,
        before={t: r[0] for t, r in before.items()},
        production_approved=False,
        status="no_edits" if cfg["apply"] else "audit",
    )
    out.mkdir()
    with TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp) / "candidate.blend"
        if changes:
            for name in sorted({n for n, t in changes}):
                install(
                    name,
                    [(t, d) for (n, t), d in changes.items() if n == name],
                    before,
                    report["substeps"],
                )
            scene.frame_set(original_frame[0], subframe=original_frame[1])
            bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True, relative_remap=False)
            bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
            after, _ = scan(dict(cfg, apply=False, self_targets={}))
            report.update(after={t: r[0] for t, r in after.items()}, status="blocked")
            try:
                report["protected_max_mm"], report["max_edge_strain"], report["max_step_mm"] = (
                    verify(cfg, before, after, changes)
                )
            except ValueError as exc:
                report["reason"] = str(exc)
                (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
                raise
            report.update(
                status="candidate",
                candidate_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                edits=[dict(mesh=n, frame=t, vertices=list(d)) for (n, t), d in changes.items()],
            )
        require(hashlib.sha256(source.read_bytes()).hexdigest() == digest, "Source changed")
        (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
        if changes:
            path.rename(out / path.name)


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[sys.argv.index("--") + 1 :]))
