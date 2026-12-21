"""Run unchanged on each checkout with the same interpreter and model cache."""

import argparse
import hashlib
import json
import statistics
import tempfile
from pathlib import Path
from time import perf_counter

import numpy as np
from PIL import Image

from astrally.finish import paint
from astrally.production.upscale import Upscaler


def measure(label, cycles, call, digest):
    samples = []
    reference = None
    for i in range(cycles + 1):
        start = perf_counter()
        result = call(i)
        elapsed = 1000 * (perf_counter() - start)
        current = digest(result)
        if i:
            if current != reference:
                raise ValueError("Inconsistent results")
            samples.append(elapsed)
        reference = current
    print(
        json.dumps(
            dict(
                case=label,
                median_ms=statistics.median(samples),
                samples_ms=samples,
                sha256=reference,
            )
        ),
        flush=True,
    )


def rgb(path):
    with Image.open(path) as im:
        return hashlib.sha256(im.tobytes()).hexdigest()


def benchmark_index(count, side, cycles):
    width = side * count + 1
    ink = np.zeros((width, width), np.uint8)
    ink[::side] = ink[:, ::side] = 255
    regions = {str(i): paint.Region(id=i, fill="f", ink="i") for i in range(1, count**2 + 1)}
    seeds = {
        k: [((r.id - 1) % count) * side + 1, ((r.id - 1) // count) * side + 1]
        for k, r in regions.items()
    }
    prev = paint.index(ink, 0, regions, seeds, {}, None)[0]

    def verify(labels):
        np.testing.assert_array_equal(labels, prev)
        return hashlib.sha256(labels.tobytes()).hexdigest()

    measure(
        f"index-{width}-{count**2}",
        cycles,
        lambda _: paint.index(ink, 0, regions, {}, {}, prev)[0],
        verify,
    )


def benchmark_image(device, cycles):
    engine = Upscaler(device)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "sample.png"
        with Image.open(Path("docs/assets/eyes-v1.png")) as im:
            im.crop((0, 0, 1472, 828)).resize((960, 540), Image.Resampling.BICUBIC).save(source)

        def scale(i):
            out = root / f"{i}.png"
            report = engine.run(source, out, "1920x1080")
            if report["pass_devices"] != [device]:
                raise ValueError("Wrong inference device")
            return out

        measure("rgb-2x-" + device, cycles, scale, rgb)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--device", choices=["cpu", "metal"], default="cpu")
    p.add_argument("--stress", action="store_true")
    args = p.parse_args()
    benchmark_image(args.device, 11)
    for cells, pitch in [(8, 128), (32, 32)]:
        benchmark_index(cells, pitch, 3)
    if args.stress:
        benchmark_index(100, 10, 3)
        benchmark_index(160, 8, 3)
