"""Bake guide displacement into a portable shape-key mesh sampled by both curve layers."""

import json

import bpy
import numpy as np

from astrally.surface.groom_ir import follow_segments, guide_offsets, strand_edges


def animated_offsets(scene, offsets):
    mesh = bpy.data.meshes.new("Guide displacement in metres")
    mesh.vertices.add(offsets.shape[1] * offsets.shape[2])
    mesh.update()
    carrier = bpy.data.objects.new(mesh.name, mesh)
    scene.collection.objects.link(carrier)
    carrier.hide_render = True
    carrier.hide_set(True)
    carrier.shape_key_add(name="Rest", from_mix=False)
    for frame, sample in enumerate(offsets[1:], 2):
        key = carrier.shape_key_add(name=f"Guide delta {frame:03d}", from_mix=False)
        key.data.foreach_set("co", sample.ravel())
        for time in (frame - 1, frame, frame + 1):
            key.value = float(frame == time)
            key.keyframe_insert(data_path="value", frame=time)
    linear_keys(mesh.shape_keys.animation_data.action)
    return carrier


def linear_keys(action):
    for layer in action.layers:
        for strip in layer.strips:
            for channelbag in strip.channelbags:
                for curve in channelbag.fcurves:
                    for point in curve.keyframe_points:
                        point.interpolation = "LINEAR"


def segment_offsets(tree, node, source, displacement):
    """Rebuild child offsets from edge changes, restarting the sum at every root."""
    link = tree.links.new

    def attr(name, kind, x, y):
        field = node("GeometryNodeInputNamedAttribute", x, y)
        field.data_type = kind
        field.inputs["Name"].default_value = name
        return field.outputs["Attribute"]

    def vector(op, left, right, x, y):
        math = node("ShaderNodeVectorMath", x, y)
        math.operation = op
        link(left, math.inputs[0])
        if right is not None:
            link(right, math.inputs["Scale"] if op == "SCALE" else math.inputs[1])
        return math.outputs["Value" if op == "LENGTH" else "Vector"]

    previous = node("GeometryNodeSampleIndex", -400, -180)
    previous.data_type = "FLOAT_VECTOR"
    previous.domain = "POINT"
    link(source.outputs["Geometry"], previous.inputs["Geometry"])
    link(node("GeometryNodeInputPosition", -700, -450).outputs[0], previous.inputs["Value"])
    link(attr("previous_guide_point", "INT", -700, -620), previous.inputs["Index"])
    delta = vector("SUBTRACT", displacement, previous.outputs["Value"], -170, 80)
    change = vector("SCALE", delta, attr("edge_ratio", "FLOAT", -170, -150), 50, 80)
    edge = attr("rest_edge", "FLOAT_VECTOR", 50, -240)
    moved = vector("ADD", edge, change, 270, 80)
    ratio = node("ShaderNodeMath", 690, 80)
    ratio.operation = "DIVIDE"
    link(vector("LENGTH", edge, None, 480, 80), ratio.inputs[0])
    link(vector("LENGTH", moved, None, 480, -130), ratio.inputs[1])
    correction = node("ShaderNodeMath", 900, 80)
    correction.operation = "SUBTRACT"
    link(ratio.outputs[0], correction.inputs[0])
    correction.inputs[1].default_value = 1.0
    adjust = vector("SCALE", moved, correction.outputs[0], 1110, 80)
    accumulate = node("GeometryNodeAccumulateField", 1530, 80)
    accumulate.data_type = "FLOAT_VECTOR"
    accumulate.domain = "POINT"
    link(vector("ADD", change, adjust, 1320, 80), accumulate.inputs["Value"])
    link(attr("astrally_id_bits", "INT", 1320, -150), accumulate.inputs["Group ID"])
    return accumulate.outputs["Leading"]


def transfer_group(carrier, preserve=False):
    tree = bpy.data.node_groups.new("Follow guide displacement", "GeometryNodeTree")
    for side in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=side, socket_type="NodeSocketGeometry")

    def node(kind, x, y):
        item = tree.nodes.new(kind)
        item.location = (x, y)
        return item

    source = node("GeometryNodeObjectInfo", -700, 200)
    source.inputs["Object"].default_value = carrier
    index = node("GeometryNodeInputNamedAttribute", -700, -200)
    index.data_type = "INT"
    index.inputs["Name"].default_value = "guide_point"
    sample = node("GeometryNodeSampleIndex", -400, 140)
    sample.data_type = "FLOAT_VECTOR"
    sample.domain = "POINT"
    apply = node("GeometryNodeSetPosition", -100, 300)
    link = tree.links.new
    link(source.outputs["Geometry"], sample.inputs["Geometry"])
    link(node("GeometryNodeInputPosition", -700, -80).outputs[0], sample.inputs["Value"])
    link(index.outputs["Attribute"], sample.inputs["Index"])
    link(node("NodeGroupInput", -400, 350).outputs[0], apply.inputs["Geometry"])
    offset = sample.outputs["Value"]
    if preserve:
        offset = segment_offsets(tree, node, source, offset)
        apply.location.x = 1750
    link(offset, apply.inputs["Offset"])
    link(apply.outputs[0], node("NodeGroupOutput", apply.location.x + 250, 300).inputs[0])
    return tree


