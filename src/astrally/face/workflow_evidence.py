"""Reopen face captures and reduce signed measurement traces without averaging views."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field, FiniteFloat

from astrally.movie.project import Record, Sha, Text, read_json
from astrally.production.gate_evidence import _media
from astrally.production.quality import POINT_TARGET, SHAPE_TARGET

from .workflow_policy import (
    MAPS,
    METRICS,
    OBSERVATIONS,
    PHASES,
    SIGNALS,
    VIEWS,
    ZERO,
    artifacts,
    samples,
)

Measurement = Annotated[int, Field(ge=0, le=2**31 - 1)]
XY = Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]
XYZ = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]


class Camera(Record):
    focal_px: FiniteFloat = Field(gt=0)
    distance_mm: FiniteFloat = Field(gt=0)
    reference_px: dict[Text, XY] = Field(min_length=4)


class Geometry(Record):
    origin_mm: XYZ
    vertices: dict[Text, Measurement]
    landmarks_mm: dict[Text, XYZ] = Field(min_length=8)
    cameras: dict[Text, Camera]


class Evidence(Record):
    phase: Text
    source_sha256: Sha
    files: dict[Text, Text]
    observations: dict[Text, Text]
    measurements: dict[Text, dict[Text, Measurement]]
    geometry: Geometry | None = None
    skin_material: Text | None = None
    controls: dict[Text, Text] | None = None


def exact(actual, expected, subject):
    different = set(expected) ^ set(actual)
    if different:
        raise ValueError(f"{subject}: missing or unexpected {sorted(different)[:6]}")


def picture(path: Path, seen: set):
    with Image.open(path, formats=["PNG"]) as im:
        if (
            im.mode not in ("RGB", "RGBA")
            or im.n_frames != 1
            or im.getexif().get(274, 1) != 1
            or im.width * im.height > 48_000_000
        ):
            raise ValueError(f"Expected an upright RGB(A) still: {path}")
        pixels = np.asarray(im.convert("RGBA").convert("RGBa"))
    if not np.ptp(pixels[:, :, :3], axis=(0, 1)).any() or not pixels[:, :, 3].any():
        raise ValueError(f"Blank face capture: {path}")
    key = (pixels.shape, hashlib.sha256(pixels.tobytes()).digest())
    if key in seen:
        raise ValueError(f"Repeated visible face capture: {path}")
    seen.add(key)
    return pixels


def identity(label, geometry, ref, render):
    if ref.shape != render.shape:
        raise ValueError(f"{label}: mismatched canvases")
    masks = [p[:, :, 3] >= 128 for p in (ref, render)]
    if any(not mask.any() or mask.all() for mask in masks):
        raise ValueError(f"{label}: expected isolated face alpha")
    overlap = int(np.count_nonzero(masks[0] & masks[1]))
    union = int(np.count_nonzero(masks[0] | masks[1]))
    # Project the same head-local points into all cameras. Looking along +Y
    # at zero yaw, Z up, with the optical axis through the origin.
    yaw, pitch = map(math.radians, VIEWS[label])
    camera = geometry.cameras[label]
    height, width = ref.shape[:2]
    error = 0.0
    if len({tuple(p) for p in camera.reference_px.values()}) != len(camera.reference_px):
        raise ValueError(f"{label}: duplicate reference landmarks")
    for name, (u, v) in camera.reference_px.items():
        if not (0 <= u < width and 0 <= v < height):
            raise ValueError(f"{label}: landmark outside reference")
        x, y, z = geometry.landmarks_mm[name]
        right = math.cos(yaw) * x + math.sin(yaw) * y
        forward = -math.sin(yaw) * x + math.cos(yaw) * y
        up = math.cos(pitch) * z + math.sin(pitch) * forward
        depth = camera.distance_mm + math.cos(pitch) * forward - math.sin(pitch) * z
        if not math.isfinite(depth) or depth <= 0:
            raise ValueError(f"{label}: invalid camera depth")
        scale = camera.focal_px / depth
        px, py = width / 2 + scale * right, height / 2 - scale * up
        if not (0 <= px < width and 0 <= py < height):
            raise ValueError(f"{label}: projected point outside capture")
        error = max(error, math.hypot(px - u, py - v))
    rows, cols = np.nonzero(masks[0])
    span = max(int(np.ptp(rows)), int(np.ptp(cols)))
    if not span:
        raise ValueError(f"{label}: degenerate silhouette")
    return dict(
        silhouette_loss_ppm=((union - overlap) * 1_000_000 + union - 1) // union,
        reprojection_ppm=math.ceil(error * 1_000_000 / span),
    )


def capture_errors(n, doc, paths, labels, cycles, seen):
    if (n == 1) != (doc.geometry is not None):
        raise ValueError("Require shared geometry only at anatomy")
    if n == 1:
        geometry = doc.geometry
        exact(geometry.cameras, VIEWS, "face cameras")
        used = set().union(*(c.reference_px.keys() for c in geometry.cameras.values()))
        exact(geometry.landmarks_mm, used, "shared landmarks")
        exact(geometry.vertices, used, "landmark vertices")
        if len(set(geometry.vertices.values())) != len(used):
            raise ValueError("Repeated face vertex")
        points = np.asarray(list(geometry.landmarks_mm.values()))
        if np.linalg.matrix_rank(points - points.mean(axis=0)) != 3:
            raise ValueError("Degenerate face landmarks")
    if n == 3:
        if len({paths[f"map.{name}"] for name in MAPS}) != len(MAPS):
            raise ValueError("Supply separate source textures before channel packing")
        for name in MAPS:
            path = paths[f"map.{name}"]
            with Image.open(path, formats=["PNG", "TIFF"]) as im:
                im.load()
                if im.n_frames != 1 or im.width < 2 or im.height < 2:
                    raise ValueError(f"Invalid texture {name}")
    if n in (8, 10):
        return
    size = None
    for label in labels:
        pixels = picture(paths[label], seen)
        if n in (1, 2, 3, 4, 6, 7, 9):
            if size and size != pixels.shape:
                raise ValueError(f"{label}: inconsistent capture dimensions")
            size = pixels.shape
        if n == 1:
            ref = picture(paths[f"reference.{label}"], seen)
            yield label, identity(label, doc.geometry, ref, pixels)
        if n == 3 and picture(paths[f"raw.{label}"], seen).shape != pixels.shape:
            raise ValueError(f"{label}: mismatched raw Cycles image")
        if n == 4:
            reference = picture(cycles[label], set())
            if pixels.shape != reference.shape:
                raise ValueError(f"{label}: mismatched Cycles and Metal images")
            roi = (reference[:, :, 3] > 0) | (pixels[:, :, 3] > 0)
            diff = np.abs(reference.astype(np.int16) - pixels)
            total = int(diff[roi].sum()) * 1_000_000
            scale = int(roi.sum()) * 4 * 255
            yield label, {"cycles_rgb_mae_ppm": (total + scale - 1) // scale}


class Timing(Record):
    start_ns: Annotated[int, Field(ge=0, lt=2**63)]
    end_ns: Annotated[int, Field(ge=0, lt=2**63)]
    resident_bytes: Annotated[int, Field(gt=0, lt=2**63)]
    transferred_bytes: Annotated[int, Field(gt=0, lt=2**63)]


class Trace(Record):
    device: Text
    source_sha256: Sha
    frames: list[Timing]


def check_gpu(doc, path, plan):
    trace = Trace.model_validate(read_json(path))
    if (
        not trace.device.startswith("Apple ")
        or trace.source_sha256 != doc.source_sha256
        or len(trace.frames) != plan.frames
    ):
        raise ValueError("Expected a matching Apple GPU trace")
    previous = -1
    for tick, timing in enumerate(trace.frames):
        ns = timing.end_ns - timing.start_ns
        if timing.start_ns < previous or ns <= 0:
            raise ValueError("Invalid frame interval")
        if previous >= 0 and (timing.end_ns - previous) * plan.fps > 10**9:
            raise ValueError(f"Missed GPU frame deadline at frame {tick}")
        previous = timing.end_ns
        row = doc.measurements[str(tick)]
        if (
            row["frame_us"] != (ns + 999) // 1000
            or row["peak_mib"] != (timing.resident_bytes + 2**20 - 1) // 2**20
            or row["bandwidth_mib_s"] != timing.transferred_bytes * 10**9 // (ns * 2**20)
        ):
            raise ValueError(f"GPU measurement differs from trace at frame {tick}")
    return trace.frames


def measure(n, doc, paths, plan, policy, cycles, seen):
    labels = samples(n, plan.frames)
    exact(doc.measurements, labels, PHASES[n - 1])
    if (n == 3) != (doc.skin_material is not None) or (n == 6) != (doc.controls is not None):
        raise ValueError("Name the skin material at phase 3 and the shape keys at phase 6")
    if n == 6:
        exact(doc.controls, labels, "FACS and corrective controls")
        if len(set(doc.controls.values())) != len(labels):
            raise ValueError("Repeated face control")
    exact(doc.observations, OBSERVATIONS[n].split(), "review observations")
    if len(set(doc.observations.values())) != len(doc.observations):
        raise ValueError("Provide separate review observations")
    exact(paths, artifacts(n, labels), "face artifacts")
    if n == 8:
        media = _media(paths["clip"], plan, final=False)
        if any(f["kind"] in ("black", "freeze", "cadence") for f in media["flags"]):
            raise ValueError("Review and repair the performance clip")
    checks, worst = {}, {}

    def record(label, key, value, limit):
        if key not in checks or checks[key][0] < value:
            checks[key] = (value, limit)
            worst[key] = label

    if n == 10:
        for tick, timing in enumerate(check_gpu(doc, paths["gpu_trace"], plan)):
            record(str(tick), "frame_ns", timing.end_ns - timing.start_ns, 10**9 // plan.fps)
    for label, values in capture_errors(n, doc, paths, labels, cycles, seen):
        for key, value in values.items():
            limit = dict(
                silhouette_loss_ppm=round((1 - SHAPE_TARGET) * 1_000_000),
                reprojection_ppm=round((1 - POINT_TARGET) * 1_000_000),
            ).get(key)
            record(label, key, value, limit if limit is not None else policy.max_errors[key])
    metrics = METRICS[n].split()
    signals = SIGNALS.get(n, "").split()
    for label, row in doc.measurements.items():
        exact(row, metrics + signals, label)
        for key in metrics:
            if key in ZERO:
                limit = 0
            elif key in ("frame_us", "peak_mib", "bandwidth_mib_s"):
                if not row[key]:
                    raise ValueError(f"{label}: missing positive GPU measurement {key}")
                if key != "peak_mib":
                    continue
                limit = policy.max_errors[key]
            else:
                limit = policy.max_errors[key]
            record(label, key, row[key], limit)
    for signal in signals:
        values = [doc.measurements[key][signal] for key in labels]
        if len(set(values)) == 1 or (n == 7 and not values[0] > values[1] > values[2]):
            raise ValueError(f"Missing or incorrect dynamic response: {signal}")
    return checks, worst
