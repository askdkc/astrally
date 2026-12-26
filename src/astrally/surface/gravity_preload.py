"""Bounded inverse rest-shape fitting using the existing isolated-guide solver.

The authored (gravity-loaded) geometry never changes. Adjust the elastic
rest directions, not the physical acceleration, and start simulation at the
authored coordinates. Each guide is independent in this solver.
"""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Sample:
    peak: np.ndarray
    residual: np.ndarray
    clearance: np.ndarray
    length_drift: np.ndarray


def _capsule_clearance(xyz, radii, sphere):
    rel = xyz - np.asarray(sphere[:3])
    a = rel[:, :-1]
    edge = np.diff(rel, axis=1)
    sq = (edge * edge).sum(axis=2)
    t = (-(a * edge).sum(axis=2) / np.maximum(sq, 1e-30)).clip(0, 1)
    gap = np.linalg.norm(a + t[..., None] * edge, axis=2) - sphere[3]
    return (gap - np.maximum(radii[:, :-1], radii[:, 1:])).min(axis=1)


def _sample(target, radii, sphere, poses):
    """Retain only each guide's worst shape residual and minimum clearance."""
    peak = np.zeros(len(target))
    residual = np.zeros_like(target)
    clearance = np.full(len(target), np.inf)
    rest_lengths = np.linalg.norm(np.diff(target, axis=1), axis=2).sum(axis=1)
    length_drift = np.zeros(len(target))
    for pose in poses:
        xyz = pose[..., :3]
        error = target - xyz
        score = np.linalg.norm(error, axis=2).max(axis=1)
        better = score > peak
        peak[better] = score[better]
        residual[better] = error[better]
        lengths = np.linalg.norm(np.diff(xyz, axis=1), axis=2).sum(axis=1)
        length_drift = np.maximum(length_drift, np.abs(lengths / rest_lengths - 1))
        if sphere is not None:
            clearance = np.minimum(clearance, _capsule_clearance(xyz, radii, sphere))
    return Sample(peak, residual, clearance, length_drift)


def _project_edges(candidate, target, lengths):
    """Keep authored root segment and all segment lengths, change directions only."""
    candidate[:, :2] = target[:, :2]
    edge = np.diff(candidate, axis=1)
    size = np.linalg.norm(edge, axis=2)
    # A cancelled direction is not a usable proposal; retain the authored edge.
    invalid = size <= 1e-12
    if invalid.any():
        edge[invalid] = np.diff(target, axis=1)[invalid]
        size = np.linalg.norm(edge, axis=2)
    edge *= (lengths / size)[..., None]
    candidate[:, 2:] = target[:, 1:2] + np.cumsum(edge[:, 1:], axis=1)
    return candidate


def fit(guides, simulate, sphere, *, passes=8):
    """Return a separate rest geometry and quantitative static-motion evidence.

    Only accept a candidate if that guide's maximum error over the complete
    calibration span falls and its capsule does not penetrate the collider.
    The solver must have no inter-guide interactions, as accepted guides are
    combined independently. Nothing here grants visual approval.
    """
    target = guides[..., :3].astype(np.float64)
    radii = guides[..., 3]
    lengths = np.linalg.norm(np.diff(target, axis=1), axis=2)
    if not np.isfinite(lengths).all() or (lengths <= 1e-12).any():
        raise ValueError("gravity preload requires nondegenerate authored guide edges")
    rest = target.copy()
    first = _sample(target, radii, sphere, simulate(rest))
    # The simulation guides are elastic control curves, not displayed strands.
    # Cap each guide at 1% arc-length drift or its existing calibration drift
    # if higher, while keeping every authored rest edge exactly the same length.
    length_limit = np.maximum(first.length_drift, 0.01)
    peak, residual = first.peak.copy(), first.residual.copy()
    step = np.full((len(target), 1, 1), 0.6)
    completed = 0
    for _ in range(passes):
        if peak.max() <= 1e-7:
            break
        candidate = _project_edges(rest + step * residual, target, lengths)
        result = _sample(target, radii, sphere, simulate(candidate))
        accepted = (
            (result.peak < peak)
            & (result.clearance >= -1e-7)
            & (result.length_drift <= length_limit + 1e-5)
        )
        rest[accepted] = candidate[accepted]
        peak[accepted] = result.peak[accepted]
        residual[accepted] = result.residual[accepted]
        step[~accepted] *= 0.5
        completed += 1

    # Re-run combined geometry; do not treat independent candidate scores as
    # proof of the final output, and do not publish a regressed calibration.
    final = _sample(target, radii, sphere, simulate(rest))
    if (
        (final.peak > first.peak + 1e-7).any()
        or (final.clearance < -1e-7).any()
        or (final.length_drift > length_limit + 1e-5).any()
    ):
        raise ValueError("gravity preload calibration regressed or penetrates the collider")
    change = np.linalg.norm(np.diff(rest, axis=1), axis=2) / lengths - 1
    report = dict(
        method="inverse-guides/1",
        passes=completed,
        guide_count=len(target),
        improved_guides=int(np.count_nonzero(final.peak < first.peak - 1e-7)),
        max_before_m=float(first.peak.max()),
        max_after_m=float(final.peak.max()),
        p95_before_m=float(np.percentile(first.peak, 95)),
        p95_after_m=float(np.percentile(final.peak, 95)),
        median_before_m=float(np.median(first.peak)),
        median_after_m=float(np.median(final.peak)),
        max_rest_offset_m=float(np.linalg.norm(rest - target, axis=2).max()),
        max_rest_edge_relative_change=float(np.abs(change).max()),
        guide_length_drift_floor_limit=0.01,
        max_guide_length_drift_before=float(first.length_drift.max()),
        max_guide_length_drift_after=float(final.length_drift.max()),
        max_root_offset_m=float(np.abs(rest[:, :2] - target[:, :2]).max()),
        visual_review="pending",
    )
    return rest, report
