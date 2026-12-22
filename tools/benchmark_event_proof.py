"""Compare two trusted Astrally checkouts with the same Lispect and input plans."""

import argparse
import importlib
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import ModuleType

from astrally.direct import verify
from astrally.finish.storage import write
from astrally.movie.project import read_json, sha256


def baseline(folder):
    # A snapshot can contain only the changed modules. Resolve unchanged siblings locally.
    package = ModuleType("astrally.previous_direct")
    package.__path__ = [str(folder.resolve()), str(Path(verify.__file__).parent)]
    sys.modules[package.__name__] = package
    return importlib.import_module(package.__name__ + ".verify")


def dense(count):
    return dict(
        ticks_per_second=240,
        fps=60,
        shots=[
            dict(
                id="sequence",
                start=0,
                end=4 * count,
                segments=[dict(first=0, stop=count, until=4 * count, camera="A", source="a")],
            )
        ],
        exposures=[
            dict(frame=i, source="a", part="drawing", character="lead", cel=str(i))
            for i in range(count)
        ],
    )


def measure(root, path, before, executable, rounds):
    versions = dict(before=before, after=verify)
    timings = {name: [] for name in versions}
    evidence = {}
    for name, module in versions.items():
        out = root / f"{path.stem}-{name}"
        module.verify(path, out=out)
        evidence[name] = read_json(out / "report.json")
    for field in ("plan_sha256", "clocks", "events", "generated_trace_sha256"):
        if evidence["before"][field] != evidence["after"][field]:
            raise ValueError(f"Changed {field} on {path}")
    proofs = {}
    for run in range(rounds):
        for name in list(versions)[:: (-1 if run % 2 else 1)]:
            start = time.perf_counter()
            result = versions[name].verify(path, lispect=executable)
            timings[name].append(time.perf_counter() - start)
            proofs[name] = result["proof"]
            if (
                result["proof"]["status"] != "proved"
                or result["proof"]["program_sha256"] != evidence[name]["proof"]["program_sha256"]
            ):
                raise ValueError("Proof evidence changed")
    return dict(
        plan=path.name,
        sha256=sha256(path),
        clocks=result["clocks"],
        trace_sha256=evidence["after"]["generated_trace_sha256"],
        proof=proofs,
        seconds=timings,
        speedup=statistics.median(timings["before"]) / statistics.median(timings["after"]),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "baseline", type=Path, help="Trusted previous src/astrally/direct directory"
    )
    parser.add_argument("lispect", type=Path)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--frames", type=int, default=1800)
    args = parser.parse_args()
    if args.rounds < 1 or args.frames < 1:
        parser.error("Use positive rounds and frames")
    old = baseline(args.baseline)
    sky = Path(__file__).resolve().parents[1] / "examples/skychime-events.json"
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        path = root / "dense.json"
        write(path, dense(args.frames))
        for plan in (sky, path):
            print(json.dumps(measure(root, plan, old, args.lispect, args.rounds)), flush=True)


if __name__ == "__main__":
    main()
