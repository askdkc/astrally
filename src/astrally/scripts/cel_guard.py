"""Blender worker for an intentionally narrow, fail-closed raster-cel workflow.

Only packed stills on fixed-orientation rigid UV planes can enter. A successful worker
renders from that same open scene; external frame sequences are not evidence.
This cannot tell whether a still was already distorted before being imported.
"""

import hashlib
import json
import struct
import sys
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite, sqrt
from pathlib import Path

VERSION = "astrally.cel-guard/1"
SHADERS = {
    "TEX_IMAGE",
    "EMISSION",
    "BSDF_TRANSPARENT",
    "MIX_SHADER",
    "OUTPUT_MATERIAL",
    "UVMAP",
    "TEX_COORD",
}
OBJECT_KINDS = {"MESH", "CAMERA", "LIGHT", "EMPTY"}
# Chord length of unit normals; 1e-4 is about 0.006 degrees.
NORMAL_TOLERANCE_SQUARED = 1e-8


@dataclass(frozen=True)
class Request:
    source: Path
    output: Path
    first: int
    end: int
    size: tuple[int, int]
    fps: Fraction
    mode: str
    backend: str


def request_values(raw):
    """Validate the runner request before reading Blender data or emitting files."""
    if not isinstance(raw, dict) or raw.keys() != Request.__dataclass_fields__.keys():
        raise ValueError("Invalid cel guard request fields")
    if any(type(raw[key]) is not str for key in ("source", "output", "fps")):
        raise ValueError("Expected a .blend file, empty output directory and exact fps")
    source, output = (Path(raw[key]) for key in ("source", "output"))
    first, end, size = (raw[key] for key in ("first", "end", "size"))
    if source.suffix.lower() != ".blend" or not source.is_absolute() or not source.is_file():
        raise ValueError("Expected an absolute saved Blender project")
    if (
        not output.is_absolute()
        or not output.is_dir()
        or output.is_symlink()
        or any(output.iterdir())
    ):
        raise ValueError("Expected an absolute empty cel guard output directory")
    if type(first) is not int or type(end) is not int or not 1 <= first <= end < first + 10000:
        raise ValueError("Invalid cel guard frame span")
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(type(x) is not int or not 1 <= x <= 16384 for x in size)
    ):
        raise ValueError("Invalid cel guard render dimensions")
    if len(raw["fps"]) > 24:
        raise ValueError("Invalid cel guard frame rate")
    try:
        fps = Fraction(raw["fps"])
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("Invalid cel guard frame rate") from exc
    if not 1 <= fps <= 240:
        raise ValueError("Invalid cel guard frame rate")
    if raw["mode"] not in ("audit", "render") or raw["backend"] not in ("cpu", "metal"):
        raise ValueError("Unknown cel guard mode or backend")
    return Request(
        source.resolve(),
        output.resolve(),
        first,
        end,
        tuple(size),
        fps,
        raw["mode"],
        raw["backend"],
    )


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def minus(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def world_plane_normal(local_uv_normal, columns, scale):
    """Apply evaluated proper rotation to the signed UV plane normal."""
    return tuple(dot(row, local_uv_normal) / scale for row in zip(*columns, strict=True))


def check_orientation(references, key, normal, message):
    change = minus(normal, references.setdefault(key, normal))
    if dot(change, change) > NORMAL_TOLERANCE_SQUARED:
        raise ValueError(message)


def uniform_scale(columns):
    """Accept only a finite, proper rotation with constant isotropic scale."""
    if not all(isfinite(x) for col in columns for x in col):
        raise ValueError("Non-finite transform")
    a, b, c = columns
    sx = dot(a, a)
    tolerance = sx * 1e-5
    if not sx >= 1e-14 or any(
        abs(dot(x, y) - target) > tolerance
        for x, y, target in ((a, b, 0), (a, c, 0), (b, c, 0), (b, b, sx), (c, c, sx))
    ):
        raise ValueError("Transform stretches, shears, or collapses a raster layer")
    if dot(cross(a, b), c) <= 0:
        raise ValueError("Transform reflects a raster layer")
    return sqrt(sx)


def affine_texels(points):
    """Validate the affine texel plane and return its signed local unit normal."""
    if not points or not all(isfinite(v) for uv, xyz in points for v in (*uv, *xyz)):
        raise ValueError("Missing or non-finite texels")
    (u0, v0), p0 = points[0]
    base = max(points, key=lambda row: (row[0][0] - u0) ** 2 + (row[0][1] - v0) ** 2)
    (u1, v1), p1 = base
    a, b = u1 - u0, v1 - v0

    def area(point):
        u, v = point[0]
        return a * (v - v0) - b * (u - u0)

    second = max(points, key=lambda row: abs(area(row)))
    (u2, v2), p2 = second
    c, d = u2 - u0, v2 - v0
    det = area(second)
    if abs(det) < 1e-8:
        raise ValueError("Degenerate cel UV mapping")
    e, f = minus(p1, p0), minus(p2, p0)
    u_axis = tuple((x * d - y * b) / det for x, y in zip(e, f, strict=True))
    v_axis = tuple((y * a - x * c) / det for x, y in zip(e, f, strict=True))
    u2 = dot(u_axis, u_axis)
    if (
        u2 <= 1e-14
        or abs(dot(v_axis, v_axis) - u2) > u2 * 5e-4
        or abs(dot(u_axis, v_axis)) > u2 * 5e-4
    ):
        raise ValueError("Cel UV mapping stretches or shears the raster")
    for (u, v), xyz in points:
        predicted = tuple(
            x + (u - u0) * y + (v - v0) * z for x, y, z in zip(p0, u_axis, v_axis, strict=True)
        )
        error = minus(predicted, xyz)
        if dot(error, error) > u2 * 0.02**2:
            raise ValueError("Non-affine cel surface changes the artwork")
    normal = cross(u_axis, v_axis)
    norm = sqrt(dot(normal, normal))
    return tuple(x / norm for x in normal)


def cel_material(material):
    """Return the one immutable packed image supported by a static cel shader."""
    tree = material.node_tree if material and material.use_nodes else None
    name = material.name if material else "(none)"
    if (
        not tree
        or material.animation_data
        or tree.animation_data
        or any(n.type not in SHADERS for n in tree.nodes)
    ):
        raise ValueError(f"Unsupported or animated cel shader/mapping on {name}")
    textures = [n for n in tree.nodes if n.type == "TEX_IMAGE"]
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
    if len(textures) != 1 or len(outputs) != 1 or not outputs[0].inputs["Surface"].is_linked:
        raise ValueError(f"Expected one raster and surface on {name}")
    output = outputs[0]
    if any(s.is_linked for s in output.inputs if s.name != "Surface"):
        raise ValueError(f"Displacement or volume is not an auditable cel on {name}")
    texture = textures[0]
    if texture.projection != "FLAT":
        raise ValueError(f"Non-planar texture projection on {name}")
    for link in texture.inputs["Vector"].links:
        if link.from_node.type not in {"UVMAP", "TEX_COORD"} or link.from_socket.name != "UV":
            raise ValueError(f"Expected static cel UVs on {name}")
    image = texture.image
    if (
        not image
        or image.source != "FILE"
        or not image.packed_file
        or getattr(image, "animation_data", None)
        or not all(image.size)
    ):
        raise ValueError(f"Expected one packed still image, not a sequence, on {name}")
    return image


def check_object(obj):
    """Reject Blender geometry/instance features outside registered raster layers."""
    if obj.type not in OBJECT_KINDS or obj.instance_type != "NONE":
        raise ValueError(f"Unsupported cel object or instance {obj.name}")
    if obj.type != "MESH":
        return
    if obj.modifiers or obj.data.shape_keys:
        raise ValueError(f"Modifiers or shape keys deform raster layer {obj.name}")
    if getattr(obj.data, "animation_data", None) or len(obj.data.uv_layers) != 1:
        raise ValueError(f"Expected one static cel UV layer on {obj.name}")
    if obj.animation_data and any(
        not f.driver.is_simple_expression for f in obj.animation_data.drivers
    ):
        raise ValueError(f"Unsupported cel driver on {obj.name}")
    if len(obj.material_slots) != 1 or any(p.material_index for p in obj.data.polygons):
        raise ValueError(f"Expected one fixed raster material on {obj.name}")
    image = cel_material(obj.material_slots[0].material)
    width, height = image.size[:]
    layers = obj.data.uv_layers.active
    uv_nodes = [
        node for node in obj.material_slots[0].material.node_tree.nodes if node.type == "UVMAP"
    ]
    if any(node.uv_map not in ("", layers.name) for node in uv_nodes):
        raise ValueError(f"Unexpected UV map on {obj.name}")
    points = []
    for loop, row in zip(obj.data.loops, layers.uv, strict=True):
        u, v = row.vector
        if not (-1e-6 <= u <= 1 + 1e-6 and -1e-6 <= v <= 1 + 1e-6):
            raise ValueError(f"Cel UVs leave the packed raster on {obj.name}")
        points.append(((u * width, v * height), tuple(obj.data.vertices[loop.vertex_index].co)))
    try:
        normal = affine_texels(points)
    except ValueError as exc:
        raise ValueError(f"{exc}: {obj.name}") from exc
    return image, normal


def signature(mesh):
    """Compare evaluated topology, vertex coordinates and the only accepted UV map."""
    h = hashlib.sha256()
    for v in mesh.vertices:
        h.update(struct.pack("<3f", *v.co))
    for loop, row in zip(mesh.loops, mesh.uv_layers.active.uv, strict=True):
        h.update(struct.pack("<I2f", loop.vertex_index, *row.vector))
    for polygon in mesh.polygons:
        h.update(
            struct.pack("<III", polygon.loop_start, polygon.loop_total, polygon.material_index)
        )
    return h.digest()


def file_digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def audited_cels(scene, bpy, req):
    """Establish the exact render path before inspecting each evaluated exposure."""
    compositor = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    sequence = scene.sequence_editor
    strips = getattr(sequence, "strips", getattr(sequence, "sequences", ()))
    if compositor or strips or scene.animation_data or bpy.data.libraries:
        raise ValueError(
            "Cel guard rejects compositor, sequencer, scene animation and linked libraries"
        )
    r = scene.render
    if r.use_motion_blur or r.use_border or r.use_multiview or r.pixel_aspect_x != r.pixel_aspect_y:
        raise ValueError(
            "Cel guard rejects motion blur, render borders, multiview and nonsquare pixels"
        )
    if getattr(r, "use_freestyle", False) or any(
        layer.material_override for layer in scene.view_layers
    ):
        raise ValueError("Cel guard rejects view-layer material overrides and freestyle")
    if (
        req.first < scene.frame_start
        or req.end > scene.frame_end
        or abs(float(req.fps) - r.fps / r.fps_base) > float(req.fps) * 1e-6
    ):
        raise ValueError("Cel guard request does not match the saved scene frame span or fps")
    if not scene.camera or scene.camera.data.type not in ("PERSP", "ORTHO"):
        raise ValueError("Expected perspective or orthographic projection in cel workflow")
    if scene.world and (
        scene.world.animation_data
        or scene.world.node_tree
        and (
            scene.world.node_tree.animation_data
            or any(
                n.type not in {"BACKGROUND", "OUTPUT_WORLD"} for n in scene.world.node_tree.nodes
            )
        )
    ):
        raise ValueError("Unsupported animated or textured cel world")
    records = {}
    packed_digests = {}
    for obj in scene.objects:
        layer = check_object(obj)
        if (
            obj.type == "LIGHT"
            and obj.data.node_tree
            and any(n.type not in {"EMISSION", "OUTPUT_LIGHT"} for n in obj.data.node_tree.nodes)
        ):
            raise ValueError(f"Textured light nodes are not auditable: {obj.name}")
        if layer:
            image, normal = layer
            if image.name not in packed_digests:
                if len(image.packed_files) != 1:
                    raise ValueError(f"Expected one packed raster payload: {image.name}")
                packed_digests[image.name] = hashlib.sha256(image.packed_file.data).digest()
            records[obj.name] = (
                signature(obj.data),
                obj.material_slots[0].material.name,
                image.name,
                normal,
                packed_digests[image.name],
            )
    if not records:
        raise ValueError("No auditable raster layers in the cel scene")
    return records


def audit(scene, bpy, req):
    records = audited_cels(scene, bpy, req)
    scales, layer_normals, raster_normals = {}, {}, {}
    frames = list(range(req.first, req.end + 1))
    # Partial requests must not redefine the approved scene's orientation baseline.
    baseline_frames = [scene.frame_start] if scene.frame_start < req.first else []
    for frame in [*baseline_frames, *frames]:
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        if not scene.camera or scene.camera.data.type not in ("PERSP", "ORTHO"):
            raise ValueError(f"Unsupported camera projection at cel frame {frame}")
        if any(instance.is_instance for instance in graph.object_instances):
            raise ValueError(f"Unsupported generated instance at cel frame {frame}")
        visible = 0
        for name, (geometry, material, image, uv_normal, raster_digest) in records.items():
            obj = scene.objects[name].evaluated_get(graph)
            if obj.animation_data and any(
                not f.driver.is_valid for f in obj.animation_data.drivers
            ):
                raise ValueError(f"Unevaluated cel driver: {name} frame {frame}")
            slots = obj.material_slots
            if (
                signature(obj.data) != geometry
                or len(slots) != 1
                or not slots[0].material
                or slots[0].material.name != material
                or cel_material(slots[0].material).name != image
            ):
                raise ValueError(
                    f"Evaluated cel geometry, UVs or material changed: {name} frame {frame}"
                )
            matrix = obj.matrix_world
            if not all(isfinite(x) for x in matrix.translation):
                raise ValueError(f"Non-finite cel placement: {name} frame {frame}")
            columns = tuple(tuple(c) for c in matrix.to_3x3().col)
            try:
                scale = uniform_scale(columns)
            except ValueError as exc:
                raise ValueError(f"{exc}: {name} frame {frame}") from exc
            if abs(scale - scales.setdefault(name, scale)) > scale * 1e-5:
                raise ValueError(f"Animated raster scale: {name} frame {frame}")
            normal = world_plane_normal(uv_normal, columns, scale)
            check_orientation(
                layer_normals, name, normal, f"Out-of-plane raster rotation: {name} frame {frame}"
            )
            check_orientation(
                raster_normals,
                raster_digest,
                normal,
                f"Packed raster reused at incompatible face orientation: {name} frame {frame}",
            )
            visible += not obj.hide_render
        if not visible and frame >= req.first:
            raise ValueError(f"No visible guarded cels at frame {frame}")
    return frames


def render_frames(scene, bpy, req, frames):
    """Capture only the fully audited editable scene, without other output routes."""
    r = scene.render
    r.engine = "CYCLES"
    if req.backend == "metal":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "METAL"
        prefs.refresh_devices()
        for device in prefs.devices:
            device.use = device.type == "METAL"
        devices = [d.name for d in prefs.devices if d.use]
        if not devices:
            raise RuntimeError("Metal GPU was not available")
        scene.cycles.device = "GPU"
        print("CEL_GUARD_METAL", devices, flush=True)
    else:
        scene.cycles.device = "CPU"
    r.resolution_x, r.resolution_y = req.size
    r.resolution_percentage = 100
    r.use_compositing = r.use_sequencer = r.use_stamp = False
    r.image_settings.file_format = "PNG"
    clock = []
    for frame in frames:
        scene.frame_set(frame)
        name = f"{frame:06}.png"
        dest = req.output / name
        r.filepath = str(dest)
        if bpy.ops.render.render(write_still=True) != {"FINISHED"} or not dest.is_file():
            raise RuntimeError(f"Cel frame {frame} did not render")
        if scene.frame_current != frame:
            raise RuntimeError("Cel render changed the frame clock")
        with dest.open("rb") as image:
            header = image.read(24)
        if (
            header[:16] != bytes.fromhex("89504e470d0a1a0a0000000d49484452")
            or struct.unpack(">II", header[16:24]) != req.size
        ):
            raise RuntimeError(f"Wrong cel render format or dimensions at frame {frame}")
        clock.append(dict(frame=frame, path=name, sha256=file_digest(dest)))
    return clock


def run(req, bpy):
    if Path(bpy.data.filepath).resolve() != req.source:
        raise ValueError("Opened Blender file does not match the cel guard request")
    worker = Path(__file__).resolve()
    initial_worker = file_digest(worker)
    initial = file_digest(req.source)
    scene = bpy.context.scene
    audited = audit(scene, bpy, req)
    frames = render_frames(scene, bpy, req, audited) if req.mode == "render" else []
    if file_digest(req.source) != initial or file_digest(worker) != initial_worker:
        raise ValueError("Saved Blender source or worker changed during the cel guard")
    return dict(
        version=VERSION,
        source_sha256=initial,
        worker_sha256=initial_worker,
        first=req.first,
        end=req.end,
        size=req.size,
        fps=str(req.fps),
        backend=req.backend,
        frames=frames,
        audited_keyframes=audited,
    )


def main():
    import bpy

    (request,) = sys.argv[sys.argv.index("--") + 1 :]
    req = request_values(json.loads(Path(request).read_text()))
    receipt = run(req, bpy)
    with (req.output / "cel-guard.json").open("x") as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
