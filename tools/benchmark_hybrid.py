"""Matched independent casts. Time validation, packing, dispatch, audit and readback."""

import argparse
import json
import platform
import statistics
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from astrally.direct.contact import native_step
from astrally.surface import groom_ir, hair_cloth
from astrally.surface.hybrid import Actor, Clock, solve_cast


def make_cast(count, dense):
    g, p, scale = (32, 16, 3) if dense else (4, 6, 1)
    profile = groom_ir.normalize_profile(
        dict(guide_points=p, length_mm=130.0, diameter_mm=0.25, curl=0.25)
    )
    packet = groom_ir.generate(profile, styles=2, simulations=g, strands=2 * g)
    data = hair_cloth.demo_panel(packet)
    vertices = np.array(data["vertices_m"])
    lo, hi = vertices.min(0), vertices.max(0)
    w, h = 6 * scale, 8 * scale
    data["vertices_m"] = [
        [x, y, lo[2]] for y in np.linspace(lo[1], hi[1], h) for x in np.linspace(lo[0], hi[0], w)
    ]
    data["pins"] = list(range(w * (h - 1), w * h))
    data["triangles"] = [
        tri
        for j in range(h - 1)
        for i in range(j * w, j * w + w - 1)
        for tri in ([i, i + 1, i + w], [i + 1, i + w + 1, i + w])
    ]
    panel = hair_cloth.cloth_data(data)
    return [Actor(f"{g}-{i}", packet, panel, (0.0, 0.0, -3.5 + 0.002 * i)) for i in range(count)]


def serial(actors, clock):
    results = {}
    for actor in actors:
        rows = list(
            hair_cloth.simulate(
                actor.packet,
                actor.panel,
                **asdict(clock),
                hair_accel=actor.hair_accel,
                cloth_accel=actor.cloth_accel,
                hair_inverse_mass=actor.hair_inverse_mass,
                guides_only=True,
                step_factory=native_step,
            )
        )[1:]
        results[actor.name] = (
            np.stack([row[0].reshape(-1, 3) for row in rows]),
            np.stack([row[1] for row in rows]),
        )
    return results


def compare(actors, actual, reference):
    peaks = []
    for actor in actors:
        h, c, _ = actual[actor.name]
        rest = actor.packet.sim_guides[..., :3]
        roots = h.reshape(len(h), *rest.shape)[:, :, :2]
        pins = actor.panel.pinned
        np.testing.assert_array_equal(roots, np.broadcast_to(rest[:, :2], roots.shape))
        np.testing.assert_array_equal(
            c[:, pins], np.broadcast_to(actor.panel.vertices[pins], c[:, pins].shape)
        )
        peaks.append(
            [
                float(np.linalg.norm(a - b, axis=-1).max())
                for a, b in zip((h, c), reference[actor.name], strict=True)
            ]
        )
    return dict(
        hair_max_um=max(p[0] for p in peaks) * 1e6,
        cloth_max_um=max(p[1] for p in peaks) * 1e6,
        actors_over_5um=sum(max(p) > 5e-6 for p in peaks),
        contacts=sum(int(s[:, 1].sum()) for _, _, s in actual.values()),
    )


def trial(actors, clock, rounds):
    options = {
        "cpu": dict(backend="cpu"),
        "metal": dict(backend="metal"),
        "auto": dict(),
        "checked": dict(max_error_um=5),
    }
    warm = {k: solve_cast(actors, clock, **v) for k, v in options.items()}
    ref = serial(actors, clock)
    metrics = {k: compare(actors, rows, ref) for k, (rows, _) in warm.items()}
    if max(metrics["cpu"][key] for key in ("hair_max_um", "cloth_max_um")) > 1e-6:
        raise ValueError("native batch diverged from standalone C++")
    if metrics["checked"]["actors_over_5um"]:
        raise ValueError("reference gate failed")
    routes = [r["backend"] for r in warm["auto"][1]]
    for r in warm["auto"][1]:
        for name in r["names"]:
            for actual, forced in zip(
                warm["auto"][0][name], warm[r["backend"]][0][name], strict=True
            ):
                np.testing.assert_array_equal(actual, forced)
    selected = [
        entry["selected"] for r in warm["checked"][1] for entry in r.get("comparison", {}).values()
    ]
    times = {k: [] for k in options}
    keys = list(options)
    for i in range(rounds):
        j = i % len(keys)
        for key in keys[j:] + keys[:j]:
            start = time.perf_counter()
            rows, reports = solve_cast(actors, clock, **options[key])
            times[key].append(1000 * (time.perf_counter() - start))
            for name in rows:
                for actual, baseline in zip(rows[name], warm[key][0][name], strict=True):
                    np.testing.assert_array_equal(actual, baseline)
    return dict(
        count=len(actors),
        clock=asdict(clock),
        routes=routes,
        checked_cpu_replacements=selected.count("cpu"),
        device=warm["metal"][1][0]["device"],
        cpu=warm["cpu"][1][0]["device"],
        ms=times,
        median_ms={k: statistics.median(t) for k, t in times.items()},
        metrics=metrics,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4, choices=range(1, 31))
    args = parser.parse_args()
    cases = {}
    for label, actors, clock in [
        ("light-1", make_cast(1, False), Clock()),
        ("light-32", make_cast(32, False), Clock()),
        ("dense-1", make_cast(1, True), Clock()),
        ("dense-8", make_cast(8, True), Clock()),
        ("dense-32", make_cast(32, True), Clock()),
        ("mixed-40", make_cast(8, False) + make_cast(32, True), Clock()),
        ("dense-32-fine", make_cast(32, True), Clock(substeps=6, iterations=8)),
    ]:
        case = trial(actors, clock, args.rounds)
        cases[label] = case
        print(
            label, case["median_ms"], case["routes"], case["checked_cpu_replacements"], flush=True
        )
    with args.output.open("x") as stream:
        json.dump(
            dict(
                macos=platform.mac_ver()[0],
                python=platform.python_version(),
                numpy=np.__version__,
                rounds=args.rounds,
                cases=cases,
            ),
            stream,
            indent=2,
            allow_nan=False,
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
