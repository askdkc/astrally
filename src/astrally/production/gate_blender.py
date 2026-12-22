"""Read-only worker for packed 3D scenes. Invoked on a saved file with autoexec disabled."""

import hashlib
import json
import re
import sys
from pathlib import Path

import bpy
import numpy as np

from astrally.production import model_guard

PLACEHOLDER = re.compile(
    r"(?:^|[._ -])(placeholder|proxy|dummy|blockout|standin)(?:$|[._ -])", re.I
)


def vertices(obj):
    if obj.type != "MESH" or not obj.data.polygons:
        raise ValueError(f"{obj.name}: missing evaluated mesh")
    points = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", points)
    matrix = np.asarray(obj.matrix_world)
    return points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def flat(points):
    centered = points - points.mean(axis=0)
    eigen = np.linalg.eigvalsh(centered.T @ centered)
    return eigen[0] <= 1e-8 * eigen[-1]


def images(tree):
    return tree and any(
        getattr(node, "image", None) or images(getattr(node, "node_tree", None))
        for node in tree.nodes
    )


def check_rig(body, rig, hands):
    if rig.type != "ARMATURE" or not any(
        mod.type == "ARMATURE" and mod.object == rig and mod.show_render and mod.show_viewport
        for mod in body.modifiers
    ):
        raise ValueError(f"{body.name}: require a bound armature")
    deform = {b.name for b in rig.data.bones if b.use_deform}
    weighted = set()
    for vertex in body.data.vertices:
        groups = {body.vertex_groups[g.group].name for g in vertex.groups if g.weight > 0}
        if not groups & deform:
            raise ValueError(f"{body.name}: unweighted vertex")
        weighted.update(groups & deform)
    if len(weighted) < 2:
        raise ValueError("Missing skeletal deformation")
    shapes = body.data.shape_keys
    if not (shapes and len(shapes.key_blocks) > 1) and not any(
        re.search("jaw|eye|mouth|lip|brow", name, re.I) for name in weighted
    ):
        raise ValueError("Missing facial deformation controls")
    if hands:
        for digit in ("thumb", "index", "middle", "ring", "little|pinky"):
            bones = [rig.data.bones[n] for n in weighted if re.search(digit, n, re.I)]
            if not any(b.parent in bones for b in bones):
                raise ValueError(f"{body.name}: missing articulated {digit} chain")


def in_view(scene, graph, points):
    camera = scene.camera.evaluated_get(graph)
    projection = camera.calc_matrix_camera(
        graph, x=scene.render.resolution_x, y=scene.render.resolution_y
    )
    matrix = np.asarray(projection @ camera.matrix_world.normalized().inverted())
    clip = points @ matrix[:, :3].T + matrix[:, 3]
    return np.any((np.abs(clip[:, :3]) <= clip[:, 3:4]).all(axis=1))


def check_contact(row, objects, scale):
    def point(end):
        name, index = end
        if type(index) is not int or index < 0:
            raise ValueError("Expected an evaluated mesh vertex index")
        return vertices(objects[name])[index]

    if row["a"][0] == row["b"][0]:
        raise ValueError("Contact requires distinct surfaces")
    gap = np.linalg.norm(point(row["a"]) - point(row["b"])) * scale
    if not np.isfinite(gap) or gap > 0.005:
        raise ValueError(f"Broken physical contact: {gap} m")


def check_face_controls(body, controls):
    keys = body.data.shape_keys
    if not keys or not keys.use_relative:
        raise ValueError("Missing relative facial shape keys")
    seen = set()
    for name in controls.values():
        key = keys.key_blocks.get(name)
        if not key or key.mute or key == keys.reference_key:
            raise ValueError(f"Missing or disabled face control {name}")
        coords = np.empty(len(key.data) * 3, dtype=np.float32)
        relative = np.empty_like(coords)
        key.data.foreach_get("co", coords)
        key.relative_key.data.foreach_get("co", relative)
        delta = (coords - relative).reshape(-1, 3)
        if key.vertex_group:
            group = body.vertex_groups[key.vertex_group]
            weights = [
                next((g.weight for g in v.groups if g.group == group.index), 0)
                for v in body.data.vertices
            ]
            delta *= np.array(weights)[:, None]
        if not np.isfinite(delta).all() or np.count_nonzero(np.any(delta, axis=1)) < 2:
            raise ValueError(f"Empty or invalid face control {name}")
        digest = hashlib.sha256(delta.tobytes()).digest()
        if digest in seen:
            raise ValueError(f"Duplicate face control deformation {name}")
        seen.add(digest)


