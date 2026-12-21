"""Blender worker for an intentionally narrow, fail-closed raster-cel workflow.

Only packed stills on fixed-orientation rigid UV planes can enter. A successful worker
renders from that same open scene; external frame sequences are not evidence.
This cannot tell whether a still was already distorted before being imported.
"""

import hashlib
import json
import runpy
import struct
import sys
from dataclasses import dataclass
from fractions import Fraction
from functools import cache, lru_cache
from itertools import combinations
from math import isfinite, sqrt
from pathlib import Path

import numpy as np

# Blender runs this worker by absolute filename without importing the host package.
_POLICY = runpy.run_path(str(Path(__file__).with_name("cel_law.py")))
VERSION = "astrally.cel-guard/3"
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
# At delivery resolution, allow only subpixel registration noise between copies.
REGISTRATION_PX = 0.25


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


def _pixels(image):
    """Read a packed image in Blender's bottom-up texel order."""
    w, h = image.size
    pixels = np.empty((h, w, 4), dtype=np.float32)
    if len(image.pixels) != pixels.size:
        raise ValueError(f"Cannot inspect cel RGBA: {image.name}")
    image.pixels.foreach_get(pixels.ravel())
    if image.alpha_mode == "PREMUL":
        alpha = pixels[:, :, 3:]
        np.divide(pixels[:, :, :3], alpha, out=pixels[:, :, :3], where=alpha > 0)
    np.clip(pixels, 0, 1, out=pixels)
    pixels *= 255
    return np.rint(pixels, out=pixels).astype(np.uint8)


