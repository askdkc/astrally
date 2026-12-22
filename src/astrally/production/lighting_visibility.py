"""Composition gate: detect protected geometry hidden by a candidate matte."""

from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, FiniteFloat

from astrally.production.lighting_review import Asset, Exact, StrictRecord, _rate
from astrally.production.shot_lighting import Label


class VisibilityFrame(StrictRecord):
    index: Annotated[int, Field(ge=0)]
    pts: Exact
    baseline: dict[Label, Asset]
    candidate: dict[Label, Asset]


class VisibilityEvidence(StrictRecord):
    version: Literal["astrally.lighting-visibility/1"]
    fps: Exact
    frame_count: Annotated[int, Field(ge=1, le=100_000)]
    comparisons: dict[Label, Annotated[FiniteFloat, Field(ge=0, lt=1)]]
    rows: list[VisibilityFrame]


def _coverage(row: VisibilityFrame, root: Path, name: str, limit: float):
    a = row.baseline[name].open_png(root, "L")
    b = row.candidate[name].open_png(root, "L")
    if a.shape != b.shape or np.any((a != 0) & (a != 255)) or np.any((b != 0) & (b != 255)):
        raise ValueError(f"Visibility masks must be matched and binary: {row.index} {name}")
    count = int(np.count_nonzero(a))
    if count == 0:
        raise ValueError(f"Missing baseline visibility coverage: {row.index} {name}")
    lost = int(np.count_nonzero((a == 255) & (b == 0)))
    fraction = lost / count
    if fraction > limit:
        return dict(
            index=row.index,
            region=name,
            lost_pixels=lost,
            protected_pixels=count,
            lost_fraction=fraction,
            limit=limit,
        )
    return None


def review_visibility(raw: object, root: Path) -> dict[str, object]:
    """Check baseline-visible pixels retained, before reviewing any RGB change."""
    evidence = VisibilityEvidence.model_validate(raw)
    fps = _rate(evidence.fps)
    if (
        not 0 < fps <= 1000
        or not evidence.comparisons
        or len(evidence.rows) != evidence.frame_count
    ):
        raise ValueError("Invalid visibility clock, coverage roster or exposure count")
    names = set(evidence.comparisons)
    root = root.resolve()
    failures = []
    for n, row in enumerate(evidence.rows):
        if row.index != n or _rate(row.pts) != n / fps:
            raise ValueError(f"Visibility clock differs at exposure {n}")
        if set(row.baseline) != names or set(row.candidate) != names:
            raise ValueError(f"Missing candidate or baseline visibility region at exposure {n}")
        for name, limit in evidence.comparisons.items():
            finding = _coverage(row, root, name, limit)
            if finding:
                failures.append(finding)
    return dict(
        version="astrally.lighting-visibility-result/1",
        frames_checked=len(evidence.rows),
        status="blocked" if failures else "review_required",
        findings=failures,
        human_approval="pending",
    )
