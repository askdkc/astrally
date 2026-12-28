"""Time complete review operations, alternating identical inputs across backends."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from PIL import Image

from astrally.direct import review_pixels
from astrally.direct.shot import Asset
from astrally.harness import comparison
from astrally.movie.project import read_json, sha256
from astrally.production import fit, line_detail
from astrally.production.board import Panel

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def paired(operation, rounds, *, difference_only=False):
    disabled = "difference" if difference_only else "library"
    timings = {"reference": [], "lispect": []}
    for i in range(rounds):
        results = {}
        for name in timings if i % 2 == 0 else reversed(timings):
            context = (
                patch.object(review_pixels, disabled, lambda *args: None)
                if name == "reference"
                else nullcontext()
            )
            with context:
                start = perf_counter_ns()
                results[name] = operation()
                timings[name].append((perf_counter_ns() - start) / 1e6)
        if results["reference"] != results["lispect"]:
            raise RuntimeError(f"Review mismatch on round {i + 1}")
    ms = {name: median(values) for name, values in timings.items()}
    return dict(median_ms=ms, speedup=ms["reference"] / ms["lispect"], trials_ms=timings)


def benchmark(rounds, device):
    head = EXAMPLES / "marcus-head-scan"
    front, side = head / "front.png", head / "three-quarter.png"
    clip = EXAMPLES / "gait/runway-s1.mp4"
    other = EXAMPLES / "gait/runway-s2.mp4"
    start = perf_counter_ns()
    if review_pixels.library() is None:
        raise RuntimeError("Need Lispect, Z3 and Clang")
    load_ms = (perf_counter_ns() - start) / 1e6
    a = Image.open(front).convert("RGBA")
    b = Image.open(side).convert("RGBA").resize(a.size)
    if review_pixels.moments(a, b) is None:
        raise RuntimeError("Native moments unavailable")
    if review_pixels.difference(a, b) is None:
        raise RuntimeError("Native RGBA comparison unavailable")
    panel = Panel(
        id="fixture",
        role="detail",
        image=Asset(file=front.name, sha256=sha256(front)),
        direction="Timing fixture",
        preserve=["Dimensions"],
    )

    def video():
        with TemporaryDirectory() as tmp:
            try:
                report = comparison.compare(clip, other, Path(tmp), "timing")
                folder = Path(report["report"]).parent
            except comparison.MismatchError as exc:
                # A mismatch between two different clips is a valid timing sample.
                folder = exc.path.parent
            return read_json(folder / "report.json"), sorted(
                sha256(p) for p in folder.glob("*.png")
            )

    with TemporaryDirectory() as tmp:
        capture = Path(tmp) / "capture.png"
        b.save(capture)

        def panel_review():
            with TemporaryDirectory(dir=tmp) as work:
                out = Path(work) / "review"
                row = fit._compare(head, panel, capture, out, device=device)
                return row, {p.name: sha256(p) for p in out.iterdir()}

        # compare() normally selects Metal automatically.
        cpu = patch.object(comparison, "available", lambda: False)
        with cpu if device == "cpu" else nullcontext():
            return dict(
                rounds=rounds,
                device=device,
                metal_enabled=comparison.available(),
                build_or_load_ms=load_ms,
                sources={p.name: sha256(p) for p in (front, side, clip, other)},
                rgba_mask=paired(lambda: fit._difference(a, b), rounds, difference_only=True),
                panel_mask_change=paired(panel_review, rounds, difference_only=True),
                frame_ssim=paired(lambda: comparison.similarity(a, b, device=device), rounds),
                line_detail=paired(lambda: line_detail.measure_lines(a, b, device), rounds),
                panel_with_png=paired(panel_review, rounds),
                video_with_decode=paired(video, rounds),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--device", choices=["cpu", "auto"], default="cpu")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("Expected positive rounds")
    print(json.dumps(benchmark(args.rounds, args.device), indent=2))
