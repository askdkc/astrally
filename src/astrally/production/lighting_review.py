"""Review matched rendered frames without treating statistics as artistic approval."""

from __future__ import annotations

from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

from astrally.production.shot_lighting import Label, LightingBrief, compile_lighting

Codes = Annotated[FiniteFloat, Field(ge=0, le=255)]
Exact = Annotated[str, StringConstraints(pattern=r"^\d{1,12}(/\d{1,12})?$")]
SHA = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Asset(StrictRecord):
    file: Label
    sha256: SHA

    def open_png(self, root: Path, mode: str) -> np.ndarray:
        path = (root / self.file).resolve()
        if Path(self.file).is_absolute() or not path.is_relative_to(root):
            raise ValueError(f"Lighting assets must stay next to the manifest: {self.file}")
        data = path.read_bytes()
        if sha256(data).hexdigest() != self.sha256:
            raise ValueError(f"Lighting asset digest mismatch: {self.file}")
        with Image.open(BytesIO(data)) as image:
            if (
                image.format != "PNG"
                or image.mode != mode
                or image.width * image.height > 16_777_216
            ):
                raise ValueError(f"Expected bounded {mode} PNG: {self.file}")
            return np.asarray(image)


class RenderState(StrictRecord):
    editable_scene: Label
    camera: Label
    motion: Label
    materials: Label
    display_transform: Label
    exposure: FiniteFloat


class Frame(StrictRecord):
    index: Annotated[int, Field(ge=0)]
    pts: Exact
    baseline: Asset
    candidate: Asset
    baseline_state: RenderState
    candidate_state: RenderState
    masks: dict[Label, Asset]
    shape_masks: dict[Label, Asset] = Field(default_factory=dict)


class Target(StrictRecord):
    direction: Literal["brighter", "darker"]
    min_codes: Annotated[FiniteFloat, Field(gt=0, le=255)]
    quantile: Annotated[FiniteFloat, Field(ge=0.05, le=0.95)]
    max_step_codes: Codes


class Protected(StrictRecord):
    max_rgb_codes: Codes


class ShapeContrast(StrictRecord):
    target: Label
    key: Label
    shadow: Label
    minimum_gap_codes: Annotated[FiniteFloat, Field(gt=0, le=255)]
    minimum_gain_codes: Codes = 0


class LightingEvidence(StrictRecord):
    version: Literal["astrally.lighting-review/1"]
    fps: Exact
    frame_count: Annotated[int, Field(ge=1, le=100_000)]
    brief: LightingBrief
    target_checks: dict[Label, Target]
    protected_checks: dict[Label, Protected]
    shape_checks: dict[Label, ShapeContrast] = Field(default_factory=dict)
    # Ordinal of the exposure at the start of a deliberately changed cue.
    # It suppresses only the step threshold, not ROI or lock checks.
    cue_starts: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list)
    rows: list[Frame]

    @model_validator(mode="after")
    def consistent_manifest(self):
        if len(self.rows) != self.frame_count:
            raise ValueError("Incomplete lighting frame evidence")
        if set(self.target_checks) != set(self.brief.targets) or set(self.protected_checks) != set(
            self.brief.protected
        ):
            raise ValueError("Lighting check names do not match the brief")
        for limits in self.shape_checks.values():
            if limits.target not in self.target_checks or limits.key == limits.shadow:
                raise ValueError("Lighting shape needs two distinct parts of a declared target")
        if self.cue_starts and (
            self.brief.transition == "continuous"
            or len(set(self.cue_starts)) != len(self.cue_starts)
            or max(self.cue_starts) >= self.frame_count
        ):
            raise ValueError(
                "Lighting cues must be explicit, unique and inside a non-continuous shot"
            )
        return self


def _rate(exact: str) -> Fraction:
    try:
        return Fraction(exact)
    except ZeroDivisionError as exc:
        raise ValueError("Lighting evidence time denominator cannot be zero") from exc


def _binary_mask(asset: Asset, root: Path, size: tuple[int, ...]) -> np.ndarray:
    mask = asset.open_png(root, "L")
    if mask.shape != size or np.any((mask != 0) & (mask != 255)):
        raise ValueError(f"Invalid lighting mask {asset.file}")
    return mask == 255


