"""Compare repeated native topology setup vs one per shot, with identical projection."""

import argparse
import json
import statistics
import tempfile
from pathlib import Path
from time import perf_counter

import numpy as np

from astrally.costume.threadfit import compile_engine, load_engine, pair, project

SETTINGS = (0.003, 0.03, 1.0, 4, 4)


def grid(size, radius):
    axis = np.linspace(-radius, radius, size, dtype=np.float32)
    x, y = np.meshgrid(axis, axis)
    xyz = np.stack((x, y, np.zeros_like(x)), axis=-1).reshape(-1, 3)
    i = (np.arange(size - 1)[:, None] * size + np.arange(size - 1)).ravel()
    tri = np.stack((i, i + 1, i + size + 1, i, i + size + 1, i + size), axis=-1)
    return xyz, tri.astype(np.int32).reshape(-1, 3)


def make_shot(size, count):
    i, it = grid(size, 0.7)
    o, ot = grid(size, 0.5)
    phase = np.linspace(0, 2 * np.pi, count)
    inner, outer = np.tile(i, (count, 1, 1)), np.tile(o, (count, 1, 1))
    inner[:, :, 2] = 0.008 * np.sin(i[:, 0] + phase[:, None])
    outer[:, :, 2] = -0.005 + 0.009 * np.sin(o[:, 1] * 10 + phase[:, None])
    return dict(
        inner_xyz=inner,
        outer_xyz=outer,
        inner_tri=it,
        outer_tri=ot,
        escape_xyz=np.tile(np.array([0, 0, 1], dtype=np.float32), (count, len(o), 1)),
        mobility=np.ones(len(o), dtype=np.float32),
    )


def run(engine, shot, reuse):
    out = np.empty_like(shot["outer_xyz"])
    residual = np.empty_like(out[0])
    start = perf_counter()

    def frame(handle, i):
        inner, outer, escape = (shot[k][i] for k in ("inner_xyz", "outer_xyz", "escape_xyz"))
        project(engine, handle, inner, outer, escape, shot["mobility"], SETTINGS, out[i])
        result = project(
            engine, handle, inner, out[i], escape, shot["mobility"], SETTINGS, residual
        )
        if result.blocked or result.degenerate or result.max_demand > 2e-6:
            raise ValueError(f"benchmark encountered a rejected solve at frame {i}")

    if reuse:
        with pair(engine, shot) as handle:
            for i in range(len(out)):
                frame(handle, i)
    else:
        for i in range(len(out)):
            with pair(engine, shot) as handle:
                frame(handle, i)
    return perf_counter() - start, out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--grid", type=int, default=20)
    parser.add_argument("--frames", type=int, default=48)
    args = parser.parse_args()
    shot = make_shot(args.grid, args.frames)
    times = {"per_frame_s": [], "per_shot_s": []}
    with tempfile.TemporaryDirectory() as directory:
        engine = load_engine(compile_engine(args.upstream, Path(directory)))
        for i in range(5):
            outputs = {}
            for reuse in (False, True) if i % 2 == 0 else (True, False):
                name = "per_shot_s" if reuse else "per_frame_s"
                dt, outputs[name] = run(engine, shot, reuse)
                times[name].append(dt)
            np.testing.assert_array_equal(outputs["per_frame_s"], outputs["per_shot_s"])
    base, candidate = (statistics.median(times[k]) for k in ("per_frame_s", "per_shot_s"))
    print(
        json.dumps(
            dict(
                grid=args.grid,
                frames=args.frames,
                identical=True,
                **times,
                median_ratio=base / candidate,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
