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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pattern", type=Path)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--rounds", default=5, type=int, choices=range(1, 51))
    args = parser.parse_args()
    job = compile_panel(args.pattern)
    session = Session.model_validate(read_json(args.recipe))
    dt = 1 / session.fps
    frames = list(controls(session.model_dump()))
    solvers = {k: Fabric(job, session.response, k) for k in ("numpy", "lispect")}
    for step in frames:
        for fabric in solvers.values():
            fabric.step(dt, **step)
        a, b = solvers.values()
        np.testing.assert_allclose(a.xyz, b.xyz, atol=1e-10, rtol=0)
        np.testing.assert_array_equal(a.damage, b.damage)
    times = {key: [] for key in solvers}
    for i in range(args.rounds):
        for key in list(solvers)[:: (-1) ** i]:
            solver = solvers[key]
            solver.reset()
            start = time.perf_counter()
            for step in frames:
                solver.step(dt, **step)
            times[key].append((time.perf_counter() - start) * 1000 / len(frames))
    ratio = np.median(times["numpy"]) / np.median(times["lispect"])
    print(json.dumps(dict(frames=len(frames), ms_per_step=times, speedup=ratio), indent=2))


if __name__ == "__main__":
    main()