def check_skin(body, name):
    slot = body.material_slots.get(name)
    if (
        not slot
        or not slot.material.node_tree
        or not any(body.material_slots[p.material_index].name == name for p in body.data.polygons)
    ):
        raise ValueError(f"Missing assigned skin material {name}")
    output = slot.material.node_tree.get_output_node("CYCLES")
    if output:
        for link in output.inputs["Surface"].links:
            node = link.from_node
            if (
                node.type == "BSDF_PRINCIPLED"
                and not node.mute
                and not link.is_muted
                and node.subsurface_method in {"RANDOM_WALK", "RANDOM_WALK_SKIN"}
            ):
                weight = node.inputs["Subsurface Weight"]
                if not weight.is_linked and weight.default_value > 0:
                    return
    raise ValueError(f"{name}: require active Cycles Random Walk skin")


def inspect(job):
    scene = bpy.context.scene
    plan, stage = job["intent"], job["stage"]
    # Blender 5.3 links its own Grease Pencil brush library even in a fresh scene.
    brushes = Path(bpy.utils.resource_path("LOCAL")) / "datafiles/assets/brushes"
    if any(
        not Path(path).is_relative_to(brushes)
        for path in bpy.utils.blend_paths(absolute=True, packed=False)
    ):
        raise ValueError("Pack all external scene dependencies")
    if scene.sequence_editor and scene.sequence_editor.strips and scene.render.use_sequencer:
        raise ValueError("Sequencer substitution is not allowed")
    tree = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    if scene.render.use_compositing and tree and images(tree):
        raise ValueError("Prerendered compositor image in 3D production")
    for obj in scene.objects:
        if PLACEHOLDER.search(obj.name) or obj.get("placeholder"):
            raise ValueError(f"Placeholder object: {obj.name}")
        if any(m.show_render != m.show_viewport for m in obj.modifiers):
            raise ValueError(f"{obj.name}: different viewport and render modifiers")
    cast = plan["cast"]
    for actor, geometry in job.get("face_landmarks", {}).items():
        body = scene.objects[cast[actor]["body"]]
        scale = scene.unit_settings.scale_length * 1000
        if body.type != "MESH" or not np.allclose(body.scale, 1, rtol=0, atol=1e-6):
            raise ValueError(f"{actor}: apply body scale for millimeter face measurements")
        if geometry.get("skin_material"):
            check_skin(body, geometry["skin_material"])
        if geometry.get("controls"):
            check_face_controls(body, geometry["controls"])
        origin = np.asarray(geometry["origin_mm"])
        for name, index in geometry["vertices"].items():
            actual = np.asarray(body.data.vertices[index].co) * scale - origin
            expected = geometry["landmarks_mm"][name]
            if not np.allclose(actual, expected, rtol=0, atol=0.001):
                raise ValueError(f"{actor}: facial landmark differs from body vertex {name}")
    if stage >= 8:
        for actor in cast.values():
            check_rig(scene.objects[actor["body"]], scene.objects[actor["rig"]], actor["hands"])
    count = plan["frames"] if stage >= 9 else 1
    if stage >= 9 and (
        scene.frame_end - scene.frame_start + 1 != count
        or scene.render.fps / scene.render.fps_base != plan["fps"]
    ):
        raise ValueError("Scene clock differs from production")
    motion = set()
    deformation = set()
    on_screen = set()
    dynamics = set()
    first = {}
    camera_poses = set()
    contacts = set()
    required = {actor["body"] for actor in cast.values()}
    required.update(item["object"] for item in plan["model_bindings"].values())
    geometry = {}
    for tick in range(count):
        scene.frame_set(scene.frame_start + tick)
        graph = bpy.context.evaluated_depsgraph_get()
        visible = {
            o.name: o.evaluated_get(graph)
            for o in scene.objects
            if o.visible_get() and not o.hide_render and (o.type == "LIGHT" or o.visible_camera)
        }
        for obj in scene.objects:
            if (
                obj.type == "MESH"
                and not obj.hide_render
                and obj.visible_camera
                and obj.name not in visible
            ):
                raise ValueError(f"{obj.name}: render-only mesh needs inspection")
        solids = {}
        if stage == 10 and not scene.camera:
            raise ValueError("Missing active camera")
        for name, obj in visible.items():
            if obj.type != "MESH":
                continue
            points = vertices(obj)
            faces = model_guard.triangles(obj, points)
            surface = faces.reshape(-1, 3)
            if not flat(points) and not flat(surface):
                row = model_guard.measure(faces)
                if problem := model_guard.failure(row):
                    if name in required:
                        raise ValueError(f"{name}: {problem} at frame {scene.frame_current}")
                    continue
                solids[name] = row
                if stage == 10 and in_view(scene, graph, surface):
                    on_screen.add(name)
            elif any(
                slot.material and images(slot.material.node_tree) for slot in obj.material_slots
            ):
                raise ValueError(f"{name}: textured plane or flattened image in 3D production")
        if not solids:
            raise ValueError("Missing visible 3D geometry")
        if missing := required - solids.keys():
            raise ValueError(
                f"Missing visible 3D model at frame {scene.frame_current}: {sorted(missing)}"
            )
        # Retain the weakest measurement per protected mesh over the clock.
        # Cast-free legacy scenes still need actual volume on every frame.
        for label in sorted(required) or ["scene"]:
            owner = (
                label if required else min(solids, key=lambda k: min(model_guard.minima(solids[k])))
            )
            row = solids[owner]
            if label not in geometry or min(model_guard.minima(row)) < min(
                model_guard.minima(geometry[label])
            ):
                geometry[label] = dict(row, object=owner, frame=scene.frame_current, frames=tick)
            geometry[label]["frames"] += 1
        for name, actor in cast.items():
            body = actor["body"]
            if stage < 9:
                continue
            body_points = vertices(visible[body])
            span = np.linalg.norm(body_points - body_points[0], axis=1)
            if not np.allclose(first.setdefault((name, "body"), span), span, atol=1e-5):
                deformation.add(name)
            rig = scene.objects[actor["rig"]].evaluated_get(graph)
            pose = np.array([np.asarray(b.matrix) for b in rig.pose.bones if b.bone.use_deform])
            if not np.allclose(first.setdefault(name, pose), pose, atol=1e-5):
                motion.add(name)
            if actor["hair_dynamics"]:
                hair = vertices(visible[actor["hair"]])
                # Pair distances discard camera motion and rigid head travel.
                distances = np.linalg.norm(hair - hair[0], axis=1)
                if not np.allclose(
                    first.setdefault((name, "hair"), distances), distances, atol=1e-5
                ):
                    dynamics.add(name)
            row = job["contacts"][name][tick]
            if row is not None:
                if body not in (row["a"][0], row["b"][0]):
                    raise ValueError("Contact does not involve the named character")
                check_contact(row, visible, scene.unit_settings.scale_length)
                contacts.add(name)
        if stage == 10:
            camera = scene.camera.evaluated_get(graph)
            if camera.data.type != "PERSP" or camera.data.lens <= 0:
                raise ValueError("Expected a perspective camera with a physical lens")
            camera_poses.add(
                tuple(round(v, 6) for row in camera.matrix_world.normalized() for v in row)
            )
            if not any(o.type == "LIGHT" and o.data.energy > 0 for o in visible.values()):
                raise ValueError("Missing active production lighting")
    if stage >= 9:
        if contacts != cast.keys() or motion != cast.keys() or deformation != cast.keys():
            raise ValueError("Missing evaluated contact or articulated motion")
        if dynamics != {name for name, a in cast.items() if a["hair_dynamics"]}:
            raise ValueError("Required hair remains static")
    if stage == 10 and (not on_screen or not required.issubset(on_screen)):
        raise ValueError("Required 3D geometry is outside the camera frustum")
    if stage == 10 and plan["moving_camera"] and len(camera_poses) < 2:
        raise ValueError("Expected camera travel or rotation, not image scaling")
    return dict(
        model_geometry=geometry,
        frames=count,
        first_frame=scene.frame_start,
        contacts=sorted(contacts),
        dynamic_hair=sorted(dynamics),
        articulated=sorted(motion),
        camera_poses=len(camera_poses),
        on_screen=sorted(on_screen),
    )


request, output = sys.argv[sys.argv.index("--") + 1 :]
Path(output).write_text(json.dumps(inspect(json.loads(Path(request).read_bytes()))))
