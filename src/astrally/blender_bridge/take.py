"""Headless Blender still review and resumable sequence export for local shots."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

from astrally.movie import media
from astrally.movie.project import read_json, sha256
from astrally.procedural.checkpoints import Checkpoints, publish
from astrally.production.gates import project_root

from .runner import blender_worker, resolve_blender, verify_metal_traces

WORKER = Path(__file__).with_name("take_worker.py")
PACKAGE = WORKER.parents[1]


def _request(args, source):
    if args.sequence and args.at:
        raise ValueError("--at is for previews only")
    percent = args.percent if args.percent is not None else (50 if args.preview else 100)
    if not 1 <= percent <= 100 or (args.samples is not None and not 1 <= args.samples <= 4096):
        raise ValueError("Expected 1–100 percent and 1–4096 samples")
    default = "cycles-metal" if sys.platform == "darwin" else "cycles-cpu"
    return dict(
        version="astrally.blender-take/1",
        scene=sha256(source),
        worker=sha256(WORKER),
        checkpoints=sha256(PACKAGE / "procedural/checkpoints.py"),
        cycles=sha256(PACKAGE / "scripts/cycles_device.py"),
        sequence=bool(args.sequence),
        at=args.at,
        percent=percent,
        samples=args.samples,
        backend=args.backend or default,
    )


def _prepare(out, source, request, resume):
    path = out / "request.json"
    scene = out / "world.blend"
    if resume:
        if (
            path.is_symlink()
            or read_json(path) != request
            or scene.is_symlink()
            or sha256(scene) != request["scene"]
        ):
            raise ValueError("Resume requires the same saved scene, renderer and settings")
        if (out / "report.json").exists():
            raise ValueError("Already complete. Choose a fresh directory for a new take")
    else:
        out.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(source, scene)
        if sha256(scene) != request["scene"]:
            raise ValueError("Scene changed during copy")
        publish(path, request)


def _finish(out, request):
    plan = read_json(out / "plan.json")
    if (
        plan["request"] != sha256(out / "request.json")
        or read_json(out / "request.json") != request
    ):
        raise ValueError("Changed capture request")
    checkpoints = Checkpoints(out / "plan.json", plan)
    rows, _ = checkpoints.prefix()
    scene = checkpoints.scene()
    if (
        not scene
        or scene["sha256"] != request["scene"]
        or not rows
        or len(rows) != len(plan["jobs"])
    ):
        raise ValueError("Incomplete scene or frame receipts")
    if request["backend"] == "cycles-metal":
        verify_metal_traces(out / "blender.log", len(rows))
    size = tuple(plan["size"])
    expected = {out / f"frame-{i:06d}.png" for i in range(len(rows))}
    if set(out.glob("frame-*.png")) != expected:
        raise ValueError("Unexpected frame sequence")
    sheet = None
    if not request["sequence"]:
        sheet = Image.new("RGB", (3 * 352, ((len(rows) + 2) // 3) * 224), "#17191c")
    for i, row in enumerate(rows):
        path = out / f"frame-{i:06d}.png"
        with Image.open(path, formats=["PNG"]) as image:
            if image.size != size or image.n_frames != 1:
                raise ValueError(f"Wrong frame dimensions or count in {path}")
            image.load()
            if sheet:
                image.thumbnail((344, 192))
                x, y = i % 3 * 352, i // 3 * 224
                sheet.paste(image, (x + (352 - image.width) // 2, y + (192 - image.height) // 2))
                ImageDraw.Draw(sheet).text((x + 6, y + 197), f"Frame {row['frame']}", fill="white")
    result = dict(
        scene_sha256=request["scene"],
        backend=request["backend"],
        **scene["engine"],
        size=size,
        frame_count=len(rows),
        reused_frames=read_json(out / "progress.json")["reused_frames"],
        fps=plan["fps"],
        samples=plan["samples"],
        view=plan["view"],
        seconds_per_frame=sum(row["seconds"] for row in rows) / len(rows),
        visual_review="pending",
        release=False,
    )
    with TemporaryDirectory(dir=out) as temp:
        if sheet:
            name = "preview.png"
            sheet.save(Path(temp) / name)
        else:
            name = "movie.mp4"
            pattern = str(out).replace("%", "%%") + "/frame-%06d.png"
            movie = Path(temp) / name
            media.encode_preview(pattern, movie, frames=len(rows), fps=plan["fps"])
            result["decoded"] = media.inspect_clip(
                movie, frames=len(rows), fps=plan["fps"], width=size[0], height=size[1]
            )
        (Path(temp) / name).replace(out / name)
    result.update(output=str(out / name), sha256=sha256(out / name))
    publish(out / "report.json", dict(**result, frames=rows))
    return result


def capture(args):
    source = Path(args.blend).resolve(strict=True)
    dest = args.preview or args.sequence
    if dest.is_symlink() or source.suffix.lower() != ".blend" or not source.is_file():
        raise ValueError("Choose a saved .blend and an unlinked take directory")
    out = dest.resolve()
    if any(project_root(p, required=False) for p in (Path.cwd(), source, out)):
        raise ValueError("Use the signed production render route for this project")
    request = _request(args, source)
    device = "metal" if request["backend"] == "cycles-metal" else "cpu"
    command = [
        resolve_blender(),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--debug-cycles",
        str(out / "world.blend"),
        *blender_worker(WORKER, str(out), device=device),
    ]
    _prepare(out, source, request, args.resume)
    log = out / "blender.log"
    if log.is_symlink():
        raise ValueError("Linked Blender log")
    with log.open("a" if args.resume else "x") as stream:
        proc = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT)
    if proc.returncode:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 2500))
            raise ValueError(
                f"Blender failed. See {log}\n" + stream.read().decode(errors="replace")
            )
    if _request(args, source) != request:
        raise ValueError("Source changed during capture")
    return _finish(out, request)
