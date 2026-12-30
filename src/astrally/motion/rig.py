"""Apply NatuPy offsets to a new Blender file and verify the saved channels."""

import json
import math
import os
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import numpy as np

from astrally.blender_bridge.runner import blender_worker, resolve_blender
from astrally.movie.project import sha256
from astrally.scripts.cel_law import verify_program


def samples(source: Path, adult: bool):
    if adult is not True:
        raise ValueError("Confirm adult body with --adult")
    data = json.loads(source.read_bytes())
    if (
        not isinstance(data, dict)
        or data.get("version") != "astrally.natupy/1"
        or data["axes"] != ["left", "up", "forward"]
    ):
        raise ValueError("Expected astrally.natupy/1 thorax displacements")
    frames = data["displacements_m"]
    if not 3 <= len(frames) <= 36000:
        raise ValueError("Expected 3 to 36000 samples")
    offsets = np.asarray([[frame[s]["N3"] for s in "LR"] for frame in frames])
    fps = data["fps"]
    if (
        offsets.shape != (len(frames), 2, 3)
        or offsets.dtype.kind not in "iuf"
        or not np.isfinite(offsets).all()
        or not math.isfinite(fps)
        or fps < 1
    ):
        raise ValueError("Invalid N3 offsets or fps")
    return offsets, fps


def verify(report: dict, count: int) -> dict:
    start, end = int(report["start"]), int(report["end"])
    error = math.ceil(report["max_error_m"] * 1e9)
    law = f"""(defthm natupy-rig ((n i64))
 (requires (= n 0))
 (and (= {count} (+ 1 (- {end} {start})))
      (and (= {int(report["keys"])} (* 6 {count})) (<= {error} 1000))))
"""
    return verify_program(law, 1, subject="NatuPy rig")


def apply_rig(
    source: Path,
    blend: Path,
    out: Path,
    *,
    adult: bool,
    rig: str | None = None,
    left: str | None = None,
    right: str | None = None,
    start: int | None = None,
) -> dict:
    if (
        blend.suffix != ".blend"
        or out.suffix != ".blend"
        or not blend.is_file()
        or out.parent.resolve() != blend.parent.resolve()
        or out.exists()
        or out.is_symlink()
    ):
        raise ValueError("Choose an existing .blend and a new sibling .blend")
    pins = [sha256(source), sha256(blend)]
    offsets, fps = samples(source, adult)
    blender = resolve_blender()
    with (
        TemporaryDirectory() as folder,
        NamedTemporaryFile(dir=out.parent, suffix=".blend", delete=False) as staging,
    ):
        staged = Path(staging.name)
        staging.close()
        try:
            job = Path(folder)
            np.save(job / "offsets.npy", offsets)
            settings = dict(rig=rig, left=left, right=right, start=start, fps=fps, out=str(staged))
            (job / "job.json").write_text(json.dumps(settings))
            worker = blender_worker(Path(__file__).with_name("rig_blender.py"), str(job))
            run = subprocess.run(
                [
                    blender,
                    "-b",
                    "--factory-startup",
                    "--disable-autoexec",
                    str(blend.resolve()),
                    "--python-exit-code",
                    "1",
                    *worker,
                ],
                capture_output=True,
                text=True,
                timeout=600,
            )
            if run.returncode or not (job / "result.json").exists():
                raise ValueError("Blender rig bake failed: " + (run.stdout + run.stderr)[-1600:])
            report = json.loads((job / "result.json").read_text())
            proof = verify(report, len(offsets))
            if pins != [sha256(source), sha256(blend)]:
                raise ValueError("Input changed during bake")
            digest = sha256(staged)
            os.link(staged, out)
        finally:
            staged.unlink(missing_ok=True)
    return dict(
        report,
        lispect=proof,
        source_sha256=pins[0],
        blend_sha256=pins[1],
        out=str(out),
        sha256=digest,
        approval="pending",
    )
