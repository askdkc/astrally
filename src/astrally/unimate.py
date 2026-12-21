"""Read-only check of a single-rig UniMate sample batch before mesh driving."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, Field

from astrally.export.scene_transfer import Glb
from astrally.movie.project import Text, read_json, sha256

# Compare the frame identifier recorded by UniMate. Never unpickle cond.npy
# or open checkpoint / asset paths supplied by the sampler.
Frame = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


class Asset(BaseModel):
    joint_names: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)
    frame_digest: Frame


class Sample(BaseModel):
    asset: str
    kind: Literal["sample", "ground_truth"]
    frame_digest: Frame
    run: int = Field(ge=0)
    prompt: str


class Run(BaseModel):
    mode: Text
    checkpoint: Text
    seed: int | None
    cfg_scale: float = Field(allow_inf_nan=False)


class Manifest(BaseModel):
    format: Literal["unimate-samples/1"]
    motions_dir: Literal["motions"]
    assets: dict[str, Asset] = Field(min_length=1, max_length=1)
    samples: dict[str, Sample]
    runs: list[Run]


def _check_rig(rig: Path, asset: Asset) -> None:
    doc = Glb(rig.read_bytes()).doc
    if not doc.get("skins"):
        raise ValueError("Expected a skinned canonical GLB from rig_preprocess")
    extras = [
        node["extras"]
        for node in doc["nodes"]
        if isinstance(node, dict) and isinstance(node.get("extras"), dict)
    ]
    orders = [e["canonical_joint_order"] for e in extras if "canonical_joint_order" in e]
    frames = [e["canonical_frame_digest"] for e in extras if "canonical_frame_digest" in e]
    # Blender can store the ordered names as a JSON string in node extras.
    if not orders or any(
        (json.loads(order) if isinstance(order, str) else order) != asset.joint_names
        for order in orders
    ):
        raise ValueError("Missing or mismatched canonical joint order")
    if not frames:
        raise ValueError(
            "Joint order matches but canonical_frame_digest is missing. Rebuild the canonical "
            "GLB from the source rig with current rig_preprocess and sample again."
        )
    if any(frame != asset.frame_digest for frame in frames):
        raise ValueError("Mismatched canonical frame digest")


def check(samples: Path, rig: Path) -> dict:
    root = samples.resolve(strict=True)
    source = root / "manifest.json"
    if source.is_symlink():
        raise ValueError("Expected a local manifest.json")
    manifest = Manifest.model_validate(read_json(source), strict=True)
    name, asset = next(iter(manifest.assets.items()))
    _check_rig(rig, asset)
    motions = {}
    for filename, sample in manifest.samples.items():
        if sample.asset != name or sample.frame_digest != asset.frame_digest:
            raise ValueError(f"{filename}: sample belongs to another asset or canonical frame")
        if sample.run >= len(manifest.runs):
            raise ValueError(f"{filename}: missing sampler run")
        path = root / "motions" / filename
        if (
            path.name != filename
            or path.suffix != ".npy"
            or path.resolve() != path
            or not path.is_file()
        ):
            raise ValueError(f"{filename}: expected a local motion filename")
        motion = np.lib.format.open_memmap(path, mode="r")
        if (
            motion.ndim != 3
            or not motion.size
            or motion.shape[1] != len(asset.joint_names)
            or motion.dtype.kind != "f"
            or not np.isfinite(motion).all()
        ):
            raise ValueError(f"{filename}: expected finite motion [frames, joints, features]")
        motions[filename] = {
            "kind": sample.kind,
            "prompt": sample.prompt,
            "run": manifest.runs[sample.run].model_dump(),
            "frames": motion.shape[0],
            "sha256": sha256(path),
        }
    if not any(row["kind"] == "sample" for row in motions.values()):
        raise ValueError("No generated UniMate samples")
    return {
        "asset": name,
        "joints": len(asset.joint_names),
        "frame_digest": asset.frame_digest,
        "canonical_glb_sha256": sha256(rig),
        "manifest_sha256": sha256(source),
        "motions": motions,
        "visual_review": "pending",
    }


def command(args: argparse.Namespace) -> int:
    try:
        report = check(args.samples, args.rig)
    except (ValueError, OSError, KeyError, IndexError, TypeError, EOFError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False))
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("unimate-check", help="Check UniMate samples against one rig")
    parser.add_argument("samples", type=Path, help="Directory with manifest.json and motions/")
    parser.add_argument("rig", type=Path, help="Canonical GLB from rig_preprocess")
    parser.set_defaults(func=command)
