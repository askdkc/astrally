"""Compare exact temporal part statistics and the full saved-take inspection."""

import argparse
import json
import os
import platform
import statistics
import tempfile
import tracemalloc
from functools import partial
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from astrally import lispect
from astrally.direct import temporal_parts as parts
from astrally.direct import temporal_quality
from astrally.direct.temporal import _archive
from astrally.movie.project import sha256


def sample(width, height, count):
    """Overlapping ellipses, a large base, and a partial pose change."""
    ids = {f"part{i}": i for i in range(1, count + 1)}
    rng = np.random.default_rng(734)
    palette = rng.integers(0, 256, (count + 1, 4), np.uint8)
    palette[:, 3] = 255
    palette[0] = 0
    centers = rng.uniform(0.2, 0.8, (count - 1, 2)) * (width, height)
    radius = height * 0.35 / np.sqrt(count)

    def pose(shift):
        image = Image.new("I", (width, height))
        pen = ImageDraw.Draw(image)
        pen.ellipse((width // 6, 0, 5 * width // 6, height - 1), fill=1)
        for i, (x, y) in enumerate(centers, 2):
            x += shift if i % 2 else 0
            pen.ellipse((x - radius, y - radius, x + radius, y + radius), fill=i)
        obj = np.asarray(image, dtype=np.uint32)
        return obj, palette[obj]

    return ids, pose(0), pose(3)


def save_take(root, ids, a, b):
    (root / "temporal").mkdir()
    (root / "frames").mkdir()
    rows = []
    for i, (obj, rgba) in enumerate((a, a, b)):
        png = root / "frames" / f"frame-{i:06d}.png"
        npz = root / "temporal" / png.with_suffix(".npz").name
        Image.fromarray(rgba).save(png)
        _archive(
            npz,
            tick_120=i * 2,
            object_id=obj,
            backward_px=np.zeros((*obj.shape, 2), np.float32),
            occlusion=np.ones_like(obj, bool) if not i else obj != a[0],
            line_art=obj > 1,
        )
        rows.append(
            dict(
                frame=i,
                kind="rig",
                joints={},
                sha256=sha256(png),
                temporal=dict(sha256=sha256(npz)),
            )
        )
    report = dict(
        part_ids=ids,
        cuts=[],
        interpolated_frames=0,
        fps=60,
        start=0,
        endExclusive=len(rows),
        frames=rows,
        size=a[0].shape[::-1],
        quality=dict(repeated_frames=[1]),
    )
    (root / "report.json").write_text(json.dumps(report))


def compare(baseline, candidate, rounds, *, memory=False):
    expected = baseline()
    if candidate() != expected:
        raise ValueError("Warmup mismatch")
    samples = {"numpy": [], "lispect": []}
    calls = [("numpy", baseline), ("lispect", candidate)]
    for _ in range(rounds):
        for name, call in calls:
            start = perf_counter_ns()
            result = call()
            samples[name].append((perf_counter_ns() - start) / 1e6)
            if result != expected:
                raise ValueError(f"{name} result mismatch")
        calls.reverse()
    med = {k: statistics.median(v) for k, v in samples.items()}
    report = dict(ms=samples, median_ms=med, speedup=med["numpy"] / med["lispect"])
    if memory:
        peak = {}
        for name, call in calls:
            tracemalloc.start()
            try:
                result = call()
                peak[name] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            if result != expected:
                raise ValueError("Memory trial mismatch")
        report.update(
            peak_traced_bytes=peak,
            visible=len(expected),
            changed=sum(changed for _, changed in expected.values()),
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--parts", type=int, nargs="+", default=[8, 64, 128])
    args = parser.parse_args()
    if args.rounds < 5 or not 1 <= min(args.parts) <= max(args.parts) <= 256:
        parser.error("Use at least five rounds and 1–256 parts")
    if not all(1 <= v <= 16384 for v in (args.width, args.height)):
        parser.error("Use 1–16384 pixels per axis")
    exe = lispect.compiler()
    report = dict(
        **vars(args),
        python=platform.python_version(),
        numpy=np.__version__,
        platform=platform.platform(),
        compiler=exe,
        compiler_version=lispect.version(exe) if exe else None,
        compiler_sha256=sha256(Path(exe)) if exe else None,
    )
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        with patch.dict(os.environ, ASTRALLY_METAL_HOME=str(root / "cache")):
            start = perf_counter_ns()
            if parts._kernel() is None:
                raise RuntimeError("Verified temporal kernel required")
            report["cold_load_ms"] = (perf_counter_ns() - start) / 1e6
        baseline = parts._numpy_parts
        with patch.object(parts, "_numpy_parts", side_effect=RuntimeError("Unexpected fallback")):
            for n in args.parts:
                ids, a, b = sample(args.width, args.height, n)
                for name, current in [("hold", (a[0].copy(), a[1].copy())), ("motion", b)]:
                    inputs = ids, *current, *a
                    report[f"{n}_{name}"] = compare(
                        partial(baseline, *inputs),
                        partial(parts.part_stats, *inputs),
                        args.rounds,
                        memory=True,
                    )
            save_take(root, ids, a, b)

            def inspect_numpy():
                with patch.object(temporal_quality, "scanner", lambda visits: baseline):
                    return temporal_quality.measure(root)

            report[f"{n}_three_frame_measure"] = compare(
                inspect_numpy, partial(temporal_quality.measure, root), args.rounds
            )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
