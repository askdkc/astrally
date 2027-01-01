"""Compare against an installed reference-score checkout, with no network or production jobs."""

import argparse
import json
import statistics
import time
from pathlib import Path

import numpy as np
from PIL import Image
from refscore import whole

from astrally.direct import reference_kernel
from astrally.production import line_detail, registered_layers
from astrally.production import reference_score as score


def run(ideal, candidates):
    # Both measurements start with decoded arrays. Time the reference build separately.
    start = time.perf_counter()
    reference = score.Reference(ideal, 1)
    art = Image.fromarray(ideal).convert("RGBA")
    preparation = time.perf_counter() - start
    source = ideal.astype(float) / 255
    baseline, current, proofs, scores = [], [], [], []
    for candidate in candidates:
        pixels = candidate.astype(float) / 255
        capture = Image.fromarray(candidate).convert("RGBA")
        start = time.perf_counter()
        expected, *_ = whole.measure(source, pixels)
        baseline.append(time.perf_counter() - start)
        start = time.perf_counter()
        actual = reference.compare(candidate)
        actual["registration"] = registered_layers.measure(art, capture)
        current.append(time.perf_counter() - start)
        start = time.perf_counter()
        score.grade(actual, 950000)
        proofs.append(time.perf_counter() - start)
        layer = actual["registration"]
        if layer["changed_pixels"] != np.count_nonzero(np.any(ideal != candidate, axis=-1)):
            raise ValueError("Changed RGBA mismatch count")
        if layer["line_ppm"] != int(
            line_detail.measure_lines(art, capture, "cpu")["score"] * 1_000_000
        ):
            raise ValueError("Changed line score")
        np.testing.assert_allclose(whole.mean(expected), actual["overall"], atol=1e-9, rtol=0)
        for a, b in zip(expected, actual["regions"], strict=True):
            for k, v in a.items():
                if isinstance(v, float):
                    np.testing.assert_allclose(v, b[k], atol=1e-9, rtol=0)
                elif v != b[k]:
                    raise ValueError(f"Changed region {k}")
        scores.append(actual["overall"])
    old, new = map(statistics.median, (baseline, current))
    return dict(
        rounds=len(current),
        backend=layer["backend"],
        overall=scores,
        prepare_s=preparation,
        baseline_median_s=old,
        measured_median_s=new,
        proof_median_s=statistics.median(proofs),
        warm_speedup=old / new,
        batch_speedup=sum(baseline) / (preparation + sum(current)),
        batch_with_proofs_speedup=sum(baseline) / (preparation + sum(current) + sum(proofs)),
    )


def chart(level):
    pixels = np.full((800, 640, 3), 245, np.uint8)
    pixels[100:700, 80:560] = (45, 80, 145)
    pixels[300:500, 250:390] = (230, 173, 68)
    pixels[200:224, 180:204, 2] = level
    return pixels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, help="Upstream samples/ directory")
    args = parser.parse_args()

    def image(name):
        with Image.open(args.samples / (name + ".jpg")) as src:
            return np.array(src.convert("RGB"))

    print(
        json.dumps(
            dict(
                native=reference_kernel.library() is not None,
                upstream_samples=run(image("ref"), [image("before"), image("after")] * 5),
                local_color=run(chart(145), [chart(145 + i) for i in range(30, 0, -3)]),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
