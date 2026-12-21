"""Read shared color recommendations or measure a palette and display frame."""

import argparse
import json
import sys
from pathlib import Path

from astrally.docs.production import production_root
from astrally.production.color_quality import report


def run(args: argparse.Namespace) -> int:
    try:
        result = report(args.frame, args.swatches, device=args.device)
        if args.frame is None and args.swatches is None:
            guide = production_root() / "docs/ColorQuality.md"
            result["content"] = guide.read_text(encoding="utf-8")
            if not args.json:
                print(result["content"], end="")
                return 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, SyntaxError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    command = commands.add_parser(
        "color-quality", help="Read CG and cel color guidance or inspect colors"
    )
    command.add_argument(
        "--swatches", nargs="+", metavar="HEX", help="1–64 quoted sRGB '#RRGGBB' colors"
    )
    command.add_argument("--frame", type=Path, metavar="PNG", help="Count visible RGB8 endpoints")
    command.add_argument("--device", choices=("cpu", "metal"), default="cpu")
    command.set_defaults(func=run)