def bind(scene, packet, selected, options):
    control = options["motion"]
    offsets = guide_offsets(packet, options["sha256"], control)
    scene.frame_start, scene.frame_end = 1, len(offsets)
    scene.render.fps = control["fps"]
    scene["motion_sha256"] = control["offsets_sha256"]
    if "head_translation_m" in control:
        head = bpy.data.objects.new("Groom head translation", None)
        scene.collection.objects.link(head)
        for name in ("Style guides — locked roots", "Simulation guides", "Render strands"):
            scene.objects[name].parent = head
        for frame, position in enumerate(control["head_translation_m"], 1):
            head.location = position
            head.keyframe_insert(data_path="location", frame=frame)
        linear_keys(head.animation_data.action)
    carrier = animated_offsets(scene, offsets)
    group = transfer_group(carrier)
    guides, points = packet.sim_guides.shape[:2]
    indices = np.arange(guides * points, dtype=np.int32).reshape(guides, points)
    for key, parents in (
        ("Simulation guides", np.arange(guides)),
        ("Render strands", packet.render_parent[selected]),
    ):
        obj = scene.objects[key]
        obj.hide_viewport = False
        obj.hide_set(key == "Simulation guides")
        attr = obj.data.attributes.new("guide_point", "INT", "POINT")
        attr.data.foreach_set("value", indices[parents].ravel())
        if key == "Render strands" and control.get("strand_transfer") == "preserve-segments":
            edge, ratio = strand_edges(packet, selected)
            for name, kind, field, data in (
                (
                    "previous_guide_point",
                    "INT",
                    "value",
                    indices[parents][:, np.maximum(0, np.arange(points) - 1)],
                ),
                ("rest_edge", "FLOAT_VECTOR", "vector", np.pad(edge, ((0, 0), (1, 0), (0, 0)))),
                ("edge_ratio", "FLOAT", "value", np.pad(ratio, ((0, 0), (1, 0)))),
            ):
                attr = obj.data.attributes.new(name, kind, "POINT")
                attr.data.foreach_set(field, data.ravel())
            group = transfer_group(carrier, preserve=True)
        obj.modifiers.new(group.name, "NODES").node_group = group
    scene.frame_set(1)
    return offsets


def check(dest, packet, selected, offsets, control):
    """Check evaluated native curve positions independently of Blender's guide index field."""
    scene = bpy.context.scene
    if (
        scene.frame_start != 1
        or scene.frame_end != len(offsets)
        or scene.render.fps / scene.render.fps_base != control["fps"]
        or scene["motion_sha256"] != control["offsets_sha256"]
    ):
        raise ValueError("changed motion timing or cache after reopen")
    track = control.get("head_translation_m")
    points = packet.strands.shape[1]
    values = np.empty((len(selected), points, 3), np.float32)
    samples = []
    for frame in range(1, len(offsets) + 1):
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        obj = scene.objects["Render strands"].evaluated_get(graph)
        expected_matrix = np.eye(4)
        if track is not None:
            expected_matrix[:3, 3] = track[frame - 1]
        transform_error = float(np.abs(np.array(obj.matrix_world) - expected_matrix).max())
        if not transform_error <= 1e-7:
            raise ValueError(f"lost head transform at frame {frame}")
        obj.data.position_data.foreach_get("vector", values.ravel())
        error = root_error = 0.0
        for i in range(0, len(selected), 4096):
            ids = selected[i : i + 4096]
            base = packet.strands[ids, :, :3]
            if control.get("strand_transfer") == "preserve-segments":
                expected = follow_segments(packet, ids, offsets[frame - 1])
            else:
                expected = base + offsets[frame - 1, packet.render_parent[ids]]
            actual = values[i : i + len(ids)]
            error = max(error, float(abs(actual - expected).max()))
            root_error = max(root_error, float(abs(actual[:, :2] - base[:, :2]).max()))
            if not np.isfinite(actual).all() or error > 1e-6 or root_error > 1e-7:
                raise ValueError(f"lost guide motion at frame {frame}, position error {error}")
        samples.append(
            dict(
                frame=frame,
                max_axis_error_m=error,
                max_root_axis_error_m=root_error,
                head_transform_error=transform_error,
            )
        )
    report = dict(
        cache_sha256=scene["motion_sha256"],
        frames=scene.frame_end,
        fps=scene.render.fps,
        inspected=samples,
        strands=len(selected),
        guide_cache_bytes=offsets.nbytes,
    )
    (dest / "motion-check.json").write_text(json.dumps(report, indent=2) + "\n")
