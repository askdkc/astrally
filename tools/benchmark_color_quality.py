"""Compare exact RGBA8 counts on the same decoded frame and PNG file."""

import argparse
import json
import struct
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
from PIL import Image

from astrally.production import color_quality as quality


def scalar(rgba):
    visible = black = white = ceiling = 0
    for r, g, b, a in struct.iter_unpack("4B", rgba):
        if a:
            visible += 1
            black += r == g == b == 0
            white += r == g == b == 255
            ceiling += r == 255 or g == 255 or b == 255
    return visible, black, white, ceiling


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frame", type=Path, help="Optional RGB(A)8 PNG instead of seeded UHD")
    parser.add_argument("--repeat", type=int, default=7)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("Use at least one repetition")
    if args.frame:
        with Image.open(args.frame) as image:
            rgba = image.convert("RGBA").tobytes()
    else:
        data = np.random.default_rng(41).integers(0, 256, (2160, 3840, 4), np.uint8)
        data[::31, :, :3] = 0
        data[::43, :, :3] = 255
        rgba = data.tobytes()

    start = perf_counter()
    backend, expected = quality.counts(rgba)
    first_ms = (perf_counter() - start) * 1000
    if backend != "lispect":
        raise RuntimeError("Benchmark requires Lispect, Z3 and Clang")

    def read_png():
        result = quality.inspect_png(args.frame)
        return tuple(result[k] for k in ("visible", "true_black", "true_white", "any_255"))

    methods = {
        "python": lambda: scalar(rgba),
        "numpy": lambda: quality._numpy_counts(rgba),
        "lispect": lambda: quality.counts(rgba)[1],
    }
    if args.frame:
        methods["png_lispect"] = read_png
    times = {k: [] for k in methods}
    for i in range(args.repeat + 1):
        for name in methods if i % 2 else reversed(methods):
            start = perf_counter()
            actual = methods[name]()
            elapsed = perf_counter() - start
            if actual != expected:
                raise RuntimeError(f"{name} mismatch: {actual} vs {expected}")
            if i:
                times[name].append(elapsed * 1000)
    ms = {k: median(values) for k, values in times.items()}
    print(
        json.dumps(
            dict(
                pixels=len(rgba) // 4,
                counts=expected,
                repeat=args.repeat,
                first_lispect_ms=first_ms,
                median_ms=ms,
                speedup_vs_numpy=ms["numpy"] / ms["lispect"],
                speedup_vs_python=ms["python"] / ms["lispect"],
                samples_ms=times,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
