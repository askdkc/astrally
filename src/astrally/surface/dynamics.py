"""Bounded guide-only XPBD motion; rendering strands follow their owning guide."""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

from astrally.movie.project import read_json, sha256
from astrally.scripts.compute import available, dispatch

from . import gravity_preload as preload
from . import groom_ir


def frames(
    p,
    *,
    count=30,
    fps=30,
    substeps=4,
    iterations=8,
    wind=(0.8, 0.0, 0.0),
    gravity=(0.0, -9.81, 0.0),
    sphere=None,
    head_translation=None,
    damping=0.16,
    rest_strength=0.0,
    guides_only=False,
    device="auto",
    report=None,
    elastic_rest=None,
    gravity_preload=False,
    preload_tolerance_m=None,
):
    if not (
        2 <= count <= 120 and 12 <= fps <= 120 and 1 <= substeps <= 12 and 2 <= iterations <= 24
    ):
        raise ValueError("unsupported motion budget")
    if guides_only and np.prod(p.sim_guides.shape[:2]) * count > 4_000_000:
        raise ValueError("motion cache exceeds 4 million guide control points")
    if not guides_only and p.strands.shape[0] * p.strands.shape[1] * count > 20_000_000:
        raise ValueError("motion packet series exceeds 20 million render control points")
    if not all(
        len(v) == 3 and all(math.isfinite(x) and abs(x) <= 40 for x in v) for v in (wind, gravity)
    ):
        raise ValueError("expected finite acceleration triples up to 40 m/s^2")
    if not 0 <= rest_strength <= 1:
        raise ValueError("rest strength must be in [0, 1]")
    if not 0 <= damping < 1:
        raise ValueError("invalid guide damping")
    center = radius = None
    if sphere is not None:
        if len(sphere) != 4 or not all(math.isfinite(x) for x in sphere) or not 0 < sphere[-1] <= 3:
            raise ValueError("expected sphere X Y Z radius in metres")
        center, radius = np.asarray(sphere[:3]), sphere[-1]
    initial = p.sim_guides[..., :3].astype(np.float64)
    rest = initial if elastic_rest is None else np.asarray(elastic_rest, dtype=np.float64)
    if (
        rest.shape != initial.shape
        or not np.isfinite(rest).all()
        or not np.array_equal(rest[:, :2], initial[:, :2])
    ):
        raise ValueError("invalid elastic rest shape or pinned roots")
    dt = 1.0 / (fps * substeps)
    rad = p.sim_guides[..., 3]
    if center is not None and np.any(
        np.linalg.norm(rest[:, :2] - center, axis=-1) < radius + rad[:, :2] - 1e-7
    ):
        raise ValueError("collision sphere intersects a pinned guide root")
    if device not in ("auto", "metal", "cpu"):
        raise ValueError("Expected auto, cpu or metal")
    if preload_tolerance_m is not None and (
        not gravity_preload or not math.isfinite(preload_tolerance_m) or preload_tolerance_m <= 0
    ):
        raise ValueError("preload tolerance must be positive, finite and used with gravity preload")
    if gravity_preload:
        if not guides_only or elastic_rest is not None:
            raise ValueError(
                "gravity preload requires guides-only motion and the authored starting pose"
            )
        # Calibrate the requested span using the same backend and solver settings,
        # but isolate gravitational sag from wind and head acceleration.
        backend = (
            "metal"
            if device == "metal" or (device == "auto" and len(initial) >= 32 and available())
            else "cpu"
        )

        def simulate(candidate):
            return frames(
                p,
                count=count,
                fps=fps,
                substeps=substeps,
                iterations=iterations,
                wind=(0.0, 0.0, 0.0),
                gravity=gravity,
                sphere=sphere,
                damping=damping,
                rest_strength=rest_strength,
                guides_only=True,
                device=backend,
                elastic_rest=candidate,
            )

        rest, result = preload.fit(p.sim_guides, simulate, sphere)
        result.update(calibration_frames=count, fps=fps, device=backend)
        if preload_tolerance_m is not None:
            result["tolerance_m"] = preload_tolerance_m
            if result["max_after_m"] > preload_tolerance_m:
                raise ValueError("gravity preload tolerance not reached")
        if report is not None:
            report["gravity_preload"] = result
        elastic_rest, device = rest, backend
    phases = np.arange((count - 1) * substeps) * dt * (2 * math.pi * 1.25)
    acceleration = np.asarray(gravity) + np.sin(phases[:, None]) * wind
    if head_translation is not None:
        # Solve in the translating head frame. A stopped head has zero initial velocity.
        track = groom_ir.head_track(head_translation, count)
        velocity = np.diff(track, axis=0) * fps
        inertia = -np.diff(velocity, axis=0, prepend=np.zeros((1, 3))) * fps
        if np.abs(inertia).max() > 40:
            raise ValueError("head acceleration exceeds 40 m/s^2 per axis")
        acceleration += np.repeat(inertia, substeps, axis=0)
    if report is not None:
        report["device"] = "cpu"
    if device == "metal" or (device == "auto" and len(rest) >= 32 and available()):
        guides, points = rest.shape[:2]
        if not (guides >= 1 and 4 <= points <= 128 and p.sim_guides.shape == (guides, points, 4)):
            raise ValueError("Invalid guide dimensions")
        forces = np.zeros((len(phases), 4), dtype=np.float32)
        forces[:, :3] = acceleration * dt**2
        # Simulate in local space to preserve short edges far from the world origin.
        origin = rest[0, 0] if center is not None else rest[:, :1]
        local = p.sim_guides.astype(np.float32, copy=True)
        local[..., :3] = rest - origin
        if elastic_rest is not None:
            start = p.sim_guides.astype(np.float32, copy=True)
            start[..., :3] = initial - origin
            local = np.concatenate((local.reshape(-1, 4), start.reshape(-1, 4)))
        contact = (*(center - origin), radius) if center is not None else (0, 0, 0, 0)
        params = struct.pack(
            "5I7fI12x",
            points,
            guides,
            count - 1,
            substeps,
            iterations,
            dt,
            (1 - damping) / dt,
            1 - (1 - rest_strength) ** dt,
            *contact,
            int(elastic_rest is not None),
        )
        poses = dispatch(
            "guides",
            local,
            forces,
            params,
            (count - 1, guides, points, 3),
            np.float32,
            guides * points,
            points,
            device=device,
        )
        if poses is not None:
            if not np.isfinite(poses).all():
                raise ValueError("nonfinite guide state")
            if report is not None:
                report["device"] = "metal"
            yield p.sim_guides if guides_only else p
            for pose in poses:
                yield _pose(p, pose + origin, initial, guides_only)
            return
    x = initial.copy()
    speed = np.zeros_like(x)
    inv_mass = np.ones(x.shape[1])
    inv_mass[:2] = 0
    groups = []
    # First-neighbour stretch plus second-neighbour bending distances preserve the
    # initial curvature approximately. This is not a torsional rod constraint.
    for step, compliance in ((1, 2e-10), (2, 1e-8)):
        for offset in range(step * 2):
            a = np.arange(offset, x.shape[1] - step, step * 2)
            b = a + step
            if len(a):
                lengths = np.linalg.norm(rest[:, a] - rest[:, b], axis=-1)
                groups.append((a, b, lengths, compliance / dt**2))
    yield p.sim_guides if guides_only else p
    for frame in range(1, count):
        for sub in range(substeps):
            prev = x.copy()
            accel = acceleration[(frame - 1) * substeps + sub]
            x += speed * dt + accel * dt * dt * inv_mass[None, :, None]
            # Per-second fraction restored before distance and contact projection.
            if rest_strength:
                x += (rest - x) * (1 - (1 - rest_strength) ** dt)
            x[:, :2] = rest[:, :2]
            lambdas = [np.zeros_like(target) for _, _, target, _ in groups]
            for _ in range(iterations):
                for (a, b, target, alpha), lam in zip(groups, lambdas, strict=True):
                    delta = x[:, a] - x[:, b]
                    length = np.linalg.norm(delta, axis=-1)
                    norm = delta / np.maximum(length, 1e-12)[..., None]
                    amount = (-(length - target) - alpha * lam) / (
                        inv_mass[a] + inv_mass[b] + alpha
                    )
                    lam += amount
                    x[:, a] += amount[..., None] * norm * inv_mass[a, None]
                    x[:, b] -= amount[..., None] * norm * inv_mass[b, None]
                if center is not None:
                    delta = x[:, 2:] - center
                    dist = np.linalg.norm(delta, axis=-1)
                    norm = delta / np.maximum(dist, 1e-12)[..., None]
                    norm[dist < 1e-12] = [0, 1, 0]
                    x[:, 2:] += norm * np.maximum(0, radius + rad[:, 2:] - dist)[..., None]
            speed = (x - prev) * ((1 - damping) / dt)
        if not np.isfinite(x).all():
            raise ValueError("nonfinite guide state")
        yield _pose(p, x, initial, guides_only)


