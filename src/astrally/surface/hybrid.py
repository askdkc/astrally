"""Fixed-pin two-way hair and garment dynamics for independent characters."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from astrally.direct import contact, coupled_metal
from astrally.movie.project import read_json, sha256

from . import groom_ir, hair_cloth


@dataclass(frozen=True)
class Actor:
    name: str
    packet: groom_ir.Groom
    panel: hair_cloth.Cloth
    hair_accel: tuple = (0.0, 0.0, -2.8)
    cloth_accel: tuple = (0.0, 0.0, 0.0)
    hair_inverse_mass: float = 1.0


@dataclass(frozen=True)
class Clock:
    frames: int = 11
    fps: int = 30
    substeps: int = 2
    iterations: int = 3

    def __post_init__(self):
        for value, lo, hi in (
            (self.frames, 2, 60),
            (self.fps, 12, 120),
            (self.substeps, 1, 8),
            (self.iterations, 2, 16),
        ):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError("invalid cast motion budget")

    @property
    def dt(self):
        return 1 / (self.fps * self.substeps)

    @property
    def ticks(self):
        return (self.frames - 1) * self.substeps


def _system(actor, clock, geometry):
    guides = actor.packet.sim_guides
    panel = actor.panel
    g, p, _ = guides.shape
    nh = g * p
    drive = np.array([actor.hair_accel, actor.cloth_accel], float)
    if (
        not 4 <= p <= 128
        or guides.shape != (g, p, 4)
        or not 1 <= nh <= 512
        or not np.isfinite(guides).all()
        or (guides[..., 3] < 0).any()
        or not 0 < actor.hair_inverse_mass <= 50
        or drive.shape != (2, 3)
        or not np.isfinite(drive).all()
        or np.max(np.abs(drive)) > 40
        or nh * clock.substeps * clock.iterations * clock.frames > 1500000
    ):
        raise ValueError(f"invalid guides or forces on {actor.name}")
    c = np.asarray(panel.vertices, float)
    wc = np.asarray(panel.inverse_mass, float)
    tri = np.asarray(panel.triangles)
    if (
        not 3 <= len(c) <= 512
        or c.shape != (len(c), 3)
        or wc.shape != (len(c),)
        or not np.isfinite(c).all()
        or not np.isfinite(wc).all()
        or (wc < 0).any()
        or not 0 < panel.thickness <= 0.02
        or tri.ndim != 2
        or tri.shape[1] != 3
        or not 1 <= len(tri) <= 900
        or tri.dtype.kind not in "iu"
        or tri.min() < 0
        or tri.max() >= len(c)
        or not np.array_equal(np.flatnonzero(wc == 0), np.sort(panel.pinned))
    ):
        raise ValueError(f"invalid panel on {actor.name}")
    rest = guides[..., :3].astype(float)
    h = rest.reshape(-1, 3)
    wh = np.full(nh, actor.hair_inverse_mass, float)
    wh.reshape(g, p)[:, :2] = 0
    # Rest lengths and anchor weights may be shared. No dynamic state is cached.
    hair_key = (guides.shape, guides.dtype.str, guides.tobytes(), panel.thickness)
    panel_key = (tri.shape, tri.dtype.str, tri.tobytes(), c.tobytes())
    if hair_key not in geometry:
        geometry[hair_key] = (
            hair_cloth.guide_anchors(guides[..., 3].ravel(), p, panel.thickness),
            hair_cloth.distances(rest, None),
        )
    if panel_key not in geometry:
        geometry[panel_key] = hair_cloth.distances(c, panel, True)
    anchors, hair_edges = geometry[hair_key]
    groups = hair_edges, geometry[panel_key]
    return h, c, wh, wc, p, anchors, tri, groups, drive


def _cpu(system, clock):
    h, c, wh, wc, p, anchors, tri, groups, drive = system
    return (
        len(h),
        p,
        np.vstack((h, c)),
        drive * clock.dt**2,
        *contact.topology(h, c, wh, wc, p, anchors, tri, groups, clock.dt),
    )


def _gpu(system, clock):
    h, c, wh, wc, _, anchors, tri, groups, drive = system
    return coupled_metal.prepare(
        h,
        c,
        wh,
        wc,
        tri,
        anchors,
        groups,
        clock.dt,
        clock.iterations,
        "two-way",
        drive[0],
        drive[1],
        clock.frames,
        clock.substeps,
        "sequential",
    )


def _groups(actors, clock):
    geometry = {}
    groups = defaultdict(list)
    for actor in actors:
        system = _system(actor, clock, geometry)
        h, c, _, _, p, _, tri, edges, _ = system
        key = (
            len(h),
            len(c),
            p,
            len(tri),
            max(map(len, edges)),
            sum(len(e[0]) for side in edges for e in side),
        )
        groups[key].append((actor.name, system))
    for key, group in groups.items():
        limit = min(64, 4194304 // ((key[0] + key[1]) * clock.ticks))
        for i in range(0, len(group), limit):
            yield group[i : i + limit]


def _run_cpu(systems, clock, report, indexed=False):
    return contact.run_cast(
        [_cpu(s, clock) for s in systems],
        clock.dt,
        clock.frames,
        clock.substeps,
        clock.iterations,
        report,
        indexed=indexed,
    )


def _compare(names, rows, reference, budget):
    checks = {}
    for i, (name, candidate, ref) in enumerate(zip(names, rows, reference, strict=True)):
        peaks = [
            float(np.max(np.linalg.norm(x - y, axis=-1)))
            for x, y in zip(candidate[:2], ref[:2], strict=True)
        ]
        # Groom packets store guide coordinates as binary32. Check the
        # rounded representation too, since two nearby values can round apart.
        actual = candidate[0].astype(np.float32).astype(float)
        expected = ref[0].astype(np.float32).astype(float)
        stored = float(np.max(np.linalg.norm(actual - expected, axis=-1)))
        errors = [*peaks, stored]
        accepted = all(np.isfinite(errors)) and contact.accept_metal(max(errors), budget)
        if not accepted:
            rows[i] = ref
        checks[name] = dict(
            hair_max_m=peaks[0],
            cloth_max_m=peaks[1],
            stored_hair_max_m=stored,
            selected="metal" if accepted else "cpu",
        )
    return checks


def solve_cast(actors, clock=Clock(), backend="auto", *, max_error_um=None, full_reference=False):
    """Independent two-way solves. Output is keyed by name, excluding frame zero.

    A numeric max_error_um checks all output points against binary64.
    Set full_reference for the original unpruned comparison. For edits,
    CheckedSession reuses whole independent trajectories by exact input.
    """
    import sys

    if backend not in ("auto", "cpu", "metal"):
        raise ValueError("unknown cast backend")
    if max_error_um is not None and (backend != "auto" or not 0 <= max_error_um <= 1e9):
        raise ValueError("max_error_um requires auto and a finite nonnegative budget up to 1e9")
    if full_reference and max_error_um is None:
        raise ValueError("full_reference requires max_error_um")
    # A zero budget is also the existing exact-replay path: preserve
    # candidate counts as well as the positions and applied impulses.
    indexed = max_error_um is not None and max_error_um > 0 and not full_reference
    actors = list(actors)
    if (
        not 1 <= len(actors) <= 256
        or any(not isinstance(a.name, str) or not a.name for a in actors)
        or len({a.name for a in actors}) != len(actors)
    ):
        raise ValueError("expected 1 to 256 unique actor names")
    jobs = []
    for group in _groups(actors, clock):
        names, systems = zip(*group, strict=True)
        h, c, _, _, _, anchors, tri, _, _ = systems[0]
        pairs = len(anchors) * len(tri)
        selected = backend
        if backend == "auto":
            selected = (
                "metal"
                if contact.prefer_metal(
                    len(names),
                    len(h) + len(c),
                    clock.ticks,
                    pairs,
                    clock.iterations,
                    sys.platform == "darwin",
                )
                else "cpu"
            )
        report = dict(names=names, requested=backend, backend=selected, pairs_per_iteration=pairs)
        if max_error_um is not None:
            report["search"] = "indexed" if indexed else "full"
        jobs.append((systems, report))

    # The native calls release the GIL. One CPU submitter is sufficient:
    # dispatch_apply_f already schedules actors across cores.
    result = {}
    gpu_jobs = [job for job in jobs if job[1]["backend"] == "metal"]
    cpu_jobs = [job for job in jobs if job[1]["backend"] == "cpu"]
    if not gpu_jobs:
        for systems, report in cpu_jobs:
            rows = _run_cpu(systems, clock, report, indexed)
            result.update(zip(report["names"], rows, strict=True))
    else:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = [(r, pool.submit(_run_cpu, s, clock, r, indexed)) for s, r in cpu_jobs]
            for systems, report in gpu_jobs:
                names = report["names"]
                cpu_info = {}
                reference = (
                    pool.submit(_run_cpu, systems, clock, cpu_info, indexed)
                    if max_error_um is not None
                    else None
                )
                try:
                    rows = coupled_metal.run_batch(
                        [_gpu(s, clock) for s in systems], clock.substeps, report, indexed=indexed
                    )
                except RuntimeError as exc:
                    if backend != "auto" or str(exc) != "No accessible Metal device":
                        raise
                    report.update(backend="cpu", reason=str(exc))
                    if reference is not None:
                        rows = reference.result()
                        report.update(cpu_info)
                    else:
                        rows = _run_cpu(systems, clock, report, indexed)
                else:
                    if reference is not None:
                        ref = reference.result()
                        report["cpu_face_tests"] = sum(
                            int(stats[:, 0].sum()) for _, _, stats in ref
                        )
                        report["metal_face_tests"] = sum(
                            int(stats[:, 0].sum()) for _, _, stats in rows
                        )
                        report["comparison"] = _compare(names, rows, ref, max_error_um)
                result.update(zip(names, rows, strict=True))
            for report, future in pending:
                result.update(zip(report["names"], future.result(), strict=True))
    return {a.name: result[a.name] for a in actors}, [r for _, r in jobs]


def run(args):
    """Read a cast manifest. Use numbered output directories, never names as paths."""
    data = read_json(args.manifest)
    if data.get("version") != "astrally.contact-cast/1" or not 1 <= len(data["actors"]) <= 256:
        raise ValueError("invalid contact cast")
    root = args.manifest.parent
    clock = Clock(**data.get("clock", {}))
    actors = []
    sources = {}
    for item in data["actors"]:
        _, packet, path = groom_ir.verified(root / item["groom"])
        record = read_json(root / item["cloth"])
        actor = Actor(
            item["name"],
            packet,
            hair_cloth.cloth_data(record),
            **{k: item[k] for k in ("hair_accel", "cloth_accel", "hair_inverse_mass") if k in item},
        )
        if packet.strands.size * clock.frames > 48000000:
            raise ValueError("groom frame budget exceeded")
        actors.append(actor)
        sources[actor.name] = (sha256(path), record)
    results, reports = solve_cast(
        actors,
        clock,
        args.backend,
        max_error_um=args.max_error_um,
        full_reference=getattr(args, "full_reference", False),
    )
    args.out.mkdir(parents=True, exist_ok=False)
    summary = dict(
        version="astrally.contact-cast-result/1",
        clock=asdict(clock),
        max_error_um=args.max_error_um,
        batches=reports,
        actors=[],
    )
    for i, actor in enumerate(actors):
        report = next(r for r in reports if actor.name in r["names"])
        selected = (
            report.get("comparison", {}).get(actor.name, {}).get("selected", report["backend"])
        )
        directory = args.out / f"actor-{i:03d}"
        pin, record = sources[actor.name]
        hair_cloth.save_run(
            actor.packet,
            pin,
            record,
            directory,
            cast_result=results[actor.name],
            cast_device=report["device"] if selected == "metal" else "CPU",
            **asdict(clock),
            hair_accel=actor.hair_accel,
            cloth_accel=actor.cloth_accel,
            hair_inverse_mass=actor.hair_inverse_mass,
        )
        hair_cloth.verify(directory)
        summary["actors"].append(
            dict(
                name=actor.name,
                directory=directory.name,
                selected=selected,
                result_sha256=sha256(directory / "result.json"),
            )
        )
    hair_cloth.write_json(args.out / "cast.json", summary)
    return summary


def register(sub):
    parser = sub.add_parser("cast", help="Solve independent two-way hair/cloth systems together")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--backend", choices=("auto", "cpu", "metal"), default="auto")
    parser.add_argument(
        "--max-error-um",
        type=float,
        help="With auto, check every Metal trajectory against C++ and retain C++ above this error",
    )
    parser.add_argument(
        "--full-reference",
        action="store_true",
        help="With --max-error-um, use the original contact search for comparison",
    )
    parser.set_defaults(func=hair_cloth.command)


def _snapshot(actor, clock, budget):
    """Capture numeric inputs by value, preserving shapes, dtypes and signed zero."""
    cloth = actor.panel
    arrays = (
        actor.packet.sim_guides,
        cloth.vertices,
        cloth.triangles,
        cloth.inverse_mass,
        cloth.pinned,
        cloth.thickness,
        actor.hair_accel,
        actor.cloth_accel,
        actor.hair_inverse_mass,
    )
    key = []
    for value in arrays:
        a = np.asarray(value)
        if a.dtype.kind not in "fiu":
            raise ValueError("expected numeric cast data")
        key.append((a.shape, a.dtype.str, a.tobytes()))
    return clock, budget, tuple(key)


class CheckedSession:
    """Last checked take, in memory only. Use one session per editing thread.

    A hit needs identical SI inputs, time settings and tolerance. The name
    identifies the actor but never substitutes for comparing the input bytes.
    No contact crosses actors. Returned arrays cannot modify stored results.
    """

    def __init__(self):
        self._last = {}

    def solve(self, actors, clock=Clock(), *, max_error_um=5):
        actors = list(actors)
        if not 1 <= len(actors) <= 256 or len({a.name for a in actors}) != len(actors):
            raise ValueError("expected 1 to 256 unique actor names")
        if max_error_um is None or not 0 <= max_error_um <= 1e9:
            raise ValueError("expected finite max_error_um")
        keys = {a.name: _snapshot(a, clock, max_error_um) for a in actors}
        reused = {
            name: self._last[name]
            for name, key in keys.items()
            if name in self._last and key == self._last[name][0]
        }
        dirty = [a for a in actors if a.name not in reused]
        fresh, reports = solve_cast(dirty, clock, max_error_um=max_error_um) if dirty else ({}, [])
        # Publish only after all changed actors pass. Drop previous versions
        # and removed actors; a changed batch size can change the chosen device.
        next_take = reused.copy()
        for name, row in fresh.items():
            next_take[name] = (keys[name], tuple(a.copy() for a in row))
        self._last = next_take
        result = {
            name: fresh[name] if name in fresh else tuple(a.copy() for a in reused[name][1])
            for name in keys
        }
        return result, dict(reused=list(reused), solved=list(fresh), batches=reports)
