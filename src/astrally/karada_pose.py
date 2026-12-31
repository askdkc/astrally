"""Launch the bundled Karada Pose web app."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


APP_DIR = Path(__file__).resolve().parents[2] / "tools" / "karada-pose"


def run(args: argparse.Namespace) -> int:
    """Serve the bundled pose editor until the user stops it."""
    if not (APP_DIR / "serve.mjs").is_file():
        print(
            "Karada Pose is bundled with the Astrally source checkout; "
            f"expected app files at {APP_DIR}",
            file=sys.stderr,
        )
        return 2
    node = shutil.which("node")
    if node is None:
        print("Karada Pose requires Node.js 22.15 or later.", file=sys.stderr)
        return 2
    try:
        return subprocess.run([node, "serve.mjs"], cwd=APP_DIR, check=False).returncode
    except KeyboardInterrupt:
        return 130


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register the `astrally karada-pose` command."""
    parser = subparsers.add_parser(
        "karada-pose", help="Launch the bundled Karada Pose body posing app"
    )
    parser.set_defaults(func=run)
