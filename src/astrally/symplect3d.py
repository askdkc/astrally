"""Local symplect3d build and Lispect verification of its render QA reports."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

from astrally import lispect
from astrally.scripts.cel_law import tool_path, verify_program

# Source checkouts own their Cargo trees. Wheel installations keep the much
# larger offline dependency bundle beside the package in the tool environment.
_module = Path(__file__).resolve()
_root = (
    _module.parents[2] if _module.parents[1].name == "src" else Path(sys.prefix) / "share/astrally"
)
UPSTREAM = _root / "native" / "symplect3d"
VERSION = "0.5.0"
COMMIT = "54b0ff7c6c9176f73989d08f26eaeb99913a91fb"


def binary() -> Path:
    return UPSTREAM / "target" / "release" / "symplect3d"


def status() -> dict:
    from astrally.garment import ENGINE

    cargo = shutil.which("cargo", path=tool_path())
    return {
        "garment_binary": str(ENGINE) if ENGINE.is_file() else None,
        "upstream_version": VERSION,
        "upstream_commit": COMMIT,
        "source_present": (UPSTREAM / "src" / "lib.rs").is_file(),
        "vendored_crates": (UPSTREAM / "vendor").is_dir(),
        "cargo_available": cargo is not None,
        "binary": str(binary()) if binary().is_file() else None,
        "lispect_available": lispect.compiler(trusted_path=tool_path()) is not None,
        "z3_available": shutil.which("z3", path=tool_path()) is not None,
        "build_is_offline": True,
    }


def build(*, wgpu: bool = False) -> int:
    if not (UPSTREAM / "Cargo.toml").is_file():
        raise ValueError(f"Install the matching native Symplect3D sources under {UPSTREAM.parent}")
    cargo = shutil.which("cargo", path=tool_path())
    if not cargo:
        raise ValueError("Rust Cargo is required to build the local symplect3d source")
    cmd = [cargo, "build", "--release", "--locked", "--offline"]
    if wgpu:
        cmd.extend(["--features", "wgpu"])
    result = subprocess.run(cmd, cwd=UPSTREAM, check=False)
    if result.returncode == 0:
        from astrally.garment import CRATE, ENGINE

        result = subprocess.run(
            [
                cargo,
                "build",
                "--release",
                "--locked",
                "--offline",
                "--manifest-path",
                str(CRATE / "Cargo.toml"),
            ],
            cwd=UPSTREAM,
            check=False,
        )
        if result.returncode == 0:
            print(binary())
            print(ENGINE)
    return result.returncode


def qa_program(report: dict) -> str:
    """Translate measured renderer QA facts into a closed Lispect theorem."""
    if not isinstance(report, dict):
        raise ValueError("Expected a symplect3d QA JSON object")
    fields = (
        "width",
        "height",
        "frame",
        "geometry_parity_mismatch_px",
        "beauty_crc32",
        "clay_crc32",
        "clay_max_chroma_diff",
        "clay_non_neutral_px",
    )
    facts = {}
    for key in fields:
        value = report.get(key)
        if type(value) is not int or value < 0 or value >= 2**63:
            raise ValueError(f"Invalid symplect3d QA integer: {key}")
        facts[key] = value
    if not isinstance(report.get("scene"), str) or not report["scene"]:
        raise ValueError("Missing symplect3d QA scene")
    geometry_hash = report.get("geometry_hash")
    if (
        not isinstance(geometry_hash, str)
        or len(geometry_hash) != 16
        or any(c not in "0123456789abcdef" for c in geometry_hash)
    ):
        raise ValueError("Invalid symplect3d geometry hash")
    if type(report.get("pass")) is not bool:
        raise ValueError("Invalid symplect3d QA pass flag")
    width, height = facts["width"], facts["height"]
    if not (1 <= width <= 32768 and 1 <= height <= 32768):
        raise ValueError("Symplect3d QA dimensions are out of range")
    pixels = width * height
    if pixels > 67108864:
        raise ValueError("Symplect3d QA pixel count is out of range")
    if facts["beauty_crc32"] > 0xFFFFFFFF or facts["clay_crc32"] > 0xFFFFFFFF:
        raise ValueError("Invalid symplect3d image checksum")
    if facts["clay_max_chroma_diff"] > 255:
        raise ValueError("Invalid symplect3d chroma difference")

    return f"""
