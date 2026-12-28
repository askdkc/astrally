"""Time an existing geometry set through Metal, reopening every RGB and alpha frame."""

import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import numpy as np
from benchmark_quad_normals import assets, candidate, export, original
from PIL import Image

from astrally.direct import sandbox
from astrally.movie.project import sha256
from astrally.production import volume


def compile_renderer(tmp):
    for name, source in {
        "passes.mm": "sandbox.mm",
        "host.mm": "host.mm",
        "raster.mm": "raster.mm",
        "scene.cpp": "relight.cpp",
    }.items():
        (tmp / name).write_bytes((sandbox.BASE / source).read_bytes())
    sandbox.invoke(
        tmp,
        [
            "clang++",
            "-O2",
            "-std=c++20",
            "-fobjc-arc",
            "passes.mm",
            "scene.cpp",
            "-framework",
            "Foundation",
            "-framework",
            "Metal",
            "-framework",
            "MetalPerformanceShaders",
            "-o",
            "render",
        ],
    )
    return tmp / "render"


def draw(binary, folder, expected):
    command = [str(binary), "512", "512", "24", "0", "3", "4", "0"]
    gpu = json.loads(sandbox.invoke(folder, command))
    if (
        gpu["command_status"] != "completed"
        or gpu["triangles"] != expected
        or gpu["frames"] != 3
        or not gpu["device"]
        or not gpu["mps"]
    ):
        raise RuntimeError(gpu)
    hashes = []
    for i in range(3):
        frame = folder / f"{i}.rgba"
        if frame.stat().st_size != 512 * 512 * 4:
            raise RuntimeError("Wrong frame size")
        hashes.append(sha256(frame))
    return hashes, gpu


def verify(root, rounds):
    root.mkdir(parents=True, exist_ok=False)
    times = {k: [] for k in ("original", "candidate")}
    report = dict(wall_ns=times, checks={})
    with TemporaryDirectory() as tmp:
        renderer = compile_renderer(Path(tmp))
        for i in range(-1, rounds):
            for key in times if i % 2 else reversed(times):
                start = perf_counter_ns()
                checks = {}
                for name, p, q in assets():
                    mesh = dict(
                        vertices=p,
                        faces=q,
                        colors_srgb=np.broadcast_to([160, 160, 160], p.shape),
                        optics_rgba=np.broadcast_to([128, 0, 0, 0], (len(p), 4)),
                    )
                    view = volume.View(
                        azimuth=25,
                        elevation=12,
                        width=float(np.ptp(p, axis=0).max() * 1.5),
                        target=((p.max(0) + p.min(0)) / 2).tolist(),
                    )
                    folder = root / f"{name}-{key}"
                    with TemporaryDirectory() as temp:
                        stage = Path(temp) / "payload"
                        fn = candidate if key == "candidate" else original
                        packet = export(stage, mesh, fn, view)
                        hashes, gpu = draw(renderer, stage, len(q) * 2)
                        if i == -1:
                            folder.mkdir()
                            for j in range(3):
                                Image.frombytes(
                                    "RGBA", (512, 512), (stage / f"{j}.rgba").read_bytes()
                                ).save(folder / f"{j}.png")
                            if key == "candidate":
                                vertices, indices = packet
                                # Draw identical normals with the previous expanded format.
                                vertices[indices].tofile(stage / "triangles.bin")
                                for j in range(3):
                                    (stage / f"{j}.rgba").unlink()
                                if draw(renderer, stage, len(q) * 2)[0] != hashes:
                                    raise RuntimeError(f"Metal parity failed on {name}")
                            report["device"] = gpu["device"]
                        checks[name] = hashes
                elapsed = perf_counter_ns() - start
                if report["checks"].setdefault(key, checks) != checks:
                    raise RuntimeError(f"Non-reproducible frames on {key}")
                if i >= 0:
                    times[key].append(elapsed)
                print(i, key, elapsed, flush=True)
    report["speedup"] = median(times["original"]) / median(times["candidate"])
    (root / "report.json").write_text(json.dumps(report, indent=2))
    print(report["device"], report["speedup"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--rounds", type=int, default=5, choices=range(1, 31))
    args = parser.parse_args()
    verify(args.root.resolve(), args.rounds)
