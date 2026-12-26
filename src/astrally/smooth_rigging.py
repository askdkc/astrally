"""Run the reviewed, separately supplied Conceptual Smooth Rigging motion audit."""

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

SKILL = "conceptual-smooth-rigging"
REVISION = "82c346fbb85dd340042d879413f193c151f1019a"
AUDIT_SHA256 = "eeb25f7e6d3c75b95e369dfc0d53d8ff822e5a4e7de5205e813f1c0313ab7537"


def command(args: argparse.Namespace) -> int:
    try:
        script = (args.skill / "scripts/measure_motion.py").read_bytes()
        if hashlib.sha256(script).hexdigest() != AUDIT_SHA256:
            raise ValueError(f"Unexpected measure_motion.py. Use {SKILL} at {REVISION}")
        # Run the exact verified bytes, isolated from the checkout's Python modules.
        argv = [sys.executable, "-I", "-S", "-c", script.decode(), str(args.trace.absolute())]
        if args.output:
            argv.extend(["-o", str(args.output.absolute())])
        return subprocess.run(argv, check=False).returncode
    except (OSError, ValueError) as exc:
        print(f"{exc}\nSee astrally docs prompts {SKILL}", file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "rig-motion-check", help="Measure support-relative slip, flight and joint rotation (JSON)"
    )
    parser.add_argument("trace", type=Path, help="Evaluated motion-data JSON")
    parser.add_argument(
        "--skill",
        type=Path,
        default=Path("local-engine") / SKILL,
        help="Path to the external conceptual-smooth-rigging skill",
    )
    parser.add_argument("-o", "--output", type=Path, help="New report file (default stdout)")
    parser.set_defaults(func=command)
