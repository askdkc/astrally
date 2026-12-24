"""Cold end-to-end replay of host-registered v2 manifests on macOS."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def run(manifests, metal):
    args = [sys.executable, "-B", "-m", "astrally.cli", "face-to-face", str(manifests[0])]
    if metal:
        args.extend(["--metal-check", *map(str, manifests[1:])])
    with TemporaryDirectory() as tmp:
        env = dict(os.environ, TMPDIR=tmp, ASTRALLY_METAL_HOME=str(Path(tmp) / "build"))
        start = time.perf_counter()
        result = subprocess.run(args, capture_output=True, text=True, env=env)
        elapsed = time.perf_counter() - start
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr[-1500:])
    raw = json.loads(result.stdout)
    reports = raw["reports"] if metal else [raw]
    if (
        len(reports) != len(manifests)
        or any(not r["provenance_verified"] or len(r["views"]) != 8 for r in reports)
        or result.returncode != int(not all(r["passed"] for r in reports))
    ):
        raise ValueError("Incomplete replay or inconsistent exit status")
    return elapsed, raw


def measure(paths, out, repeats):
    out.mkdir(parents=True, exist_ok=False)
    results = []
    for i in range(repeats):
        folder = out / str(i)
        folder.mkdir()
        baseline = []
        reference = []
        for j, path in enumerate(paths):
            elapsed, report = run([path], False)
            baseline.append(elapsed)
            reference.append(report)
            (folder / f"cpu-{j}.json").write_text(json.dumps(report, indent=2))
        elapsed, batch = run(paths, True)
        (folder / "metal.json").write_text(json.dumps(batch, indent=2))
        if batch["reports"] != reference:
            raise ValueError(f"Result mismatch in {folder}")
        row = dict(
            cpu_seconds=baseline,
            serial=sum(baseline),
            batch=elapsed,
            speedup=sum(baseline) / elapsed,
        )
        results.append(row)
        print(json.dumps(row), flush=True)
    serial = statistics.median(row["serial"] for row in results)
    native = statistics.median(row["batch"] for row in results)
    summary = dict(
        manifests=list(map(str, paths)),
        runs=results,
        median_cpu=serial,
        median_batch=native,
        speedup=serial / native,
        target_seconds=serial / 500,
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repeats", default=3, type=int)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    measure(args.manifests, args.out, args.repeats)