def _crop_offsets(base, patch):
    """Locate a cropped cutout using distinctive RGB runs for registration."""
    h, w = patch.shape[:2]
    if w < 8 or h < 2:
        return
    # A change of canvas must not make a copied strip independent artwork.
    # Use exact anchors only for registration, never as evidence on their own.
    y, x = np.nonzero(patch[:: max(1, h // 32), : w - 7 : max(1, w // 32), 3] >= 64)
    x, y = x * max(1, w // 32), y * max(1, h // 32)
    runs = patch[y[:, None], x[:, None] + np.arange(8)]
    score = np.ptp(runs[:, :, :3], axis=1).max(axis=1)
    score[runs[:, :, 3].min(axis=1) < 64] = 0
    if not np.any(score >= 12):
        return
    raw = base[:, :, :3].tobytes()
    seen = set()
    for i in score.argsort()[::-1][:4]:
        if score[i] < 12:
            break
        start = raw.find(runs[i, :, :3].tobytes())
        if start < 0 or start % 3:
            continue
        row, col = divmod(start // 3, base.shape[1])
        dx, dy = col - int(x[i]), row - int(y[i])
        if (dx, dy) not in seen and 0 <= dx <= base.shape[1] - w and 0 <= dy <= base.shape[0] - h:
            seen.add((dx, dy))
            yield dx, dy


def copied_texels(base, patch):
    """Return registered source points only for a textured, mostly copied visible patch.

    Compare straight RGB, not file hashes. Alpha masking and PNG re-encoding can
    change both the hash and the low bits of RGB at feathered edges. A clean
    plate with the moving subject removed must fail the copy test.
    """
    h, w = patch.shape[:2]
    if h > base.shape[0] or w > base.shape[1]:
        return None
    same = (h, w) == base.shape[:2]
    if same and np.array_equal(base[:, :, 3], patch[:, :, 3]) and np.any(patch[:, :, 3] < 64):
        return None  # Distinct instances of a transparent sprite can share a matte.
    # Opaque copies can still be masked by the plane boundary or cropped UVs.
    step = max(1, max(w, h) // 384)
    # Bound the comparison per pair, retaining visibility on hard and soft mattes.
    y, x = np.nonzero(patch[::step, ::step, 3] >= 64)
    if len(x) < 16:
        return None
    x, y = x * step, y * step
    ink = patch[y, x].astype(np.int16)
    if np.ptp(ink[:, :3], axis=0).max() < 12:
        return None
    for dx, dy in [(0, 0)] if same else _crop_offsets(base, patch):
        backing = base[y + dy, x + dx].astype(np.int16)
        shared = (backing[:, 3] >= 128) & (np.abs(ink[:, :3] - backing[:, :3]).max(axis=1) <= 5)
        if shared.sum() < 0.85 * len(x):
            continue
        # Flat fills alone are not evidence. Count contrast on the matched
        # texels so that two-tone ink drawings are also protected.
        if np.ptp(ink[shared, :3], axis=0).max() < 12:
            continue
        # Include both ends. A fixed stride can alias down to a single column.
        indices = np.flatnonzero(shared)
        chosen = indices[np.linspace(0, len(indices) - 1, min(512, len(indices)), dtype=int)]
        points = np.column_stack((x[chosen], y[chosen])).astype(float) + 0.5
        return (points + (dx, dy)) / base.shape[1::-1], points / (w, h)
    return None


def shared_detail(left, right):
    points = copied_texels(left, right)
    if points is None:
        reverse = copied_texels(right, left)
        if reverse is not None:
            return reverse[::-1]
    return points


def _local_points(mesh, uv):
    """Map matching texels onto the actual faces, excluding unused UV islands."""
    coords = np.zeros((len(uv), 4))
    layer = mesh.uv_layers.active.uv
    for tri in mesh.loop_triangles:
        t = np.array([tuple(layer[i].vector) for i in tri.loops])
        basis = np.column_stack((t, np.ones(3)))
        if abs(np.linalg.det(basis)) < 1e-14:
            continue
        weights = np.column_stack((uv, np.ones(len(uv)))) @ np.linalg.inv(basis)
        inside = weights.min(axis=1) >= -1e-6
        xyz = np.array([tuple(mesh.vertices[i].co) for i in tri.vertices])
        coords[inside, :3] = weights[inside] @ xyz
        coords[inside, 3] = 1
    return coords


def overlay_detector(scene, bpy, records):
    """Compare only co-exposed layers. Keep at most two decoded images between frames."""

    @lru_cache(maxsize=2)
    def pixels(key):
        return _pixels(bpy.data.images[key])

    @cache
    def match(a, b):
        return shared_detail(pixels(a), pixels(b))

    @cache
    def pair(a, b):
        points = match(records[a][2], records[b][2])
        if points is None:
            return None
        left = _local_points(scene.objects[a].data, points[0])
        right = _local_points(scene.objects[b].data, points[1])
        common = (left[:, 3] > 0) & (right[:, 3] > 0)
        if common.any():
            return left[common], right[common]

    def overlays(visible, facts):
        for a, b in combinations(visible, 2):
            points = pair(a, b)
            facts["checked_pairs"] += 1
            if points is not None:
                yield a, b, *points

    return overlays


def check_overlay(first, second, size, names, frame):
    """Reject double imaging in camera space, including parallax from a moving camera."""
    if not np.isfinite(first).all() or not np.isfinite(second).all():
        raise ValueError(f"Non-finite cel projection at frame {frame}")
    valid = (first[:, 3] > 0) & (second[:, 3] > 0)
    if not valid.any():
        return
    a, b = (x[valid, :3] / x[valid, 3:] for x in (first, second))
    visible = (np.abs(a) <= 1).all(axis=1) & (np.abs(b) <= 1).all(axis=1)
    if not visible.any():
        return
    a, b = a[visible, :2], b[visible, :2]
    if np.any(a.min(axis=0) > b.max(axis=0)) or np.any(b.min(axis=0) > a.max(axis=0)):
        return
    shift = np.linalg.norm((a - b) * np.array(size) / 2, axis=1)
    if shift.max() > REGISTRATION_PX:
        raise ValueError(
            f"Masked duplicate artwork drifts {shift.max():.2f}px at frame {frame}: "
            f"{names[0]} / {names[1]}. Remove the copied detail from the backing "
            "or author an independent layer. Do not slide a masked copy over its source."
        )


def audit(scene, bpy, req, evidence=None):
    facts = _POLICY["measurements"]()
    records = audited_cels(scene, bpy, req)
    detect = overlay_detector(scene, bpy, records)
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
        transforms = {}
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
            if not obj.hide_render:
                visible += 1
                transforms[name] = matrix.copy()
        if frame < req.first:
            continue
        facts["frames"] += 1
        facts["expected_pairs"] += visible * (visible - 1) // 2
        overlays = list(detect(transforms, facts))
        facts["copies"] += len(overlays)
        if overlays:
            cam = scene.camera.evaluated_get(graph)
            projection = cam.calc_matrix_camera(graph, x=req.size[0], y=req.size[1])
            camera = np.array(projection @ cam.matrix_world.normalized().inverted())
            for a, b, left, right in overlays:
                try:
                    check_overlay(
                        left @ (camera @ np.array(transforms[a])).T,
                        right @ (camera @ np.array(transforms[b])).T,
                        req.size,
                        (a, b),
                        frame,
                    )
                except ValueError as exc:
                    facts["drifting"] += 1
                    # Keep the offending pair and frame in the error even when
                    # the theorem fails, and never continue on a false positive proof.
                    try:
                        _POLICY["prove_cels"](facts, facts["frames"])
                    except ValueError as error:
                        raise ValueError(f"{exc} {error}") from error
                    raise
        if not visible and frame >= req.first:
            raise ValueError(f"No visible guarded cels at frame {frame}")
    proof = _POLICY["prove_cels"](facts, len(frames))
    if evidence is not None:
        evidence.update(
            rasters=sorted({row[4].hex() for row in records.values()}), facts=facts, lispect=proof
        )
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
    evidence = {}
    audited = audit(scene, bpy, req, evidence)
    frames = render_frames(scene, bpy, req, audited) if req.mode == "render" else []
    if file_digest(req.source) != initial or file_digest(worker) != initial_worker:
        raise ValueError("Saved Blender source or worker changed during the cel guard")
    return dict(
        version=VERSION,
        motion=evidence,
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
