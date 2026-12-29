"""Gate delivery of a still on explicit, revision-bound output inspection."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 25_000_000
HAND_CHECKS = {
    "left_articulation": "Screen-left finger roots, joints and visible tips",
    "right_articulation": "Screen-right finger roots, joints and visible tips",
    "occlusion": "Finger ownership and visibility across the overlapping hands",
    "contact": "Required crossing or contact for this exact phase",
    "line_finish": "Silhouette, nail placement and readability of the delivered line",
}
PRODUCTION_CHECKS = {
    "shot_framing": "Scale and framing matched to the production art",
    "costume_identity": "Character-owned cuffs and costume shapes matched to the production art",
}
FINISHED_CHECKS = {
    "palette_materials": "Approved colors, fabric and metal read correctly",
    "lighting_background": "Approved lighting, location and spatial depth",
}
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=2000)]


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Reference(StrictRecord):
    id: Name
    version: Name
    sha256: Sha | None = None


RegionName = Annotated[str, StringConstraints(pattern=r"^\S(?:.*\S)?$", max_length=160)]
Box = tuple[int, int, int, int]


class CostumeRegion(StrictRecord):
    reference: Box
    candidate: Box


class Spec(StrictRecord):
    costume_regions: dict[RegionName, CostumeRegion] | None = Field(
        default=None, min_length=1, max_length=64
    )
    cut: Name
    phase: Name
    producer: Name
    pose_reference: Reference
    production_reference: Reference
    framing_reference: Reference | None = None
    stage: Literal["line_art", "finished_still"]
    standard: Literal["hand_cel"]


class Finding(StrictRecord):
    verdict: Literal["pass", "fail", "uncertain"]
    candidate_region: tuple[int, int, int, int]
    reference_region: tuple[float, float, float, float]
    observation: Note


class Review(StrictRecord):
    candidate_sha256: Sha
    spec_sha256: Sha
    reviewer: Name
    findings: dict[str, Finding]


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as source:
        payload = source.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"Input exceeds size limit: {path.name}")
    return payload


def reject_duplicate_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate evidence field: {key}")
        result[key] = value
    return result


def record_bytes(path: Path) -> bytes:
    payload = read_bounded(path, 128 * 1024)
    json.loads(payload, object_pairs_hook=reject_duplicate_fields)
    return payload


def decode_rgba(payload: bytes) -> tuple[Image.Image, str]:
    # Pillow's header-only open does not prove the raster can be decoded.
    with Image.open(io.BytesIO(payload)) as image:
        if image.format not in {"PNG", "JPEG"} or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Output check requires a single still PNG or JPEG")
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("Still exceeds pixel limit")
        image_format = image.format
        image.verify()
    with Image.open(io.BytesIO(payload)) as image:
        if image.getexif().get(274, 1) != 1:
            raise ValueError("Normalize orientation before drawing review regions")
        rgba = image.convert("RGBA")
    return rgba, image_format


def visible_rgb(rgba: Image.Image) -> Image.Image:
    background = Image.new("RGBA", rgba.size, "white")
    return Image.alpha_composite(background, rgba).convert("RGB")


def decode_still(payload: bytes) -> tuple[Image.Image, str]:
    rgba, image_format = decode_rgba(payload)
    return visible_rgb(rgba), image_format


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def witness_extrema(image: Image.Image, finding: Finding) -> int:
    x0, y0, x1, y1 = finding.candidate_region
    if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height):
        raise ValueError("Candidate witness lies outside decoded image")
    left, top, right, bottom = finding.reference_region
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("Reference witness must be a normalized rectangle")
    colors = image.crop((x0, y0, x1, y1)).getextrema()
    variation = max(hi - lo for lo, hi in colors)
    if variation == 0:
        raise ValueError("Candidate witness is blank or flat")
    return variation


def reference_role(check: str) -> str:
    if check in HAND_CHECKS:
        return "pose"
    if check == "shot_framing":
        return "framing"
    return "production"


def check_costume(candidate: Image.Image, spec: Spec, reference: bytes) -> dict[str, Any]:
    import numpy as np

    from .opencv_accel import costume_diff

    if digest(reference) != spec.production_reference.sha256:
        raise ValueError("Costume check requires matching production_reference.sha256")
    art, _ = decode_rgba(reference)
    results = {}
    remaining = MAX_PIXELS
    if not spec.costume_regions:
        raise ValueError("Missing costume regions")
    for name, region in spec.costume_regions.items():
        for image, (x, y, right, bottom) in (
            (art, region.reference),
            (candidate, region.candidate),
        ):
            if not (0 <= x < right <= image.width and 0 <= y < bottom <= image.height):
                raise ValueError(f"Costume region outside image: {name}")
        x, y, right, bottom = region.candidate
        w, h = right - x, bottom - y
        remaining -= w * h
        if remaining < 0:
            raise ValueError("Costume regions exceed total pixel limit")
        left, top, end, base = region.reference
        if (end - left, base - top) != (w, h):
            raise ValueError(f"Costume region sizes differ: {name}")
        ref = art.crop(region.reference)
        if not any(lo != hi for lo, hi in visible_rgb(ref).getextrema()):
            raise ValueError(f"Flat costume reference: {name}")
        count, bounds, backend = costume_diff(
            np.asarray(ref), np.asarray(candidate.crop(region.candidate))
        )
        results[name] = {
            **region.model_dump(),
            "pixels": w * h,
            "changed_pixels": count,
            "difference_box": [v + d for v, d in zip(bounds, (x, y, x, y), strict=True)]
            if bounds
            else None,
            "matched": count == 0,
        }
    return {
        "backend": backend,
        "regions": results,
        "matched": all(r["matched"] for r in results.values()),
    }


def review_still(
    payload: bytes,
    spec_data: bytes,
    review_data: bytes | None,
    costume_reference: bytes | None = None,
) -> dict[str, Any]:
    """Inspect the decoded bytes and apply the supplied, scoped visual findings."""
    spec = Spec.model_validate_json(spec_data)
    if (spec.costume_regions is None) != (costume_reference is None):
        raise ValueError("Supply costume_regions and costume_reference together")
    image, image_format = decode_rgba(payload)
    requirements = HAND_CHECKS | PRODUCTION_CHECKS
    if spec.stage == "finished_still":
        requirements |= FINISHED_CHECKS
    framing = spec.framing_reference or spec.production_reference
    report: dict[str, Any] = {
        "cut": spec.cut,
        "phase": spec.phase,
        "stage": spec.stage,
        "pose_reference": spec.pose_reference.model_dump(exclude_none=True),
        "production_reference": spec.production_reference.model_dump(exclude_none=True),
        "framing_reference": framing.model_dump(exclude_none=True),
        "candidate_sha256": digest(payload),
        "spec_sha256": digest(spec_data),
        "size": list(image.size),
        "format": image_format,
        "required": requirements,
        "status": "awaiting_review",
        "suitable_for_staging": False,
        "artistic_approval": False,
    }
    mismatch = False
    if costume_reference is not None:
        report["costume_check"] = check_costume(image, spec, costume_reference)
        mismatch = not report["costume_check"]["matched"]
        if mismatch:
            report.update(status="revise", failed=["costume_identity"])
    if review_data is None:
        return report
    review = Review.model_validate_json(review_data)
    if review.candidate_sha256 != report["candidate_sha256"]:
        raise ValueError("Review belongs to a different candidate")
    if review.spec_sha256 != report["spec_sha256"]:
        raise ValueError("Review belongs to a different shot specification")
    if review.findings.keys() != requirements.keys():
        raise ValueError("Review must account for every required check, exactly once")

    image = visible_rgb(image)
    findings = {
        check: {
            **finding.model_dump(),
            "reference_role": reference_role(check),
            "candidate_witness_channel_range": witness_extrema(image, finding),
        }
        for check, finding in review.findings.items()
    }
    failed = [check for check in requirements if review.findings[check].verdict == "fail"]
    uncertain = [check for check in requirements if review.findings[check].verdict == "uncertain"]
    if not failed and not uncertain and review.reviewer.casefold() == spec.producer.casefold():
        raise ValueError("Producer may document a veto, but may not clear their own output")
    if mismatch and "costume_identity" not in failed:
        failed.append("costume_identity")
    cleared = not failed and not uncertain
    report.update(
        status="revise" if failed else "awaiting_review" if uncertain else "reviewed",
        reviewer=review.reviewer,
        failed=failed,
        unresolved=uncertain,
        findings=findings,
        suitable_for_staging=cleared,
    )
    return report


def stage_verified_still(destination: Path, payload: bytes, image_format: str) -> None:
    """Store the inspected bytes atomically, never replacing a destination."""
    suffixes = {"PNG": {".png"}, "JPEG": {".jpg", ".jpeg"}}
    if destination.suffix.lower() not in suffixes[image_format]:
        raise ValueError("Staging suffix must match the decoded format")
    work = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=".stage-",
            delete=False,
        ) as f:
            work = Path(f.name)
            f.write(payload)
        os.link(work, destination)
    finally:
        if work is not None:
            work.unlink()


def command(args: argparse.Namespace) -> int:
    try:
        payload = read_bounded(args.image, MAX_BYTES)
        spec = record_bytes(args.spec)
        review = record_bytes(args.review) if args.review is not None else None
        reference = (
            read_bounded(args.costume_reference, MAX_BYTES) if args.costume_reference else None
        )
        result = review_still(payload, spec, review, reference)
        if result["suitable_for_staging"] and args.stage is not None:
            stage_verified_still(args.stage, payload, result["format"])
            result["staged"] = str(args.stage)
    except (OSError, ValueError, Image.DecompressionBombError) as err:
        print(f"output-check stopped: {err}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result["suitable_for_staging"] else 3


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("output-check", help="Review actual output before staging")
    parser.add_argument("image", type=Path)
    parser.add_argument("spec", type=Path)
    parser.add_argument(
        "--costume-reference", type=Path, help="Pinned production image for costume_regions"
    )
    parser.add_argument("--review", type=Path, help="Visual review obtained by the operator")
    parser.add_argument("--stage", type=Path, help="Stage the inspected still locally if cleared")
    parser.set_defaults(func=command)
