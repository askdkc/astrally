"""Time the real finish CLI from a pinned picture edit through decoded verification."""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import read_json, sha256


def run(
    recipe,
    root,
    *,
    profile="h264",
    reference=None,
    source=None,
    world=None,
    metal=False,
    color_device=None,
):
    root.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    if source:
        if not (source / "astrally/cli.py").is_file():
            raise ValueError("Expected a checkout's src directory")
        env["PYTHONPATH"] = str(source.resolve())
    pins = {str(recipe): sha256(recipe)}
    if world:
        original = read_json(world)["original_video"]
        pins[str(world)] = sha256(world)
        pins[str((world.parent / original["file"]).resolve())] = original["sha256"]
    if reference:
        pins[str(reference / "report.json")] = sha256(reference / "report.json")

    def check():
        for path, digest in pins.items():
            if sha256(Path(path)) != digest:
                raise ValueError(f"Changed source: {path}")

    check()
    take, package = root / "take", root / "package"
    times = {}
    report = {
        "inputs": pins,
        "profile": profile,
        "conversion": "lispect-metal" if metal else "cpu",
        "seconds": times,
        "python": sys.version,
        "source": str(source) if source else None,
        "verified": False,
    }

    def save():
        (root / "benchmark.json").write_text(json.dumps(report, indent=2) + "\n")

    save()
    for op, params in [
        ("render", [recipe, take]),
        ("encode", [take, package, "--profile", profile]),
        ("verify", [take, package]),
    ]:
        command = [sys.executable, "-m", "astrally.cli", "--json", "finish", op, *params]
        if op == "encode" and metal:
            command.extend(["--device", "metal"])
        if op in ("render", "verify") and color_device:
            command.extend(["--color-quality", color_device])
        with (root / (op + ".log")).open("xb") as log:
            begin = time.perf_counter()
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
            times[op] = time.perf_counter() - begin
        save()
        if result.returncode:
            error = (root / (op + ".log")).read_text(errors="replace")
            raise RuntimeError(f"{op} exited {result.returncode}: {error[-2000:]}")
        print(root.name, op, times[op], flush=True)
    job = read_json(take / "report.json")
    if color_device:
        colors = read_json(root / "verify.log")["profiles"][profile]["color_quality"]
        report["color_quality"] = dict(source=job["color_quality"], delivery=colors)
    if job["proxy"] or job["unexpected"] or job["reused"]:
        raise ValueError("Expected a fresh, complete, unflagged master")
    if reference:
        base = read_json(reference / "report.json")
        if set(base["outputs"]) != set(job["outputs"]):
            raise ValueError("Different master file set")
        for name, entry in job["outputs"].items():
            if entry["sha256"] != base["outputs"][name]["sha256"]:
                raise ValueError(f"Master mismatch: {name}")
        report["matched_outputs"] = len(job["outputs"])
    check()
    report.update(
        total=sum(times.values()),
        frames=job["frames"],
        size=job["size"],
        fps=job["fps"],
        samples=job["audio"]["samples"],
        verified=True,
        encoded=read_json(package / "report.json")["profiles"][profile]["sha256"],
    )
    save()
    return report


def paired(recipe, root, baseline, count, **options):
    """Interleave fresh CLI jobs, retaining measurements and hashes, not duplicate films."""
    if count < 5:
        raise ValueError("Run at least five pairs")
    root.mkdir(parents=True, exist_ok=False)
    sources = {"old": baseline, "new": options.pop("source") or Path("src")}
    results = {key: [] for key in sources}
    expected = None
    for i in range(count):
        for key in list(sources)[:: (-1) ** i]:
            label = f"{i + 1}-{key}"
            with TemporaryDirectory(dir=root) as temp:
                path = Path(temp) / label
                settings = dict(options)
                if key == "old":
                    settings["metal"] = False
                report = run(recipe, path, source=sources[key], **settings)
                master = read_json(path / "take/report.json")
                hashes = {k: v["sha256"] for k, v in master["outputs"].items()}
                hashes["encoded"] = report["encoded"]
                record = dict(**report, hashes=hashes, source_inputs=master["inputs"])
                (root / f"{label}.json").write_text(json.dumps(record, indent=2) + "\n")
                signature = hashes, master["inputs"], report["inputs"]
                if expected is None:
                    expected = signature
                if signature != expected:
                    raise ValueError(f"Different inputs or output bytes for {label}")
                results[key].append(report["total"])
    medians = {key: statistics.median(times) for key, times in results.items()}
    summary = dict(seconds=results, medians=medians, speedup=medians["old"] / medians["new"])
    (root / "result.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("recipe", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--source", type=Path, help="Trusted checkout's src folder")
    p.add_argument("--baseline", type=Path, help="Trusted previous src folder for paired runs")
    p.add_argument("--pairs", type=int, default=5)
    p.add_argument("--reference", type=Path, help="Reference take to match byte for byte")
    p.add_argument("--world", type=Path, help="Associated world with an original_video pin")
    p.add_argument("--profile", default="h264")
    p.add_argument(
        "--color-quality",
        choices=("cpu", "metal"),
        help="Audit every eligible source and delivery frame on a selected backend",
    )
    p.add_argument(
        "--metal", action="store_true", help="Use Metal display conversion on the candidate"
    )
    a = p.parse_args()
    options = dict(
        source=a.source,
        reference=a.reference,
        world=a.world,
        profile=a.profile,
        metal=a.metal,
        color_device=a.color_quality,
    )
    if a.baseline:
        result = paired(a.recipe, a.out, a.baseline, a.pairs, **options)
    else:
        result = run(a.recipe, a.out, **options)
    print(json.dumps(result))
