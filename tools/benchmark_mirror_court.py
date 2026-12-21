"""Re-run the archived Mirror Court production on a private macOS working copy.

Requires the existing SkyChime studio, trusted scripts, native libraries and cast.
Never point --trusted-studio at an unreviewed download. Runs no installation.
"""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2 as cv
from benchmark_production import run

from astrally.movie.project import read_json, sha256


def enable_metal_rim(scene):
    """Route exactly the archived rim pass to Metal on the disposable scene copy."""
    path = scene / "source/orbit.py"
    if sha256(path) != "446d317c099aeeb48b3dc40b3fb12f30b414f0e3c279aa67501ce6a5a26b5d58":
        raise ValueError("Unsupported Mirror Court source. Review the new rim calculation first")
    source = path.read_text()
    start = source.index("  kernel=np.array([[1.,0.,-sx]")
    end = source.index(" if lens.air or not mirror:", start)
    path.write_text(
        source[:start]
        + "  from astrally.direct.plate_metal import warm_rim\n"
        + "  gpu_ms=warm_rim(rgba,sx)\n"
        + "  (out/'audit'/f'rim-{lens.frame:03}-{j}.txt').write_text(str(gpu_ms))\n"
        + source[end:]
    )


def enable_depth_scan(scene):
    """Preserve all depth bins and the 16-pixel focus margin around each one."""
    path = scene / "source/optics.py"
    if sha256(path) != "7211d54af5efa46e23cb535f6fb69098bdbd22025cd957d945fccc1642d8b1d9":
        raise ValueError("Unsupported depth renderer. Review the optics pass first")
    source = path.read_text()
    start = source.index("   if not D.any():")
    end = source.index("   roi=np.s_", start)
    source = (
        source[:start]
        + "   left,top,right,bottom=map(int,boxes[j,refl])\n"
        + "   if not right:continue\n"
        + "   y0=max(0,top-16);y1=min(H,bottom+16)\n"
        + "   x0=max(0,left-16);x1=min(W,right+16)\n"
        + source[end:]
    )
    start = source.index(" measures=[]")
    path.write_text(
        source[:start]
        + " from astrally.direct.plate_metal import depth_bounds\n"
        + " boxes,gpu_ms=depth_bounds(depth)\n"
        + " (out/'audit'/f'depth-{frame:03}.txt').write_text(str(gpu_ms))\n"
        + source[start:]
    )


def prepare(studio, project, root):
    stage = root / "sky-duet"
    scene = stage / "production/dance"
    scene.mkdir(parents=True)
    for path in (
        "3d_data",
        "R29.mp4",
        "Muse.mp4",
        "world.json",
        "clock.py",
        "clock.lisp",
        "shoot.py",
        "pins.py",
        "production/R10",
        "production/dance/source",
        "production/dance/motion",
        "production/dance/art",
        "production/dance/world",
        "production/dance/vendor",
        "production/dance/face",
    ):
        subprocess.run(["cp", "-cR", studio / path, stage / path], check=True)
    for name in ("orbit", "audit", "clean"):
        (scene / name).mkdir()
    shutil.copyfile(studio / "production/dance/orbit/panorama.jpg", scene / "orbit/panorama.jpg")
    subprocess.run(
        [
            os.getenv("LISPECT") or "lispect",
            "build",
            "--shared",
            "--verified",
            stage / "clock.lisp",
            "-o",
            stage / "clock.dylib",
        ],
        check=True,
    )
    edit = root / "sky-finale"
    (edit / "plates/dance").mkdir(parents=True)
    (edit / "plates/ending").mkdir()
    for path in ("music", "edit.json", "world.json"):
        subprocess.run(["cp", "-cR", project / path, edit / path], check=True)
    return stage, scene, edit


def render_batches(py, env, script, folder, step, size, workers):
    def part(start):
        ids = [str(f * step) for f in range(start, min(start + size, 200))]
        subprocess.run(
            [py, script, *ids], cwd=folder, env=env, check=True, stdout=subprocess.DEVNULL
        )

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(part, range(0, 200, size)))


def ending(source, folder, parallel):
    def save_plate(i, image):
        dest = folder / f"frame-{i:06d}.png"
        if not cv.imwrite(str(dest), image, [cv.IMWRITE_PNG_COMPRESSION, 1]):
            raise OSError(f"Could not write {dest}")

    movie = cv.VideoCapture(str(source))
    try:
        if movie.get(cv.CAP_PROP_FPS) != 60 or not movie.set(cv.CAP_PROP_POS_FRAMES, 3150):
            raise ValueError("Expected the 60 Hz R29 source")
        with ThreadPoolExecutor(4) as writers:
            pending = deque()
            for i in range(180):
                k = 3150 + i * 5 // 2
                while movie.get(cv.CAP_PROP_POS_FRAMES) < k:
                    if not movie.grab():
                        raise ValueError("Short source")
                if movie.get(cv.CAP_PROP_POS_FRAMES) != k:
                    raise ValueError("Inexact source seek")
                ok, image = movie.read()
                if not ok:
                    raise ValueError(f"Missing source frame {k}")
                if parallel:
                    pending.append(writers.submit(save_plate, i, image))
                    if len(pending) == 6:
                        pending.popleft().result()
                else:
                    save_plate(i, image)
            for item in pending:
                item.result()
    finally:
        movie.release()


