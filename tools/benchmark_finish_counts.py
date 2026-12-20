"""Compare finish pixel counters and three-frame renders, checking every result."""

import json
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

import numpy as np

from astrally.finish import counts, render
from astrally.finish.composite import save_exr
from astrally.movie.project import sha256


def original(frame, half):
    rgb = frame[..., :3]
    return int(np.any((rgb < 0) | (rgb > 1), axis=-1).sum()), int((half[..., 3] < 1).sum())


def original_black(half):
    return bool(np.max(half[..., :3]) == 0)


def scan(height, width, position, *, duplicate=False):
    half = np.zeros((height, width, 4), dtype="e")
    half[..., 3] = 1
    previous = half.copy() if duplicate else None
    if position is not None:
        half.reshape(-1, 4)[position, 1] = 0.5

    before = np.array_equal if duplicate else original_black
    after = counts.same_frame if duplicate else counts.black_frame
    args = (half, previous) if duplicate else (half,)

    def trial(fn):
        # Amortize clock overhead on the early exit without skipping any calls.
        repeat = 256 if position == 0 and fn is after else 1
        start = perf_counter_ns()
        for _ in range(repeat):
            value = fn(*args)
        return (perf_counter_ns() - start) / repeat, value

    return measure({"before": before, "after": after}, trial)


def previous_counter():
    # Bind the bundled C++ kernel once before timing, as in the prior render.
    counts._kernel.cache_clear()
    with patch.object(counts, "_shared", lambda: None):
        kernel = counts._kernel()
    counts._kernel.cache_clear()
    if kernel is None:
        return None

    def run(frame, half):
        n = frame.size // 4
        packed = kernel(frame.ctypes.data, half.ctypes.data, n)
        return packed & 0xFFFFFFFF, packed >> 32

    return run


def original_save(path, frame):
    # Before reuse, render converted the frame again after EXR verification.
    save_exr(path, frame)
    return frame.astype("e") if path.parent.name == "master" else None


def measure(cases, trial):
    samples = {name: [] for name in cases}
    names = list(cases)
    expected = None
    for i in range(7):  # warm once, rotate the first implementation over six rounds
        j = i % len(names)
        for name in names[j:] + names[:j]:
            elapsed, result = trial(cases[name])
            if expected is None:
                expected = result
            if result != expected:
                raise ValueError(f"Output changed for {name} in round {i}")
            if i:
                samples[name].append(elapsed / 1e6)
    medians = {key: median(values) for key, values in samples.items()}
    return dict(ms=samples, median_ms=medians, result=expected)


def pixels(cases, width, height):
    frame = np.random.default_rng(42).uniform(-0.02, 1.1, (height, width, 4)).astype("f")
    frame[..., 3] = frame[..., 3].clip(0, 1)
    half = frame.astype("e")

    def trial(counter):
        start = perf_counter_ns()
        result = counter(frame, half)
        return perf_counter_ns() - start, result

    return measure(cases, trial)


def finish(cases, root):
    plate = np.ones((1080, 1920, 4), dtype="f")
    plate[..., 0] = np.linspace(-0.3, 1.5, 1920)
    plate[..., 1] = np.linspace(0, 1, 1080)[:, None]
    plate[::3, :, 3] = 0.5
    save_exr(root / "plate.exr", plate)
    source = dict(id="input", op="source", source="plate.exr")
    clip = dict(id="plate", start=0, end=3, fade_in=3, nodes=[source])
    recipe = root / "recipe.json"
    recipe.write_text(json.dumps(dict(fps="60", size=[1920, 1080], clips=[clip])))
    files = ["frames.json", "mix.wav", *(f"master/frame-{n:06}.exr" for n in range(3))]

    def trial(counter):
        save = original_save if counter is original else save_exr
        with (
            TemporaryDirectory(dir=root) as folder,
            patch.object(render, "count_pixels", counter),
            patch.object(render, "save_exr", save),
            patch.object(
                render,
                "same_frame",
                counts.same_frame if counter is counts.count_pixels else np.array_equal,
            ),
            patch.object(
                render,
                "black_frame",
                counts.black_frame if counter is counts.count_pixels else original_black,
            ),
        ):
            dest = Path(folder) / "take"
            start = perf_counter_ns()
            render.run(recipe, dest)
            elapsed = perf_counter_ns() - start
            return elapsed, {name: sha256(dest / name) for name in files}

    return measure(cases, trial)


def main():
    cases = {"original": original, "numpy": counts._numpy_counts}
    if (prior := previous_counter()) is not None:
        cases["previous_cpp"] = prior
    start = perf_counter_ns()
    if counts._shared() is not None:
        cases["lispect"] = counts.count_pixels
    load_ms = (perf_counter_ns() - start) / 1e6
    with TemporaryDirectory() as tmp:
        report = {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "arch": platform.machine(),
            "kernel_load_ms": load_ms,
            "1080": pixels(cases, 1920, 1080),
            "2160": pixels(cases, 3840, 2160),
            "black_1080": {
                name: scan(1080, 1920, i)
                for name, i in [("first", 0), ("middle", 1080 * 960), ("last", -1), ("black", None)]
            },
            "duplicate_1080": {
                name: scan(1080, 1920, i, duplicate=True)
                for name, i in [("first", 0), ("middle", 1080 * 960), ("last", -1), ("equal", None)]
            },
            "finish": finish(cases, Path(tmp)),
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
