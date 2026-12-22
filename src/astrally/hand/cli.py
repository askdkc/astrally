"""Review saved poses in a disposable Blender process, then audit the saved buffers."""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.blender_bridge.runner import run_blender_script
from astrally.finish.storage import new_take, write
from astrally.movie.project import read_json, sha256

from . import LABELS, names
from .proof import verify

MODES = {
    "anatomy": "Check bone containment, length and connections",
    "pose": "Measure parent-relative rotations and optional calibrated limits",
    "collision": "Check evaluated hand/body and hand/prop intersections",
    "occlusion": "Measure projected and visible digit masks in eight views",
    "multiview": "Project depth, part IDs and skeleton in eight views",
    "lineart": "Draw silhouettes, overlaps and optional surface marks",
    "review": "Combine measurements, intersections and drawing evidence",
}
STUDIES = {"open": 25, "relaxed": 26, "microphone": 27, "pen": 28, "hold": 29}
DRAW = ("occlusion", "multiview", "lineart", "review")
PENDING = (
    "anatomy",
    "grip",
    "occlusion",
    "lineart",
    "artwork",
    "bone_containment",
    "self_collision",
    "prop_collision",
    "skin_deformation",
)


def settings(args):
    from .geometry import validate_profile

    source = args.source.absolute()
    receipt = None
    receipt_hash = None
    if source.is_dir():
        receipt_hash = sha256(source / "receipt.json")
        receipt = read_json(source / "receipt.json")
        source = source / "character.blend"
    if source.is_symlink() or source.suffix.lower() != ".blend" or not source.is_file():
        raise ValueError("Expected a local .blend or a Humanoit handoff directory")
    digest = sha256(source)
    body = args.body or ("Anatomy" if args.study else (receipt or {}).get("body", "Fitted body"))
    if receipt is not None:
        if (
            receipt.get("version") != "astrally.humanoit-handoff/1"
            or receipt.get("blend_sha256") != digest
            or receipt.get("body") != body
            or args.naming != "humanoit"
        ):
            raise ValueError("Humanoit receipt does not match the reviewed scene")
        for side, label in (("l", "left"), ("r", "right")):
            fingers = receipt["hands"][label]["fingers"]
            probes = {k: v for row in fingers.values() for k, v in row["probe_by_bone"].items()}
            if set(probes) != set(names(side)) or not all(
                all(
                    type(v[k]) in (int, float) and math.isfinite(v[k])
                    for k in ("median_moved_mm", "opposite_max_mm")
                )
                and v["median_moved_mm"] >= 0.05
                and 0 <= v["opposite_max_mm"] <= 0.05
                for v in probes.values()
            ):
                raise ValueError("Incomplete Humanoit deformation evidence")
    sides = "lr" if args.side == "both" else args.side
    profile = read_json(args.profile) if args.profile else {}
    if args.profile:
        validate_profile(profile, {key for side in sides for key in names(side)})
    frames = None if args.frame is None else [args.frame]
    if args.frames:
        start, end = args.frames
        if end < start or not -1048574 <= start <= end <= 1048574:
            raise ValueError("Expected an inclusive ascending Blender frame range")
        frames = list(range(start, end + 1))
    if any(
        f is not None and not -1048574 <= f <= 1048574 for f in (args.frame, args.reference_frame)
    ):
        raise ValueError("Frame outside Blender range")
    props = list(args.prop)
    if args.study:
        frames = [STUDIES[args.study]]
        if args.study in ("microphone", "pen", "hold") and args.mode not in ("pose", "anatomy"):
            props.extend(f"Study.{args.study}.{side}" for side in sides)
    if args.guide_mesh and args.scene:
        raise ValueError("A wrist-local drawing guide cannot include a full body")
    if len(props) > 248 or len(set(props)) != len(props) or set(props).intersection(LABELS):
        raise ValueError("Expected distinct prop names outside reserved part IDs")
    if not 64 <= args.size <= 2048 or not 0.01 <= args.span <= 10:
        raise ValueError("Expected size 64..2048 and span 0.01..10 metres")
    if not 0.01 <= args.distance <= 100:
        raise ValueError("Expected camera distance 0.01..100 metres")
    return dict(
        mode=args.mode,
        source=str(source),
        study=args.study,
        guide_mesh=args.guide_mesh,
        blend_sha256=digest,
        body=body,
        naming=args.naming,
        sides=sides,
        profile=profile,
        frames=frames,
        reference=args.reference_frame,
        marks=read_json(args.marks) if args.marks else None,
        props=props,
        size=args.size,
        span=args.span,
        distance=args.distance,
        surface=args.surface,
        scene=args.scene,
        lock_camera=args.lock_camera,
        import_receipt_sha256=receipt_hash,
    )


def measure(work, job):
    write(work / "job.json", job)
    result = run_blender_script(
        Path(__file__).parents[1] / "scripts" / "hand_review.py",
        script_args=[str(work)],
        blender_args=["--factory-startup", "--disable-autoexec"],
        timeout=120 + 60 * len(job["frames"] or [0]),
    )
    if not result.success:
        raise ValueError((result.stdout + result.stderr)[-3500:] or "Blender review failed")
    frames = json.loads((work / "frames.json").read_text())
    if not frames or job["frames"] is not None and frames != job["frames"]:
        raise ValueError("Incomplete Blender frame coverage")
    return frames


