"""Read-only measurements shared between staging and the texture worker."""

import hashlib

import numpy as np


def _array(collection, key, dtype, width=1):
    values = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(key, values)
    return values if width == 1 else values.reshape(-1, width)


def layout(mesh, name, slot=None):
    """Pin the cage's face/loop correspondence, slot assignments and named UVs."""
    layer = mesh.uv_layers.get(name)
    if layer is None:
        raise ValueError(f"{mesh.name}: missing UV map {name}")
    coords = _array(layer.data, "uv", np.float32, 2)
    starts = _array(mesh.polygons, "loop_start", np.int32)
    slots = _array(mesh.polygons, "material_index", np.int32)
    vertices = _array(mesh.loops, "vertex_index", np.int32)
    digest = hashlib.sha256(name.encode())
    for values in (starts, slots, vertices, coords):
        digest.update(len(values).to_bytes(8, "little"))
        digest.update(values.tobytes())
    mesh.calc_loop_triangles()
    loops = _array(mesh.loop_triangles, "loops", np.int32, 3)
    if slot is not None:
        faces = _array(mesh.loop_triangles, "polygon_index", np.int32)
        loops = loops[slots[faces] == slot]
    if not len(loops):
        raise ValueError(f"{mesh.name}: no triangles for UV map {name} and slot {slot}")
    a, b, c = coords[loops].astype(np.float64).transpose(1, 0, 2)
    u, v = b - a, c - a
    area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    valid = np.isfinite(area) & (np.abs(area) > 1e-12)
    return dict(layout_sha256=digest.hexdigest(), triangles=len(loops), valid_uv=int(valid.sum()))


def _upstream(socket):
    pending = [link.from_node for link in socket.links]
    seen = set()
    while pending:
        node = pending.pop()
        if node not in seen and not node.mute:
            seen.add(node)
            pending.extend(link.from_node for pin in node.inputs for link in pin.links)
    return seen


def packed_maps(obj, slot, uv, digest):
    """Only count maps attached to the saved Astrally stack for this UV revision."""
    label = f"{obj.name} slot {slot}"
    if slot >= len(obj.material_slots) or not (mat := obj.material_slots[slot].material):
        raise ValueError(f"{label}: missing PBR material")
    if not mat.node_tree or mat.get("astrally_layout_sha256") != digest:
        raise ValueError(f"{label}: missing or stale layout, reapply surface texture")
    tree = mat.node_tree
    output = tree.get_output_node("ALL")
    stack = tree.nodes["Astrally optical stack"]
    if not output or stack not in _upstream(output.inputs["Surface"]):
        raise ValueError(f"{label}: disconnected material stack")
    nodes = stack.node_tree.nodes
    substrate = nodes["Surface substrate"]
    pinned = nodes["Pinned texture UV"]
    if pinned.uv_map != uv or substrate not in _upstream(nodes["Optical layers"].inputs[0]):
        raise ValueError(f"{label}: changed UV or disconnected substrate")
    sockets = dict(
        base_color="Base Color", metallic="Metallic", roughness="Roughness", normal="Normal"
    )
    channels = {}
    for node in nodes:
        if node.type != "TEX_IMAGE":
            continue
        if not node.name.startswith("Astrally map: "):
            raise ValueError(f"{label}: untracked texture {node.name}")
        kind = node.name.removeprefix("Astrally map: ")
        image = node.image
        if not image or not image.packed_file or pinned not in _upstream(node.inputs["Vector"]):
            raise ValueError(f"{label}: unpacked or unbound {kind}")
        sha = hashlib.sha256(image.packed_file.data).hexdigest()
        intent = "sRGB" if kind == "base_color" else "Non-Color"
        if (
            image.get("astrally_sha256") != sha
            or node.get("astrally_sha256") != sha
            or image.colorspace_settings.name != intent
        ):
            raise ValueError(f"{label}: changed {kind} image or color space")
        if kind in sockets and node not in _upstream(substrate.inputs[sockets[kind]]):
            raise ValueError(f"{label}: disconnected {kind}")
        channels[kind] = dict(sha256=sha, texels=image.size[0] * image.size[1])
    return channels


def measure(obj, evaluated, spec):
    mesh = obj.data
    uv = spec["uv"]
    cage = layout(mesh, uv)
    if cage["valid_uv"] != cage["triangles"]:
        raise ValueError(f"{obj.name}: collapsed or nonfinite UVs on editable mesh")
    row = layout(evaluated.data, uv)
    slots = sorted({face.material_index for face in mesh.polygons})
    maps = {}
    if spec["max_texels"] is not None:
        if set(slots) != {p.material_index for p in evaluated.data.polygons}:
            raise ValueError(f"{obj.name}: evaluated material slots differ from editable mesh")
        for slot in slots:
            maps[str(slot)] = packed_maps(obj, slot, uv, cage["layout_sha256"])
    return dict(
        **row,
        uv=uv,
        faces=len(mesh.polygons),
        quads=sum(p.loop_total == 4 for p in mesh.polygons),
        cage_sha256=cage["layout_sha256"],
        slots=slots,
        maps=maps,
    )
