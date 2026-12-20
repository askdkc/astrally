"""Compare fresh CPU workloads across Astrally releases, checking results before ratios."""

import argparse
import hashlib
import json
import platform
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

import numpy as np
from PIL import Image

import astrally
from astrally.direct import temporal
from astrally.direct.pose import Segment
from astrally.finish import composite
from astrally.harness import runner
from astrally.movie.project import read_json, sha256
from astrally.procedural import compiler
from astrally.production import volume
from astrally.surface import groom_ir, hair_cloth

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def digest(value):
    h = hashlib.sha256()

    def update(obj):
        if isinstance(obj, np.ndarray):
            h.update(str((obj.shape, obj.dtype)).encode())
            h.update(obj.tobytes())
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                update(item)
        else:
            h.update(json.dumps(obj, sort_keys=True, allow_nan=False).encode())

    update(value)
    return h.hexdigest()


def measure(run, rounds, baseline):
    times = []
    expected = baseline["sha256"] if baseline else None
    for _ in range(rounds):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            start = perf_counter_ns()
            result = run(root)
            elapsed = (perf_counter_ns() - start) / 1e6
            if callable(result):
                result = result()
            actual = digest(result)
            if expected is not None and actual != expected:
                raise ValueError("Result differs from previous measurement")
            expected = actual
            times.append(elapsed)
    row = dict(trials_ms=times, median_ms=median(times), sha256=expected)
    if baseline:
        row.update(
            before_ms=baseline["median_ms"], speedup=baseline["median_ms"] / row["median_ms"]
        )
    return row


def benchmark(work, rounds, baseline):
    images = [EXAMPLES / f"stillwater-alpine/view{i}.png" for i in range(2)]
    worlds = [EXAMPLES / "procedural" / p for p in ("school.json", "cinema/school.json")]
    report = dict(
        package=astrally.__file__,
        python=platform.python_version(),
        numpy=np.__version__,
        rounds=rounds,
        inputs={str(p.relative_to(EXAMPLES)): sha256(p) for p in images + worlds},
        workloads={},
    )
    if baseline and baseline["inputs"] != report["inputs"]:
        raise ValueError("Benchmark sources changed")

    def check(key, run):
        old = baseline["workloads"][key] if baseline else None
        report["workloads"][key] = measure(run, rounds, old)

    def build(recipe, root):
        compiler.build(recipe, root)

        def reopen():
            manifest = compiler.load(root)
            # Source revisions are expected to change. Compare all scene data,
            # including capacity, per-cell SHA-256, motion and prototype geometry.
            return {k: v for k, v in manifest.items() if k not in ("implementation", "revision")}

        return reopen

    check("school_grid", lambda out: build(worlds[0], out))
    check("school_cloud", lambda out: build(worlds[1], out))

    packet = groom_ir.generate(
        groom_ir.normalize_profile(
            dict(guide_points=6, length_mm=130.0, diameter_mm=0.25, curl=0.25)
        ),
        2,
        4,
        12,
    )
    panel = hair_cloth.cloth_data(hair_cloth.demo_panel(packet))
    check(
        "precise_contact",
        lambda _: list(
            hair_cloth.simulate(
                packet,
                panel,
                frames=11,
                substeps=2,
                iterations=3,
                precise=True,
                friction=0.25,
                guides_only=True,
                hair_accel=(0.0, 0.0, -3.5),
            )
        ),
    )

    y, x = (np.mgrid[:384, :384] - 191.5) / 384
    mask = ((x / 0.25) ** 2 + (y / 0.41) ** 2 < 1).astype(float)
    views = {str(k): volume.View(azimuth=k) for k in range(0, 360, 45)}
    masks = {k: mask for k in views}

    def fuse(_):
        return volume.fuse(views, masks, [0, 0, 0], 1, 96, {}, device="cpu")

    check("eight_view_fusion", fuse)
    mesh = fuse(None)
    n = len(mesh["vertices"])
    mesh.update(
        colors_srgb=[[5, 201, 245]] * n,
        optics_rgba=[[253, 1, 0, 0]] * n,
        corner_uv=[[0.25, 0.5]] * (4 * len(mesh["faces"])),
    )
    path = work / "mesh.json"
    path.write_text(json.dumps(mesh))

    def validate(_):
        runner._mesh(path)
        return lambda: sha256(path)

    check("load_validate_mesh", validate)

    a, b = map(composite.read, images)
    a[..., 3], b[..., 3] = 0.65, 0.87
    check("blend", lambda _: composite.blend(a, b, 1, over=True))

    def read_blend(_):
        left, right = map(composite.read, images)
        return composite.blend(left, right, 0.3)

    check("png_pair_and_dissolve", read_blend)

    with Image.open(images[0]) as im:
        layer = im.convert("RGBA")
    layer.putalpha(layer.convert("L"))
    rig = SimpleNamespace(bones=[SimpleNamespace(name="part")], hair=[], size=layer.size)
    previous = np.ones(layer.size[::-1], np.uint32)
    previous[:, ::3] = 0

    def history(out):
        passes = temporal.Passes(out / "history", rig)
        passes.begin()
        passes.last = previous
        passes.previous = {"part": (Segment(215 + 266j, 0.6, 0j), "a")}
        passes.add("part", layer, Segment(210 + 260j, 0.4, 0j), 1.4, "a", True)
        return passes.parts, passes.depth, passes.motion, passes.invalid

    check("rigid_layer_history", history)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--baseline", type=Path)
    options = parser.parse_args()
    if options.rounds < 1:
        parser.error("Expected positive rounds")
    with TemporaryDirectory() as tmp:
        results = benchmark(
            Path(tmp), options.rounds, read_json(options.baseline) if options.baseline else None
        )
    print(json.dumps(results, indent=2))