def review(args):
    import numpy as np

    from .projection import axes, capture

    job = settings(args)
    cameras = {}
    rows = []
    with new_take(args.out.absolute()) as out, TemporaryDirectory() as tmp:
        work = Path(tmp)
        frames = measure(work, job)
        for frame in frames:
            shot = read_json(work / f"{frame}.json")
            hands = shot.pop("hands")
            for side in job["sides"]:
                folder = out / f"{frame:06}" / side
                folder.mkdir(parents=True)
                report = {key + "_review": "pending" for key in PENDING}
                report.update(
                    **shot,
                    **hands[side],
                    production_approved=False,
                    blend_sha256=job["blend_sha256"],
                )
                if job["import_receipt_sha256"]:
                    report["import_skin_deformation_review"] = "passed"
                    if job["surface"] == "evaluated" and job["frames"] is None:
                        report["skin_deformation_review"] = "passed"
                if job["mode"] in DRAW:
                    if not job["lock_camera"] or side not in cameras:
                        cameras[side] = axes(report)
                    with np.load(work / f"{frame}.npz") as arrays:
                        report.update(
                            capture(
                                folder,
                                arrays,
                                report,
                                job,
                                cameras[side],
                                shot["mesh"]["topology_sha256"],
                            )
                        )
                report["proof"] = verify(report, job["size"], folder, args.lispect)
                write(folder / "review.json", report)
                rows.append(
                    dict(
                        frame=frame,
                        side=side,
                        report=str(folder.relative_to(out) / "review.json"),
                        proof=report["proof"]["status"],
                        outside=sum(s["location"] == "outside" for s in report["samples"])
                        if report.get("samples")
                        else None,
                        **{k: v for k, v in report.items() if k.endswith("_review")},
                    )
                )
        if sha256(Path(job["source"])) != job["blend_sha256"]:
            raise ValueError("Scene changed during hand review")
        if (
            job["import_receipt_sha256"]
            and sha256(args.source / "receipt.json") != job["import_receipt_sha256"]
        ):
            raise ValueError("Humanoit receipt changed during hand review")
        result = dict(
            version="astrally.hand-review/1", settings=job, reviews=rows, production_approved=False
        )
        write(out / "review.json", result)
    return result


def command(args):
    try:
        report = review(args)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        subprocess.TimeoutExpired,
    ) as exc:
        print(f"astrally hand: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def register(commands: argparse._SubParsersAction):
    hand = commands.add_parser("hand", help="Inspect saved 3D hands and draw diagnostic views")
    modes = hand.add_subparsers(dest="mode", required=True)
    for mode, help_text in MODES.items():
        parser = modes.add_parser(mode, help=help_text, description=help_text)
        parser.add_argument(
            "source", type=Path, help="Saved .blend or astrally humanoit output folder"
        )
        parser.add_argument("out", type=Path, help="Fresh diagnostic directory")
        parser.add_argument("--body")
        parser.add_argument("--naming", choices=("humanoit", "candidate"), default="humanoit")
        parser.add_argument("--side", choices=("l", "r", "both"), default="both")
        frames = parser.add_mutually_exclusive_group()
        frames.add_argument("--study", choices=STUDIES, help="Named pose on gym-fitness-hands")
        frames.add_argument("--frame", type=int)
        frames.add_argument("--frames", type=int, nargs=2, metavar=("FIRST", "LAST"))
        parser.add_argument(
            "--reference-frame", type=int, help="Compare local rotations to this frame"
        )
        parser.add_argument("--profile", type=Path, help="Calibrated local axes and angle limits")
        parser.add_argument(
            "--lispect",
            nargs="?",
            const="lispect",
            metavar="EXE",
            help="Require Lispect proof of evidence accounting",
        )
        parser.set_defaults(
            func=command,
            surface="evaluated",
            size=640,
            span=0.23,
            distance=0.45,
            prop=[],
            scene=False,
            marks=None,
            lock_camera=False,
            guide_mesh=False,
        )
        if mode == "review":
            parser.add_argument(
                "--guide-mesh",
                action="store_true",
                help="Export local 3D geometry for direct world --guides",
            )
        if mode != "pose":
            mods = parser.add_mutually_exclusive_group()
            mods.add_argument("--smooth", dest="surface", action="store_const", const="smooth")
            mods.add_argument("--base", dest="surface", action="store_const", const="base")
        if mode in DRAW or mode == "collision":
            parser.add_argument("--prop", action="append", metavar="MESH")
        if mode in DRAW:
            parser.add_argument("--size", type=int)
            parser.add_argument("--distance", type=float, help="Camera offset in metres")
            parser.add_argument("--span", type=float, help="Ortho width in metres")
            parser.add_argument(
                "--scene", action="store_true", help="Include the full body in views"
            )
            parser.add_argument("--marks", type=Path, help="Topology-pinned surface lines")
            parser.add_argument(
                "--lock-camera", action="store_true", help="Keep first-frame cameras"
            )