(defthm symplect3d_render_qa ((n i64))
  (requires (= n {pixels}))
  (and (= n (* {width} {height}))
       (= {facts["geometry_parity_mismatch_px"]} 0)
       (= {facts["clay_max_chroma_diff"]} 0)
       (= {facts["clay_non_neutral_px"]} 0)
       (<= {facts["beauty_crc32"]} 4294967295)
       (<= {facts["clay_crc32"]} 4294967295)
       (= {int(report["pass"])} 1)))
"""


def check(path: Path, proof_path: Path) -> dict:
    for candidate in (path, proof_path):
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError(f"Expected a regular symplect3d file: {candidate.name}")
    if not binary().is_file():
        raise ValueError("Build the vendored symplect3d engine first")
    verified = subprocess.run(
        [str(binary()), "verify", str(proof_path.resolve())], capture_output=True, text=True
    )
    if verified.returncode:
        detail = (verified.stderr or verified.stdout).strip()
        raise ValueError(f"symplect3d proof verification failed: {detail[:500]}")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        proof_data = json.loads(proof_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid symplect3d QA or render proof JSON") from exc
    artifacts = proof_data.get("artifacts") if isinstance(proof_data, dict) else None
    if not isinstance(artifacts, list):
        raise ValueError("Missing symplect3d proof artifact inventory")
    qa_paths = [
        entry.get("path")
        for entry in artifacts
        if isinstance(entry, dict) and entry.get("role") == "qa"
    ]
    resolved = path.resolve()
    proof_root = proof_path.resolve().parent
    bound = False
    for name in qa_paths:
        if not isinstance(name, str):
            continue
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe QA path in symplect3d proof")
        if (proof_root / Path(*relative.parts)).resolve() == resolved:
            bound = True
    if not bound:
        raise ValueError("QA report is not an artifact listed in the verified render proof")
    proof_qa = proof_data.get("qa")
    if not isinstance(proof_qa, list) or len(proof_qa) != 1:
        raise ValueError("Lispect QA check currently requires a one-frame render proof")
    recorded = proof_qa[0]
    for key in (
        "frame",
        "geometry_hash",
        "geometry_parity_mismatch_px",
        "beauty_crc32",
        "clay_crc32",
        "clay_max_chroma_diff",
        "clay_non_neutral_px",
        "pass",
    ):
        if report.get(key) != recorded.get(key):
            raise ValueError(f"QA report differs from verified proof: {key}")
    proof = verify_program(qa_program(report), 1, subject="symplect3d render QA")
    return {
        "status": "proved",
        "report": str(path.resolve()),
        "scene": report["scene"],
        "frame": report["frame"],
        "resolution": [report["width"], report["height"]],
        "geometry_hash": report["geometry_hash"],
        "lispect": proof,
    }


def dispatch(args: argparse.Namespace) -> int:
    try:
        if args.action == "status":
            print(json.dumps(status(), indent=2))
            return 0
        if args.action == "build":
            return build(wgpu=args.wgpu)
        if args.action in {"garment", "garment-check"}:
            from astrally.garment import run, verify

            action = run if args.action == "garment" else verify
            report = action(args.source, args.out, audit=args.audit)
            print(json.dumps(report, indent=2))
            return 0 if report["technical_pass"] else 2
        if args.action == "check":
            print(json.dumps(check(args.report, args.proof), indent=2))
            return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"symplect3d: {exc}", file=sys.stderr)
        return 2
    return 2


def register(commands) -> None:
    parser = commands.add_parser(
        "symplect3d", help="Build local symplect3d, simulate garments and verify QA with Lispect"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="Check the vendored source, tools, and local build")
    build_parser = actions.add_parser("build", help="Build from vendored crates without network")
    build_parser.add_argument(
        "--wgpu", action="store_true", help="Compile the optional GPU backend"
    )
    verify = actions.add_parser("check", help="Verify and prove one symplect3d render QA report")
    verify.add_argument("report", type=Path)
    verify.add_argument("--proof", type=Path, required=True)
    for name, help_text in (
        ("garment", "Simulate an evaluated garment shot in a new cache directory"),
        ("garment-check", "Replay the input and verify the saved cache with Lispect"),
    ):
        cloth = actions.add_parser(name, help=help_text)
        cloth.add_argument("source", type=Path)
        cloth.add_argument("out", type=Path)
        cloth.add_argument(
            "--audit", action="store_true", help="Inspect supplied motion instead of solving"
        )
    parser.set_defaults(func=dispatch)
