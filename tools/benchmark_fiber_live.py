"""Compare warm solver time only, with full frame-by-frame parity checks."""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from astrally.movie.project import read_json
from astrally.surface.fiber_live import Fabric, controls
from astrally.surface.fiber_panel import compile_panel
from astrally.surface.fiber_session import Session
from astrally.surface.fiber_threadfit import Contact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pattern", type=Path)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--rounds", default=5, type=int, choices=range(1, 51))
    parser.add_argument("--contact", type=Path)
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--gap", type=float, default=0.003)
    parser.add_argument("--search", type=float, default=0.03)
    args = parser.parse_args()
    if bool(args.contact) != bool(args.upstream):
        parser.error("pair --contact with --upstream")
    job = compile_panel(args.pattern)
    session = Session.model_validate(read_json(args.recipe))
    dt = 1 / session.fps
    frames = list(controls(session.model_dump()))
    solvers = {k: Fabric(job, session.response, k) for k in ("numpy", "lispect")}
    if args.contact:
        for solver in solvers.values():
            solver.contact = Contact(
                solver, args.contact, args.upstream, session.frames, args.gap, args.search
            )
    for step in frames:
        for fabric in solvers.values():
            fabric.step(dt, **step)
        a, b = solvers.values()
        np.testing.assert_allclose(a.xyz, b.xyz, atol=1e-10, rtol=0)
        np.testing.assert_array_equal(a.damage, b.damage)
        if args.contact:
            np.testing.assert_array_equal(a.contact.keep, b.contact.keep)
            if a.contact.last != b.contact.last:
                raise ValueError("contact traces diverged")
    times = {key: [] for key in solvers}
    for i in range(args.rounds):
        for key in list(solvers)[:: (-1) ** i]:
            solver = solvers[key]
            solver.reset()
            start = time.perf_counter()
            for step in frames:
                solver.step(dt, **step)
            times[key].append((time.perf_counter() - start) * 1000 / len(frames))
    for solver in solvers.values():
        if solver.contact:
            solver.contact.close()
    ratio = np.median(times["numpy"]) / np.median(times["lispect"])
    print(
        json.dumps(
            dict(frames=len(frames), contact=bool(args.contact), ms_per_step=times, speedup=ratio),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