def _pose(p, x, rest, guides_only):
    sim = p.sim_guides.copy()
    sim[:, 2:, :3] = x[:, 2:]
    if guides_only:
        return sim
    strands = p.strands.copy()
    strands[:, 2:, :3] += (x[:, 2:] - rest[:, 2:])[p.render_parent]
    return replace(p, sim_guides=sim, strands=strands)


def _clearance(curves, ids, sphere, *, parents=None, delta=None, preserve=None):
    """Conservative sphere gap for each segment capsule, including both ends."""
    center = np.asarray(sphere[:3], dtype=float)
    worst = {"gap_m": math.inf}
    drift = 0.0
    for start in range(0, len(curves), 4096):
        block = slice(start, start + 4096)
        xyz = curves[block, :, :3]
        if preserve is not None:
            rest_length = np.linalg.norm(np.diff(xyz, axis=1), axis=2).sum(axis=1)
            xyz = groom_ir.follow_segments(preserve, block, delta)
            length = np.linalg.norm(np.diff(xyz, axis=1), axis=2).sum(axis=1)
            drift = max(drift, float(np.max(np.abs(length / rest_length - 1))))
        elif parents is not None:
            xyz = xyz + delta[parents[block]]
        rel = xyz - center
        a = rel[:, :-1]
        edge = np.diff(rel, axis=1)
        length2 = (edge * edge).sum(axis=2)
        t = (-(a * edge).sum(axis=2) / np.maximum(length2, 1e-30)).clip(0, 1)
        radius = curves[block, :, 3]
        gap = np.linalg.norm(a + t[..., None] * edge, axis=2) - sphere[3]
        gap -= np.maximum(radius[:, :-1], radius[:, 1:])
        i, j = np.unravel_index(gap.argmin(), gap.shape)
        if not np.isfinite(gap[i, j]):
            raise ValueError("nonfinite sphere clearance")
        if gap[i, j] < worst["gap_m"]:
            worst = dict(gap_m=float(gap[i, j]), curve_id=int(ids[start + i]), segment=int(j))
    if preserve is not None:
        worst["max_length_drift"] = drift
    return worst


