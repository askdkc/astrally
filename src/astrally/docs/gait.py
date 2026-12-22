"""Expose the bundled gait videos as references, not animated rigs."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys

from .production import production_root


def show(args: argparse.Namespace) -> int:
    try:
        root = production_root() / "examples" / "gait"
        catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
        if args.clip is None:
            if args.json:
                print(json.dumps(catalog, ensure_ascii=False))
            else:
                for entry in catalog["clips"]:
                    print(f"{entry['id']}\t{entry['notes']}")
            return 0
        entry = next((row for row in catalog["clips"] if row["id"] == args.clip), None)
        if entry is None:
            raise ValueError(f"Gait reference missing from catalog: {args.clip}")
        path = root / f"{args.clip}.mp4"
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"Gait reference bytes do not match the catalog: {args.clip}")
        print(json.dumps({**entry, "path": str(path)}, ensure_ascii=False) if args.json else path)
        return 0
    except (OSError, ValueError) as exc:
        print(f"astrally docs gait: {exc}", file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    gait = commands.add_parser("gait", help="List references or locate a bundled 2D gait clip")
    gait.add_argument("clip", nargs="?", choices=tuple(f"runway-s{i}" for i in range(1, 6)))
    gait.set_defaults(func=show)
