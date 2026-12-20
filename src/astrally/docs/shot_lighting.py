"""CLI integration for the shared shot-lighting planner."""

import argparse
import json
import sys
from pathlib import Path

from astrally.production.shot_lighting import compile_lighting, pattern_catalog


def run(args: argparse.Namespace) -> int:
    try:
        if args.visibility:
            from astrally.production.lighting_visibility import review_visibility

            result = review_visibility(
                json.loads(args.visibility.read_text(encoding="utf-8")), args.visibility.parent
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if result["status"] == "blocked" else 0
        if args.review:
            from astrally.production.lighting_review import review_lighting

            result = review_lighting(
                json.loads(args.review.read_text(encoding="utf-8")), args.review.parent
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if result["status"] == "blocked" else 0
        result = (
            compile_lighting(json.loads(args.brief.read_text(encoding="utf-8")))
            if args.brief
            else pattern_catalog()
        )
    except (ValueError, OSError) as exc:
        print(
            json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    command = sub.add_parser(
        "lighting", help="List shot lighting patterns or compile a matched review plan"
    )
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--brief", type=Path, metavar="LIGHTING_JSON")
    mode.add_argument("--review", type=Path, metavar="REVIEW_JSON")
    mode.add_argument("--visibility", type=Path, metavar="VISIBILITY_JSON")
    command.set_defaults(func=run)