def run(args):
    if args.motion_op != "simulate":
        raise ValueError("unsupported motion operation")
    manifest, p, path = groom_ir.verified(args.groom)
    compact = getattr(args, "guides_only", False)
    compensate = getattr(args, "gravity_preload", False)
    tolerance_mm = getattr(args, "preload_tolerance_mm", None)
    preserve = compact and ("anyhair" in manifest or compensate)
    inspect = getattr(args, "check_collisions", False)
    if compensate and not (compact and inspect and args.sphere is not None):
        raise ValueError("gravity preload requires --guides-only --check-collisions --sphere")
    if inspect and args.sphere is None:
        raise ValueError("--check-collisions requires --sphere")
    track = None
    if getattr(args, "head_translation", None):
        if not compact:
            raise ValueError("--head-translation requires --guides-only")
        track = groom_ir.head_track(
            read_json(args.head_translation)["translation_m"], args.frames
        ).tolist()
    report = {}
    process = frames(
        p,
        device=getattr(args, "device", "auto"),
        report=report,
        count=args.frames,
        fps=args.fps,
        substeps=args.substeps,
        iterations=args.iterations,
        gravity=args.gravity,
        wind=args.wind,
        sphere=args.sphere,
        head_translation=track,
        rest_strength=args.rest_strength,
        damping=args.damping,
        guides_only=compact,
        gravity_preload=compensate,
        preload_tolerance_m=None if tolerance_mm is None else tolerance_mm / 1000,
    )
    first = next(process)
    args.out.mkdir(parents=True, exist_ok=False)
    data = {
        "version": "astrally.groom-motion/1",
        "source_sha256": sha256(path),
        "fps": args.fps,
        "substeps": args.substeps,
        "iterations": args.iterations,
        "wind": args.wind,
        "gravity": args.gravity,
        "sphere": args.sphere,
        "rest_strength": args.rest_strength,
        "damping": args.damping,
        "frames": [],
        "device": report["device"],
        "scope": "guide-only XPBD, without cloth coupling or self-contact",
    }

    if compensate:
        data["gravity_preload"] = report["gravity_preload"]
    if preserve:
        data["strand_transfer"] = "preserve-segments"
    if track is not None:
        data["head_translation_m"] = track
    if inspect:
        data["collision_check"] = "head-local sphere vs guide and strand capsules at output frames"

    def lengths(guides):
        return np.linalg.norm(np.diff(guides[..., :3], axis=1), axis=-1).sum(axis=1)

    initial = lengths(p.sim_guides)
    if compact:
        data["version"] = "astrally.guide-motion/1"
        data["shape"] = [args.frames, *p.sim_guides.shape[:2], 3]
        offsets = np.empty(data["shape"], dtype="<f4")
    for idx, g in enumerate(_prepend(first, process)):
        entry = {}
        if compact:
            guides = g
            offsets[idx] = guides[..., :3] - p.sim_guides[..., :3]
            root_error = np.linalg.norm(offsets[idx, :, 0], axis=-1)
        else:
            guides = g.sim_guides
            f = args.out / f"f{idx:04}.asgroom"
            groom_ir.write_packet(f, g)
            entry = dict(file=f.name, sha256=sha256(f))
            root_error = np.linalg.norm(g.strands[:, 0, :3] - first.strands[:, 0, :3], axis=-1)
        if inspect:
            entry["guide_clearance"] = _clearance(guides, p.sim_ids, args.sphere)
            entry["strand_clearance"] = (
                _clearance(
                    p.strands,
                    p.strand_ids,
                    args.sphere,
                    parents=p.render_parent,
                    delta=offsets[idx],
                    preserve=p if preserve else None,
                )
                if compact
                else _clearance(g.strands, p.strand_ids, args.sphere)
            )
        tips = guides[:, -1, :3] - p.sim_guides[:, -1, :3]
        data["frames"].append(
            dict(
                **entry,
                max_tip_displacement_m=float(np.linalg.norm(tips, axis=1).max()),
                max_root_error_m=float(root_error.max()),
                max_guide_length_drift=float(np.max(np.abs(lengths(guides) / initial - 1))),
            )
        )
    if inspect:
        gap, frame, layer = min(
            (row[layer]["gap_m"], frame, layer)
            for frame, row in enumerate(data["frames"], 1)
            for layer in ("guide_clearance", "strand_clearance")
        )
        if gap < -1e-7:
            groom_ir._save(args.out / "collision-failure.json", data)
            raise ValueError(
                f"sphere penetration at frame {frame}, {layer} {gap} m; see collision-failure.json"
            )
    if compact:
        cache = args.out / "guide-offsets.f32"
        with cache.open("xb") as stream:
            offsets.tofile(stream)
        data["offsets_sha256"] = sha256(cache)
    (args.out / "motion.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


def _prepend(first, iterator):
    yield first
    yield from iterator


def cli(args):
    try:
        result = run(args)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(f"astrally surface: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


def register(ops: argparse._SubParsersAction) -> None:
    group = ops.add_parser("motion", help="Simulate fixed-step motion on guide curves only")
    sub = group.add_subparsers(dest="motion_op", required=True)
    from . import interpolated_clearance

    audit = sub.add_parser(
        "audit-interpolation", help="Bound between-frame sphere clearance in a saved guide cache"
    )
    audit.add_argument("groom", type=Path)
    audit.add_argument("motion", type=Path)
    audit.set_defaults(func=interpolated_clearance.cli)
    p = sub.add_parser("simulate", help="Produce a checked sequence of shared groom packets")
    p.add_argument("groom", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", choices=("auto", "cpu", "metal"), default="auto")
    p.add_argument("--frames", type=int, default=30)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--substeps", type=int, default=4)
    p.add_argument("--iterations", type=int, default=8)
    p.add_argument("--wind", type=float, nargs=3, default=[0.8, 0.0, 0.0])
    p.add_argument("--gravity", type=float, nargs=3, default=[0.0, -9.81, 0.0])
    p.add_argument("--sphere", type=float, nargs=4)
    p.add_argument(
        "--check-collisions",
        action="store_true",
        help="Reject sphere intersections along guide and render segments",
    )
    p.add_argument(
        "--head-translation",
        type=Path,
        help="Head displacements in metres per frame (JSON, --guides-only)",
    )
    p.add_argument(
        "--gravity-preload",
        action="store_true",
        help="Fit gravity-loaded authored rest directions before motion",
    )
    p.add_argument(
        "--preload-tolerance-mm",
        type=float,
        help="Reject if static preload peak residual exceeds this tolerance",
    )
    p.add_argument("--rest-strength", type=float, default=0.0)
    p.add_argument("--damping", type=float, default=0.16)
    p.add_argument(
        "--guides-only", action="store_true", help="Store only guide offsets for Blender"
    )
    p.set_defaults(func=cli)
