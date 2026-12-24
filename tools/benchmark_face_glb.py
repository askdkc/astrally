"""Run complete cold-process GLB replays and preserve every timing and verdict."""

import argparse
import json
import os
import statistics
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def run(binary, capture, registrations, operation):
    with TemporaryDirectory() as tmp:
        args = [binary, operation, capture, *registrations]
        env = dict(os.environ, TMPDIR=tmp)
        start = time.perf_counter()
        result = subprocess.run(args, capture_output=True, text=True, env=env)
        seconds = time.perf_counter() - start
    verify = operation == "--verify"
    if result.returncode != int(verify):
        raise RuntimeError(result.stderr or f"Unexpected exit {result.returncode}")
    data = json.loads(result.stdout)
    if (
        data["provenance_verified"] != verify
        or data["directions"] != 8 * len(registrations)
        or data["art_approved"]
        or data["passed"]
    ):
        raise ValueError("Unexpected GLB study result")
    return dict(data, wall_seconds=seconds, exit=result.returncode)


def benchmark(binary, registrations, folder, repeats, baseline):
    folder.mkdir(parents=True, exist_ok=False)
    evidence = folder / "evidence"
    initial = run(binary, evidence, registrations, "--capture")
    (folder / "capture.json").write_text(json.dumps(initial, indent=2))
    original = [a["record_sha256"] for a in initial["actors"]]
    records = []
    for i in range(repeats):
        row = run(binary, evidence, registrations, "--verify")
        if original != [a["record_sha256"] for a in row["actors"]]:
            raise ValueError("Evidence changed")
        (folder / f"verify-{i + 1}.json").write_text(json.dumps(row, indent=2))
        records.append(row["wall_seconds"])
        print(i + 1, records[-1], flush=True)
    summary = dict(
        wall_seconds=records,
        median=statistics.median(records),
        capture=initial["wall_seconds"],
        directions=initial["directions"],
        engine_sha256=initial["engine_sha256"],
    )
    if baseline:
        cpu = json.loads(baseline.read_text())
        pins = [
            json.loads((evidence / str(i) / "record.json").read_text())
            for i in range(len(registrations))
        ]
        for i, pin in enumerate(pins):
            prev = Path(cpu["manifests"][i]).parent / "registration.json"
            old = json.loads(prev.read_text())
            new = json.loads(registrations[i].read_text())
            del old["source"], new["source"]
            if old != new or pin["actor"] != old["actor"]:
                raise ValueError("Different registration, cannot compare timings")
        summary.update(
            previous=cpu["median_cpu"],
            target_seconds=cpu["median_cpu"] / 500,
            speedup=cpu["median_cpu"] / summary["median"],
        )
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("binary", type=Path)
    p.add_argument("registrations", type=Path, nargs="+")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--baseline", type=Path)
    args = p.parse_args()
    if args.repeats < 1 or len(args.registrations) > 2:
        p.error("Expected one or two registrations and at least one replay")
    benchmark(args.binary.resolve(), args.registrations, args.out, args.repeats, args.baseline)
