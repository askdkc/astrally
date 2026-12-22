"""Run a pinned local ToonCrafter installation outside Astrally's Python environment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

from astrally.movie.project import sha256

DEFAULT_HOME = "/Volumes/dkdata/ToonCrafter"
CHECKPOINT = Path("checkpoints/tooncrafter_512_interp_v1/model.ckpt")
WEIGHTS_SHA256 = "e4df5aecd9919af2f41a92912bb6391e03531b269785a7448d87e964462edf53"
# Python sources and inference config from Doubiiu/ToonCrafter b0c47ff.
SOURCE_SHA256 = "ec237510e3499441457e5acffd84bba4c09675bea70e552129e6bce3ca0c77cb"


def _check_install(home: Path) -> None:
    files = [
        *(home / "lvdm").rglob("*.py"),
        *(home / "utils").rglob("*.py"),
        *(home / "scripts").rglob("*.py"),
        home / "configs/inference_512_v1.0.yaml",
    ]
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(home).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    if digest.hexdigest() != SOURCE_SHA256:
        raise ValueError(f"Expected unmodified ToonCrafter b0c47ff in {home}")
    checkpoint = home / CHECKPOINT
    if not checkpoint.is_file():
        partial = checkpoint.with_suffix(".ckpt.part")
        if partial.is_file():
            raise ValueError(
                f"Incomplete ToonCrafter download ({partial.stat().st_size} bytes): {partial}"
            )
        raise ValueError(f"Missing {checkpoint}. See docs/ToonCrafter.md for setup.")
    if checkpoint.is_symlink() or sha256(checkpoint) != WEIGHTS_SHA256:
        raise ValueError(f"ToonCrafter SHA-256 mismatch: {checkpoint}")


def _run(job: dict) -> dict:
    home = Path(os.environ.get("ASTRALLY_TOONCRAFTER_HOME", DEFAULT_HOME)).expanduser().resolve()
    python = home / ".venv/bin/python"
    if not python.is_file():
        raise ValueError(f"Missing {python}. See docs/ToonCrafter.md for setup.")
    _check_install(home)
    worker = Path(__file__).with_name("_tooncrafter.py")
    result = subprocess.run(
        [python, "-I", "-B", worker],
        cwd=home,
        env={
            **os.environ,
            "HF_HOME": str(home / ".cache/huggingface"),
            "HF_HUB_OFFLINE": "1",
            "PYTORCH_ENABLE_MPS_FALLBACK": "1",
        },
        input=json.dumps({"checkpoint": str(CHECKPOINT), **job}),
        text=True,
        capture_output=True,
    )
    if result.returncode:
        reason = result.stderr.strip()[-2000:] or f"worker exited {result.returncode}"
        raise ValueError(f"ToonCrafter failed: {reason}")
    return {**json.loads(result.stdout), "sha256": WEIGHTS_SHA256}


def status() -> dict:
    return {**_run({}), "ready": True, "checkpoint": str(CHECKPOINT)}


def interpolate(
    start: Path,
    end: Path,
    out: Path,
    *,
    prompt: str,
    steps: int = 50,
    seed: int = 123,
    fps: int = 8,
    device: str = "auto",
) -> dict:
    if not prompt.strip() or len(prompt) > 2000:
        raise ValueError("Supply a motion prompt of 1–2000 characters")
    if not 1 <= steps <= 100 or not 1 <= fps <= 60 or not 0 <= seed < 2**32:
        raise ValueError("Expected 1–100 steps, 1–60 fps and an unsigned 32-bit seed")
    if device not in ("auto", "mps", "cpu"):
        raise ValueError("Choose auto, mps or cpu")
    if out.suffix.lower() != ".mp4" or out.exists() or out.is_symlink():
        raise ValueError("Choose a new .mp4 path")
    for path in (start, end):
        with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as image:
            image.verify()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        video = Path(folder).resolve() / "preview.mp4"
        report = _run(
            dict(
                start=str(start.resolve()),
                end=str(end.resolve()),
                out=str(video),
                prompt=prompt,
                steps=steps,
                seed=seed,
                fps=fps,
                device=device,
            )
        )
        # Publish only after the worker has decoded the MP4. Never replace an existing take.
        os.link(video, out)
    return {**report, "out": str(out), "visual_review": "pending"}


def command(args: argparse.Namespace) -> int:
    try:
        if args.action == "status":
            report = status()
        else:
            report = interpolate(
                args.start,
                args.end,
                args.out,
                prompt=args.prompt,
                steps=args.steps,
                seed=args.seed,
                fps=args.fps,
                device=args.device,
            )
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, indent=None if args.json else 2))
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("tooncrafter", help="Local cartoon keyframe interpolation")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="Verify local source, weights and runtime")
    run = actions.add_parser("interpolate", help="Make a 16-frame 512×320 MP4 preview")
    run.add_argument("start", type=Path)
    run.add_argument("end", type=Path)
    run.add_argument("-o", "--out", type=Path, required=True)
    run.add_argument("--prompt", required=True, help="Describe the motion between the drawings")
    run.add_argument("--steps", type=int, default=50, help="DDIM steps (default 50)")
    run.add_argument("--seed", type=int, default=123)
    run.add_argument("--fps", type=int, default=8, help="Playback frame rate (default 8)")
    run.add_argument("--device", choices=("auto", "mps", "cpu"), default="auto")
