"""Compare both RGB scanners on the same decoded bytes, excluding I/O and compilation."""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

from astrally.direct.muse_rgb import scanner
from astrally.movie.project import sha256
from astrally.reference_video.media import local_input, probe, stream_rgb


def benchmark(path):
    source = local_input(path)
    digest = sha256(path)
    meta, _ = probe(source)
    kernels = {name: scanner(name) for name in ("numpy", "lispect")}
    times = dict.fromkeys(kernels, 0)
    previous = None
    frames = range(meta["decoded_frames"])
    for i, image in enumerate(stream_rgb(source, meta["video"]["index"], frames)):
        current = image.tobytes()
        if not i:
            previous = current
            for kernel in kernels.values():
                kernel(current, current)
        results = {}
        for name in reversed(kernels) if i % 2 else kernels:
            kernel = kernels[name]
            start = perf_counter_ns()
            results[name] = kernel(current, previous)
            times[name] += perf_counter_ns() - start
        if results["lispect"] != results["numpy"]:
            raise ValueError(f"Mismatched decoded frame {i}")
        previous = current
    if digest != sha256(path):
        raise ValueError("Input changed")
    return dict(
        source_sha256=digest,
        frames=len(frames),
        scan_ns=times,
        speedup=times["numpy"] / times["lispect"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    print(json.dumps(benchmark(parser.parse_args().video), indent=2))
