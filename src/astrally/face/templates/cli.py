"""Check neutral topology and keep rejected template identities out of production."""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

from astrally.movie.project import sha256

HERE = Path(__file__).parent
DATA = HERE / "data"
FAMILY = "StudioHead/1"
IDS = ()
SOURCE_SHA256 = "5712e7246f910f697769ba37aec36da827ef7e9a6d09098052f907bcf7130ea5"
IDENTITY = (
    "Cheek",
    "Jaw",
    "Chin",
    "Length",
    "Nose",
    "Spacing",
    "Aperture",
    "Tilt",
    "LidArc",
    "Iris",
    "BrowArc",
    "MouthWidth",
)


def register(commands):
    p = commands.add_parser("faces", help="Check the face asset inventory")
    sub = p.add_subparsers(dest="face_command", required=True)
    for op in ("list", "verify"):
        c = sub.add_parser(op)
        c.set_defaults(func=main)
        if op == "list":
            c.add_argument("--approved", action="store_true")


def verify_sources():
    source = DATA / "Studio.blend"
    if source.is_symlink() or sha256(source) != SOURCE_SHA256:
        raise ValueError("Changed neutral topology source")
    if any(DATA.glob("J[0-9][0-9].*")):
        raise ValueError("Retired sample detected in the installed inventory")
    return SOURCE_SHA256


def read_asset(key, verify=True):
    raise ValueError("Retired sample family. Use an approved project board.")


def sliders(pairs):
    result = {}
    for pair in pairs:
        key, _, raw = pair.partition("=")
        if key not in IDENTITY or "ID." + key in result:
            raise ValueError(f"Unknown or duplicate identity control {key}")
        value = float(raw)
        if not math.isfinite(value) or abs(value) > 1:
            raise ValueError(f"{key} must be in [-1,1]")
        result["ID." + key] = value
    return result


def derive(args):
    raise ValueError("Retired sample family. Use an approved project board.")


def execute(args):
    if args.face_command not in {"list", "verify"}:
        raise ValueError("Use astrally produce with a reviewed v3 character board")
    verified = args.face_command == "verify"
    if verified:
        verify_sources()
    return dict(
        templates=[],
        actor_samples=[],
        verified_hashes=verified,
        next="Use the approved master artwork and a reviewed v3 character board",
    )


def main(args: argparse.Namespace) -> int:
    try:
        print(json.dumps(execute(args), ensure_ascii=False, indent=None if args.json else 2))
        return 0
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
