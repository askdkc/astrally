"""Conservative sphere bounds for the Blender guide-cache interpolation."""

from __future__ import annotations

import json
import math
import sys

import numpy as np

from . import groom_ir

# Reserve one micrometre for numerical disagreement with Blender's float32
# coordinates. Report inconclusive rather than rounding a near contact up.
MARGIN_M = 1e-6


def segment_gap(xyz, radii, sphere):
    rel = xyz.astype(np.float64) - np.asarray(sphere[:3])
    start = rel[:, :-1]
    edge = np.diff(rel, axis=1)
    fraction = np.clip(
        -np.sum(start * edge, axis=2) / np.maximum(np.sum(edge * edge, axis=2), 1e-30),
        0,
        1,
    )
    return (
        np.linalg.norm(start + fraction[..., None] * edge, axis=2)
        - sphere[3]
        - np.maximum(radii[:, :-1], radii[:, 1:])
    )


def normalized_edge_speed(edge, change0, change1):
    """Bound speed in units of metres per frame for normalized affine edges."""
    edge, change0, change1 = (x.astype(np.float64) for x in (edge, change0, change1))
    start = edge + change0
    delta = change1 - change0
    fraction = np.clip(
        -np.sum(start * delta, axis=2) / np.maximum(np.sum(delta * delta, axis=2), 1e-30),
        0,
        1,
    )
    minimum = np.linalg.norm(start + fraction[..., None] * delta, axis=2)
    if not np.isfinite(minimum).all() or (minimum <= 1e-10).any():
        raise ValueError("interpolated strand direction may collapse")
    return np.linalg.norm(edge, axis=2) * np.linalg.norm(delta, axis=2) / minimum


def interval_bound(gap0, gap1, point_speed):
    """Bound every connecting capsule, not just the sampled end frames."""
    segment_speed = np.maximum(point_speed[:, :-1], point_speed[:, 1:])
    return np.minimum(gap0, gap1) - 0.5 * segment_speed


def linear_bounds(curves, first, last, sphere):
    xyz = curves[..., :3].astype(np.float64)
    first, last = first.astype(np.float64), last.astype(np.float64)
    return interval_bound(
        segment_gap(xyz + first, curves[..., 3], sphere),
        segment_gap(xyz + last, curves[..., 3], sphere),
        np.linalg.norm(last - first, axis=2),
    )


def normalized_positions(base, edge, change):
    """Evaluate the stored rest-edge transfer in float64 for the analytic bound."""
    moved = edge + change
    normalized = moved * (np.linalg.norm(edge, axis=2) / np.linalg.norm(moved, axis=2))[..., None]
    xyz = base.astype(np.float64)
    xyz[:, 1:] += np.cumsum(normalized - edge, axis=1)
    return xyz


def strand_bounds(packet, ids, first, last, sphere, preserve):
    parent = packet.render_parent[ids]
    curves = packet.strands[ids]
    if not preserve:
        return linear_bounds(curves, first[parent], last[parent], sphere)
    edge, ratio = groom_ir.strand_edges(packet, ids)
    edge, ratio = edge.astype(np.float64), ratio.astype(np.float64)
    change0 = np.diff(first[parent].astype(np.float64), axis=1) * ratio[..., None]
    change1 = np.diff(last[parent].astype(np.float64), axis=1) * ratio[..., None]
    speed = normalized_edge_speed(edge, change0, change1)
    xyz0 = normalized_positions(curves[..., :3], edge, change0)
    xyz1 = normalized_positions(curves[..., :3], edge, change1)
    # Blender's normalized child edges accumulate from the fixed root.
    point_speed = np.pad(np.cumsum(speed, axis=1), ((0, 0), (1, 0)))
    return interval_bound(
        segment_gap(xyz0, curves[..., 3], sphere),
        segment_gap(xyz1, curves[..., 3], sphere),
        point_speed,
    )


def summarize_bounds(blocks):
    minimum = math.inf
    total = unproven = 0
    for block in blocks:
        if not np.isfinite(block).all():
            raise ValueError("nonfinite interpolation bound")
        minimum = min(minimum, float(block.min()))
        total += block.size
        unproven += int(np.count_nonzero(block < MARGIN_M))
    if not total:
        raise ValueError("no geometry to verify")
    return dict(lower_bound_m=minimum, segment_intervals=total, unproven=unproven)


def audit(packet, offsets, sphere, preserve):
    """Check the saved cache's interpolated geometry against its fixed head-local sphere."""
    if not (
        isinstance(sphere, (tuple, list))
        and len(sphere) == 4
        and all(isinstance(x, (int, float)) and math.isfinite(x) for x in sphere)
        and 0 < sphere[3] <= 3
    ):
        raise ValueError("expected head-local sphere X Y Z radius in metres")
    rows = []
    for j, (first, last) in enumerate(zip(offsets[:-1], offsets[1:], strict=True), 1):
        guides = summarize_bounds([linear_bounds(packet.sim_guides, first, last, sphere)])
        strands = summarize_bounds(
            strand_bounds(packet, slice(i, i + 4096), first, last, sphere, preserve)
            for i in range(0, len(packet.strands), 4096)
        )
        rows.append(dict(start_frame=j, end_frame=j + 1, guides=guides, strands=strands))
    checks = [row[layer] for row in rows for layer in ("guides", "strands")]
    if not checks:
        raise ValueError("expected at least two frames")
    return dict(
        status="unproven" if any(c["unproven"] for c in checks) else "bounded",
        scope="Blender guide-cache interpolation: head-local sphere and segment capsules",
        margin_m=MARGIN_M,
        segment_intervals=sum(c["segment_intervals"] for c in checks),
        unproven=sum(c["unproven"] for c in checks),
        lower_bound_m=min(c["lower_bound_m"] for c in checks),
        intervals=rows,
    )


def cli(args):
    try:
        manifest, packet, _ = groom_ir.verified(args.groom)
        motion = json.loads((args.motion / "motion.json").read_text())
        motion["path"] = str(args.motion / "guide-offsets.f32")
        transfer = motion.get("strand_transfer")
        if transfer not in (None, "preserve-segments") or (
            "anyhair" in manifest and transfer != "preserve-segments"
        ):
            raise ValueError("unsupported strand transfer for interpolation audit")
        offsets = groom_ir.guide_offsets(packet, manifest["sha256"], motion)
        result = audit(packet, offsets, motion.get("sphere"), transfer == "preserve-segments")
        result.update(source_sha256=manifest["sha256"], offsets_sha256=motion["offsets_sha256"])
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "bounded" else 2
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(f"astrally surface: {exc}", file=sys.stderr)
        return 2
