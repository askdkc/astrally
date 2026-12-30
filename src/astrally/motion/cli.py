"""Shared CLI and project-scoped MCP operations."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

THREE = "build/preview/node_modules/three"
PANE = "build/motion-tools/node_modules/tweakpane"


def execute(action: str, **args: Any) -> dict:
    from . import director, inspect, library

    if action in ("analyze", "inspect"):
        out = args.pop("out", None)
        report = inspect.analyze(**args) if action == "analyze" else inspect.inspect(**args)
        if out:
            written = director.publish(out, report)
            if action == "analyze" and "frames" in report and isinstance(report["frames"], list):
                return dict(
                    written, frames=len(report["frames"]), source_sha256=report["source_sha256"]
                )
            return dict(written, **report)
        return report
    if action == "natupy-rig":
        from .rig import apply_rig

        return apply_rig(**args)
    if action == "natupy":
        from .sway import bake

        return bake(**args)
    if action == "extract":
        return library.extract(**args)
    if action == "search":
        return library.search(**args)
    if action == "apply":
        return library.apply(**args)
    if action == "preview":
        from astrally.direct.preview import export

        return export(**args)
    if action == "describe":
        return director.describe(**args)
    if action == "revise":
        return director.apply(**args)
    raise ValueError("Unknown operation")


def command(args: argparse.Namespace) -> int:
    try:
        request = {k: v for k, v in vars(args).items() if k in args.fields}
        print(
            json.dumps(
                execute(args.operation, **request),
                ensure_ascii=False,
                allow_nan=False,
                indent=None if args.json else 2,
            )
        )
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    motion = commands.add_parser("motion", help="Inspect motion and reuse timing curves")
    director = commands.add_parser("director", help="Preview and revise shot controls")
    help_text = {
        "natupy-rig": "Apply a NatuPy bake to a new sibling Blender file",
        "natupy": "Bake adult avatar chest motion from thorax poses with NatuPy",
        "analyze": "Probe local video or record seeded Muse tracks",
        "inspect": "Review per-part cadence, contact, acceleration or Muse dialogue timing",
        "extract": "Save a source-pinned curve from a reference or recipe",
        "search": "Search motion entries by name, channel and tags",
        "apply": "Transfer a curve to a new shot revision",
        "describe": "Read current controls and the recipe hash",
        "preview": "Export an offline Three.js and Tweakpane panel for an astrmesh shot",
        "revise": "Apply a pinned JSON patch to a new sibling recipe",
    }
    for group, ops in (
        (motion, ("analyze", "inspect", "extract", "search", "apply", "natupy", "natupy-rig")),
        (director, ("describe", "preview", "revise")),
    ):
        sub = group.add_subparsers(required=True)
        for op in ops:
            _operation(sub.add_parser(op, help=help_text[op], description=help_text[op]), op)


def _operation(p: argparse.ArgumentParser, op: str) -> None:
    fields = []

    def arg(name: str, *flags: str, **kwargs: Any) -> None:
        fields.append(name)
        if flags:
            p.add_argument(*flags, dest=name, **kwargs)
        else:
            p.add_argument(name, **kwargs)

    if op == "natupy-rig":
        arg("source", type=Path, help="JSON from motion natupy")
        arg("blend", type=Path)
        arg("rig", "--rig", help="Armature name")
        arg("left", "--left", help="Left control name")
        arg("right", "--right", help="Right control name")
        arg("start", "--start", type=int, help="First sample frame (default scene start)")
        arg("out", "--out", "-o", type=Path, required=True)
    if op in ("natupy", "natupy-rig"):
        arg("adult", "--adult", action="store_true", required=True, help="Confirm adult body")
    if op == "natupy":
        arg("source", type=Path, help="Thorax pose JSON (see docs/Motion.md)")
        arg("volume", "--volume", type=float, required=True, help="Volume per side in mL")
        arg("condition", "--condition", choices=("none", "bra", "sports", "bikini"), default="none")
        arg("softness", "--softness", type=float, default=1.0)
        arg("damping", "--damping", type=float, default=1.0)
    if op in ("analyze", "inspect", "extract"):
        arg("source", type=Path)
        arg("parts", "--parts", type=Path, help="Muse tracking seed file for video")
    if op in ("analyze", "inspect"):
        arg("out", "--out", "-o", type=Path)
    if op == "inspect":
        arg("plan", "--plan", type=Path, help="Source-pinned timing and contact checks")
    if op in ("extract", "search"):
        arg("library", "--library", type=Path, default=Path("motion-library"))
    if op == "extract":
        arg("name", "--name", required=True)
        arg(
            "channel",
            "--channel",
            required=True,
            help="yaw, camera.lens_mm, part.x, anchor.scale…",
        )
        arg("tags", "--tag", action="append")
        arg("start", "--start", type=int, default=0)
        arg("end", "--end", type=int, help="Exclusive ordinal")
    if op == "search":
        arg("query", nargs="?", default="")
    if op == "apply":
        arg("entry", type=Path)
        arg("recipe", type=Path)
        arg("target", "--target", default="yaw")
        arg("amplitude", "--amplitude", type=float)
        arg("offset", "--offset", type=float)
    if op in ("describe", "preview", "revise"):
        arg("path", type=Path, metavar="recipe")
    if op == "preview":
        arg("three", "--three", type=Path, default=Path(THREE))
        arg("pane", "--pane", type=Path, default=Path(PANE))
    if op == "revise":
        arg("patch", type=Path)
    if op in ("apply", "preview", "revise", "natupy"):
        arg("out", "--out", "-o", type=Path, required=True)
    p.set_defaults(func=command, operation=op, fields=fields)
