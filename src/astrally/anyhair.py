"""Convert a polygon hair shell with bundled or external AnyHair."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

from astrally.movie.project import read_json, sha256

GROOM = {"groom": "ue-abc", "scalp": "scalp-obj"}
CARDS = {"cards": "glb"}
TARGETS = {"groom": GROOM, "cards": CARDS, "both": GROOM | CARDS}
BUNDLED_ROOT = Path(__file__).resolve().parents[2] / "tools" / "any-hair"


def _cli() -> list[str]:
    if (BUNDLED_ROOT / "anyhair" / "__main__.py").is_file():
        return [sys.executable, "-m", "anyhair"]
    if find_spec("anyhair") is not None:
        return [sys.executable, "-I", "-m", "anyhair"]
    executable = shutil.which("anyhair")
    if not executable:
        raise ValueError(
            "Build the bundled AnyHair native core or install the standalone CLI. "
            "See astrally docs prompts anyhair"
        )
    return [executable]


def _check_outputs(out: Path, target: str) -> dict:
    path = out / "manifest.json"
    if path.is_symlink():
        raise ValueError("Expected a local AnyHair manifest")
    manifest = read_json(path)
    if manifest["schema"] != "anyhair.manifest.v1" or manifest["dry_run"] is not False:
        raise ValueError("Expected an AnyHair conversion manifest")
    expected = TARGETS[target].copy()
    for item in manifest["artifacts"]:
        file = Path(item["path"])
        if (
            item["kind"] not in expected
            or expected.pop(item["kind"]) != item["format"]
            or file.parent != out
            or file.is_symlink()
            or not file.is_file()
            or not item["bytes"]
            or file.stat().st_size != item["bytes"]
            or sha256(file) != item["sha256"]
        ):
            raise ValueError(f"Unexpected or mismatched AnyHair artifact: {file}")
    if expected:
        raise ValueError(f"Missing AnyHair outputs: {', '.join(expected)}")
    return {
        "anyhair": manifest["anyhair"],
        "manifest": str(path),
        "manifest_sha256": sha256(path),
        "artifacts": manifest["artifacts"],
        "visual_review": "pending",
    }


def _arguments(args: argparse.Namespace, paths: dict[str, Path], out: Path) -> list[str]:
    cmd = [
        *_cli(),
        "convert",
        str(paths["hair"]),
        "-o",
        str(out),
        "--backend",
        "standalone",
        "--target",
        args.target,
        "--json",
    ]
    if args.target != "cards":
        cmd.extend(["--groom-format", "ue-abc,scalp-obj"])
    if args.target != "groom":
        cmd.extend(["--card-format", "glb"])
    for name in ("head", "scalp"):
        if name in paths:
            cmd.extend([f"--{name}", str(paths[name])])
    for name in ("part", "scale", "up_axis", "style", "groom_preset", "card_preset"):
        value = getattr(args, name)
        if value is not None:
            cmd.append(f"--{name.replace('_', '-')}={value}")
    if args.plan:
        cmd.append("--dry-run")
    return cmd


def convert(args: argparse.Namespace) -> dict:
    out = args.out.absolute()
    if out.exists() or out.is_symlink():
        raise ValueError(f"Choose a new AnyHair output directory: {out}")
    out = out.resolve()
    inputs = {"hair": args.mesh, "head": args.head, "scalp": args.scalp}
    paths = {k: v.resolve(strict=True) for k, v in inputs.items() if v is not None}
    for file in paths.values():
        if not file.is_file() or file.suffix.lower() not in {".glb", ".gltf", ".obj", ".ply"}:
            raise ValueError(f"Expected a standalone GLB, glTF, OBJ or PLY mesh: {file}")
    cmd = _arguments(args, paths, out)
    hashes = {k: sha256(v) for k, v in paths.items()}
    if not args.plan:
        out.mkdir(parents=True)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=BUNDLED_ROOT if cmd[:3] == [sys.executable, "-m", "anyhair"] else None,
    )
    try:
        result = json.loads(proc.stdout)
    except ValueError as exc:
        raise ValueError(
            f"AnyHair failed: {proc.stderr.strip()[-1000:] or proc.returncode}"
        ) from exc
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object from AnyHair")
    if proc.returncode or result.get("ok") is not True:
        raise ValueError(f"AnyHair failed: {result.get('error', proc.stderr.strip()[-1000:])}")
    if result.get("dry_run") is not args.plan:
        raise ValueError("Unexpected AnyHair execution mode")
    if args.plan:
        return result
    if any(sha256(v) != hashes[k] for k, v in paths.items()):
        raise ValueError("AnyHair input changed during conversion")
    report = _check_outputs(out, args.target)
    report["input"] = result["input"]
    report["input_sha256"] = hashes
    return report


def command(args: argparse.Namespace) -> int:
    try:
        report = convert(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False))
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "anyhair", help="Convert a hair mesh to a groom or beta hair cards"
    )
    parser.add_argument("mesh", type=Path, help="Polygon hair shell (GLB, glTF, OBJ or PLY)")
    parser.add_argument("-o", "--out", type=Path, required=True, help="New output directory")
    parser.add_argument(
        "--plan", action="store_true", help="Inspect inputs without solving or writing"
    )
    parser.add_argument("--target", choices=TARGETS, default="groom")
    parser.add_argument("--part", help="Comma-separated glTF node or mesh names")
    parser.add_argument("--head", type=Path, help="Collision mesh in the same space")
    parser.add_argument("--scalp", type=Path, help="UV-mapped scalp for root binding")
    parser.add_argument("--scale", type=float, help="Metres per input unit")
    parser.add_argument("--up-axis", choices=("auto", "y", "z"))
    parser.add_argument("--style", choices=("ANIME", "REALISTIC"), help="Card style")
    parser.add_argument("--groom-preset", choices=("LIGHT", "STANDARD", "HERO"))
    parser.add_argument("--card-preset", choices=("LOW", "MEDIUM", "HIGH", "ULTRA"))
    parser.set_defaults(func=command)
