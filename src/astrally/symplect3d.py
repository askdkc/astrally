"""Lispect-gated bridge to the optional symplect3d Rust CLI."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

from astrally.scripts.cel_law import tool_path, verify_program

OPERATIONS = {
    "info": 1,
    "list-scenes": 2,
    "render": 3,
    "verify": 4,
    "benchmark": 5,
    "autotune": 6,
    "parity": 7,
    "audio": 8,
}

LAW = """
(defun operation-code ((op i64)) i64
  (if (= op 0) 1
    (if (= op 1) 2
      (if (= op 2) 3
        (if (= op 3) 4
          (if (= op 4) 5
            (if (= op 5) 6
              (if (= op 6) 7
                (if (= op 7) 8 0)))))))))
(defthm dispatch-only-supported-operation ((op i64))
  (requires (and (>= op 0) (<= op 7)))
  (and (>= (operation-code op) 1) (<= (operation-code op) 8)))
"""


def executable() -> str | None:
    return shutil.which("symplect3d", path=tool_path())


def dispatch(args: argparse.Namespace) -> int:
    operation = args.operation
    try:
        verify_program(LAW, 1, subject="symplect3d dispatch")
    except (OSError, ValueError) as exc:
        print(f"symplect3d dispatch blocked: {exc}", file=sys.stderr)
        return 2

    command = executable()
    if not command:
        print(
            "symplect3d CLI is not installed; install the upstream v0.5.0 CLI and put it on PATH",
            file=sys.stderr,
        )
        return 2

    result = subprocess.run([command, operation, *args.engine_args], check=False)
    return result.returncode


def register(commands) -> None:
    parser = commands.add_parser(
        "symplect3d", help="Run the optional symplect3d Rust engine through Lispect"
    )
    parser.add_argument("operation", choices=tuple(OPERATIONS))
    parser.add_argument(
        "engine_args", nargs=argparse.REMAINDER, help="Arguments passed to symplect3d"
    )
    parser.set_defaults(func=dispatch)


def status() -> dict:
    return {
        "engine": executable(),
        "operations": list(OPERATIONS),
        "lispect_required": True,
        "upstream": "https://github.com/tuzuminami/symplect3d",
    }
