"""Expose the named tools bundled with Blender Agent Skills."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from astrally.docs.production import production_root

from .runner import resolve_blender


def run(args: argparse.Namespace) -> int:
    if args.preview or args.sequence:
        from .take import capture

        try:
            if not args.blend or args.require_pass or args.options:
                raise ValueError(
                    "Use --blend FILE with --preview or --sequence and no tool options"
                )
            print(json.dumps(capture(args), ensure_ascii=False))
            return 0
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
            return 2
    if (
        args.resume
        or args.at
        or any(x is not None for x in (args.percent, args.samples, args.backend))
    ):
        print("Take settings require --preview or --sequence.", file=sys.stderr)
        return 2
    runner = production_root() / ".agents/skills/blender-core/scripts/run_in_blender.py"
    command = [sys.executable, str(runner)]
    env = os.environ.copy()
    if args.list:
        if args.blend or args.empty or args.require_pass or args.options:
            print("Use --list alone to inspect Blender tools.", file=sys.stderr)
            return 2
        command.append("--list")
    else:
        if args.options and args.options[0] != "--":
            print("Place tool options after --.", file=sys.stderr)
            return 2
        if args.blend:
            command += ["--blend", args.blend]
        if args.empty:
            command.append("--empty")
        if args.require_pass:
            command.append("--require-pass")
        command += ["--astrally", "--tool", args.tool, *args.options]
        executable = resolve_blender(env.get("BLENDER_PATH") or env.get("BLENDER_EXE"))
        if env.get("BLENDER_PATH") or env.get("BLENDER_EXE"):
            override = shutil.which(executable)
            if not override:
                print(f"Blender executable not found at {executable}", file=sys.stderr)
                return 2
            env["BLENDER_EXE"] = override
    return subprocess.run(command, env=env, check=False).returncode


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("blender", help="List or run the bundled Blender tools")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="List tools without starting Blender")
    mode.add_argument("--tool", help="Run a named tool on a saved file or factory scene")
    mode.add_argument(
        "--preview", type=Path, metavar="DIR", help="Render five stills or --at frames"
    )
    mode.add_argument(
        "--sequence", type=Path, metavar="DIR", help="Render all PNGs and a silent MP4"
    )
    take = parser.add_argument_group("headless takes from a self-contained --blend")
    take.add_argument("--at", type=int, nargs="+", help="Exact Blender frame numbers for --preview")
    take.add_argument("--backend", choices=["cycles-metal", "cycles-cpu", "eevee"])
    take.add_argument(
        "--percent", type=int, help="Resolution percentage (preview 50, sequence 100)"
    )
    take.add_argument(
        "--samples",
        type=int,
        help="Override samples (preview caps Cycles at 32, EEVEE at 16 by default)",
    )
    take.add_argument(
        "--resume", action="store_true", help="Continue an interrupted, matching take"
    )
    scene = parser.add_mutually_exclusive_group()
    scene.add_argument("--blend", help="Input .blend file")
    scene.add_argument("--empty", action="store_true", help="Start from an empty scene")
    parser.add_argument("--require-pass", action="store_true", help="Require a passing check")
    parser.add_argument("options", nargs=argparse.REMAINDER, help="-- followed by tool options")
    parser.set_defaults(func=run)
