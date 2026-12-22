"""40 independent actors, full vs indexed 5 µm checks and isolated edits."""

import argparse
import json
import platform
import statistics
import time
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
from benchmark_hybrid import compare, make_cast, serial

from astrally.surface.hybrid import CheckedSession, Clock, solve_cast


def _timed(fn):
    start = time.perf_counter()
    result = fn()
    return (time.perf_counter() - start) * 1000, result


def _parity(rows, full):
    for key, (h, c, stats) in rows.items():
        a, b, baseline = full[key]
        np.testing.assert_array_equal(h, a)
        np.testing.assert_array_equal(c, b)
        # Statistics column 0 counts the actual narrowphase calls.
        np.testing.assert_array_equal(stats[:, 1:], baseline[:, 1:])


def _metrics(actors, rows, ref):
    data = compare(actors, rows, ref)
    data["packet_hair_max_um"] = max(
        float(
            np.linalg.norm(
                h.astype(np.float32).astype(float) - ref[name][0].astype(np.float32).astype(float),
                axis=-1,
            ).max()
        )
        * 1e6
        for name, (h, _, _) in rows.items()
    )
    if data["actors_over_5um"] or data["packet_hair_max_um"] > 5:
        raise ValueError("5 µm limit exceeded")
    return data


def _counts(reports):
    return dict(
        routes=[r["backend"] for r in reports],
        cpu_face_tests=sum(r.get("cpu_face_tests", 0) for r in reports),
        metal_face_tests=sum(r.get("metal_face_tests", 0) for r in reports),
        cpu_replacements=sum(
            entry["selected"] == "cpu"
            for r in reports
            for entry in r.get("comparison", {}).values()
        ),
    )


def trial(actors, clock, rounds):
    full, reports = solve_cast(actors, clock, max_error_um=5, full_reference=True)
    fast, filtered = solve_cast(actors, clock, max_error_um=5)
    _parity(fast, full)
    if _counts(filtered)["routes"] != ["cpu", "metal"]:
        raise RuntimeError("expected mixed Metal and CPU execution")
    reference = serial(actors, clock)
    cases = {"full": _counts(reports), "indexed": _counts(filtered)}
    for key, rows in (("full", full), ("indexed", fast)):
        cases[key]["accuracy"] = _metrics(actors, rows, reference)

    # The session holds only the previous take. Alternate between two
    # accelerations, forcing an actual solve on every timed edit.
    edit = [*actors[:-1], replace(actors[-1], hair_accel=(0.01, 0.0, -3.0))]
    edited_ref = {**reference, **serial(edit[-1:], clock)}
    session = CheckedSession()
    session.solve(actors, clock)
    times = {k: [] for k in ("full", "indexed", "one_edit")}
    for i in range(rounds):
        order = ("full", "indexed") if i % 2 == 0 else ("indexed", "full")
        for key in order:
            ms, (rows, _) = _timed(
                lambda full_search=key == "full": solve_cast(
                    actors, clock, max_error_um=5, full_reference=full_search
                )
            )
            times[key].append(ms)
            _parity(rows, full)
        inputs, ref = (actors, reference) if i % 2 else (edit, edited_ref)
        ms, (rows, info) = _timed(lambda items=inputs: session.solve(items, clock))
        if len(info["reused"]) != 39 or info["solved"] != [actors[-1].name]:
            raise ValueError("unexpected invalidation")
        times["one_edit"].append(ms)
        cases.setdefault("one_edit", dict(reused=39, solved=1, accuracy=[]))["accuracy"].append(
            _metrics(inputs, rows, ref)
        )
    medians = {k: statistics.median(v) for k, v in times.items()}
    return dict(
        device=filtered[-1]["device"],
        cases=cases,
        ms=times,
        median_ms=medians,
        speedup=medians["full"] / medians["indexed"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=6, choices=range(2, 31))
    args = parser.parse_args()
    clock = Clock()
    actors = make_cast(8, False) + make_cast(32, True)
    data = dict(
        macos=platform.mac_ver()[0],
        python=platform.python_version(),
        numpy=np.__version__,
        rounds=args.rounds,
        actors=len(actors),
        clock=asdict(clock),
    )
    for name in ("generated", "packet"):
        if name == "packet":
            actors = [
                replace(
                    a, packet=replace(a.packet, sim_guides=a.packet.sim_guides.astype(np.float32))
                )
                for a in actors
            ]
        data[name] = trial(actors, clock, args.rounds)
        print(name, data[name]["median_ms"], data[name]["speedup"], flush=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