def compare(edit, project):
    refs = []
    for path in sorted((edit / "plates").glob("*/*.png")):
        prior = project / path.relative_to(edit)
        a, b = cv.imread(str(path)), cv.imread(str(prior))
        if a is None or b is None or a.shape != b.shape or not (a == b).all():
            raise ValueError(f"Different exposure {path.name}")
        refs.append(
            dict(
                frame=str(path.relative_to(edit)), sha256=sha256(path), source_sha256=sha256(prior)
            )
        )
    if len(refs) != 380:
        raise ValueError("Expected 380 exposures")
    return refs


def benchmark(args, root):
    project = args.project.resolve()
    studio = args.trusted_studio.resolve()
    py = args.studio_python.absolute()
    reference = read_json(project / "review/final-inspection.json")["summary"]
    if sha256(studio / "R29.mp4") != reference["source"]:
        raise ValueError("Wrong original")
    stage, scene, edit = prepare(studio, project, root)
    if args.metal:
        enable_metal_rim(scene)
        enable_depth_scan(scene)
    env = dict(
        os.environ,
        OPENBLAS_NUM_THREADS="1",
        VECLIB_MAXIMUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
        BASE=str(stage),
        PYTHONPATH=os.pathsep.join(
            map(str, (scene / "source", scene / "vendor", args.source.resolve()))
        ),
    )
    timings = {}

    def record(label, then):
        timings[label] = time.perf_counter() - then
        (args.out / "times.json").write_text(json.dumps(timings, indent=2))
        print(label, timings[label], flush=True)

    start = time.perf_counter()
    subprocess.run([py, "pins.py"], env=env, check=True, cwd=stage)
    record("pins", start)
    workers = 4 if args.legacy_schedule else (8 if args.metal else 6)
    for script, folder, step, size in (
        ("shoot.py", stage, 1, 17),
        ("source/expose.py", scene, 2, 18),
    ):
        then = time.perf_counter()
        render_batches(py, env, script, folder, step, 25 if args.metal else size, workers)
        record(script, then)
    then = time.perf_counter()
    for i in range(200):
        (edit / f"plates/dance/frame-{i:06d}.png").hardlink_to(scene / f"orbit/{i * 2:03}.png")
    record("assemble", then)
    then = time.perf_counter()
    ending(stage / "R29.mp4", edit / "plates/ending", not args.legacy_schedule)
    record("source_ending", then)
    job = run(
        edit / "edit.json",
        root / "run",
        source=args.source,
        reference=project / "master",
        world=edit / "world.json",
        metal=args.metal,
    )
    record("wall", start)
    if args.metal:
        calls = {f.name: float(f.read_text()) for f in (scene / "audit").glob("rim-*.txt")}
        if len(calls) != 400:
            raise ValueError("Missing actor lighting dispatches")
        (args.out / "metal-rim.json").write_text(json.dumps(calls, sort_keys=True, indent=2))
        depth = {f.name: float(f.read_text()) for f in (scene / "audit").glob("depth-*.txt")}
        if len(depth) != 200:
            raise ValueError("Missing depth dispatches")
        (args.out / "metal-depth.json").write_text(json.dumps(depth, sort_keys=True, indent=2))
    if job["encoded"] != reference["sha256"]:
        raise ValueError("Changed H.264 output")
    for name in ("render.log", "encode.log", "verify.log", "benchmark.json"):
        shutil.copyfile(root / "run" / name, args.out / name)
    for name in ("frames.json", "report.json", "edit.otio"):
        shutil.copyfile(root / "run/take" / name, args.out / name)
    refs = compare(edit, project)
    (args.out / "frames-verified.json").write_text(json.dumps(refs, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="SkyChime finale directory")
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--trusted-studio", type=Path, required=True, help="Trusted sky-duet checkout"
    )
    parser.add_argument("--studio-python", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path("src"))
    parser.add_argument("--legacy-schedule", action="store_true")
    parser.add_argument(
        "--metal", action="store_true", help="Use Metal rim lighting and display conversion"
    )
    args = parser.parse_args()
    if args.legacy_schedule and args.metal:
        parser.error("Choose one schedule")
    args.out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        try:
            benchmark(args, Path(tmp))
        except Exception:
            # Preserve the exact worker logs even on early exit.
            for path in (Path(tmp) / "run").glob("*.log"):
                shutil.copyfile(path, args.out / path.name)
            raise