def _shape_findings(
    row: Frame,
    checks: dict[str, ShapeContrast],
    masks: dict[str, np.ndarray],
    a: np.ndarray,
    b: np.ndarray,
    root: Path,
):
    needed = {part for check in checks.values() for part in (check.key, check.shadow)}
    if set(row.shape_masks) != needed:
        raise ValueError(f"Shape mask roster differs at frame {row.index}")
    pieces = {
        name: _binary_mask(asset, root, a.shape[:2]) for name, asset in row.shape_masks.items()
    }

    def gap(img: np.ndarray, key: np.ndarray, shadow: np.ndarray) -> float:
        luma = (0.2126, 0.7152, 0.0722)
        return float(np.median(img[key] @ luma) - np.median(img[shadow] @ luma))

    for name, limits in checks.items():
        key, shadow = pieces[limits.key], pieces[limits.shadow]
        if (
            np.count_nonzero(key) < 2
            or np.count_nonzero(shadow) < 2
            or np.any(key & shadow)
            or np.any((key | shadow) & ~masks[limits.target])
        ):
            raise ValueError(
                f"Shape mask too small, overlaps or leaves target at frame {row.index}: {name}"
            )
        after = gap(b, key, shadow)
        gain = after - gap(a, key, shadow)
        for gate, measured, limit in (
            ("shape_gap", after, limits.minimum_gap_codes),
            ("shape_regression", gain, limits.minimum_gain_codes),
        ):
            if measured < limit - 1e-8:
                yield dict(index=row.index, region=name, check=gate, measured=measured, limit=limit)


def _compare_frame(
    row: Frame, root: Path, names: set[str], shape_checks: dict[str, ShapeContrast]
) -> tuple[dict[str, np.ndarray], list[dict]]:

    if row.baseline_state != row.candidate_state:
        raise ValueError(f"Lighting comparison state differs at frame {row.index}")
    if set(row.masks) != names:
        raise ValueError(f"Lighting mask roster differs at frame {row.index}")
    a, b = row.baseline.open_png(root, "RGB"), row.candidate.open_png(root, "RGB")
    if a.shape != b.shape:
        raise ValueError(f"Lighting image dimensions differ at frame {row.index}")
    d = b.astype(np.int16) - a.astype(np.int16)
    picked: dict[str, np.ndarray] = {}
    covered = np.zeros(a.shape[:2], dtype=bool)
    targets = {check.target for check in shape_checks.values()}
    masks: dict[str, np.ndarray] = {}
    for name, asset in row.masks.items():
        mask = _binary_mask(asset, root, a.shape[:2])
        if not np.any(mask) or np.any(covered & mask):
            raise ValueError(f"Lighting mask is empty or overlapping at {row.index}: {name}")
        covered |= mask
        picked[name] = d[mask]
        if name in targets:
            masks[name] = mask
    return picked, list(_shape_findings(row, shape_checks, masks, a, b, root))


def _findings(
    row: Frame,
    values: dict[str, np.ndarray],
    checks: LightingEvidence,
    last: dict[str, float],
    cues: frozenset[int],
):
    for name, settings in checks.protected_checks.items():
        measured = int(np.abs(values[name]).max())
        if measured > settings.max_rgb_codes:
            yield dict(
                index=row.index,
                region=name,
                check="protected_spill",
                measured=measured,
                limit=settings.max_rgb_codes,
            )
    for name, settings in checks.target_checks.items():
        s = 1 if settings.direction == "brighter" else -1
        measured = float(np.quantile(s * (values[name] @ LUMA), settings.quantile))
        if measured < settings.min_codes:
            yield dict(
                index=row.index,
                region=name,
                check="target_effect",
                measured=measured,
                limit=settings.min_codes,
            )
        step = abs(measured - last.get(name, measured))
        if step > settings.max_step_codes and row.index not in cues:
            yield dict(
                index=row.index,
                region=name,
                check="continuity",
                measured=step,
                limit=settings.max_step_codes,
            )
        last[name] = measured


def review_lighting(raw: object, root: Path) -> dict[str, object]:
    """Read one RGB frame pair at a time; exact CFR window, matched masks and locks."""
    checks = LightingEvidence.model_validate(raw)
    plan = compile_lighting(checks.brief.model_dump())
    fps = _rate(checks.fps)
    if not 0 < fps <= 1000:
        raise ValueError("Invalid lighting comparison frame rate")
    names = set(checks.target_checks) | set(checks.protected_checks)
    cues = frozenset(checks.cue_starts)
    root = root.resolve()
    last: dict[str, float] = {}
    findings = []
    for n, row in enumerate(checks.rows):
        if row.index != n or _rate(row.pts) != n / fps:
            raise ValueError(f"Lighting clock differs at exposure {n}")
        values, shape = _compare_frame(row, root, names, checks.shape_checks)
        findings.extend(shape)
        findings.extend(_findings(row, values, checks, last, cues))
    return {
        "version": "astrally.lighting-review-result/1",
        "frames_checked": len(checks.rows),
        "status": "blocked" if findings else "review_required",
        "findings": findings,
        "plan": plan,
        "human_approval": "pending",
        "evidence_scope": "submitted render fingerprints and masks; no automatic art approval",
    }
