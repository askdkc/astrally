"""Observe decoded landmarks in a two-anchor coordinate system."""

from __future__ import annotations

from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator

from astrally.movie.project import Name, Record, Sha, read_json, sha256
from astrally.production import muse_motion, muse_tracking
from astrally.production.art_direction_motion import observe
from astrally.reference_video.media import local_input, probe, stream_rgb

Point = Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]
Positive = Annotated[FiniteFloat, Field(gt=0)]


class Frame(Record):
    ordinal: int
    pts: str
    anchors: Annotated[list[Point], Field(min_length=2, max_length=2)] | None
    marks: dict[Name, Point | None]


class Observations(Record):
    version: Literal["astrally.muse-observations/1"]
    frames: list[Frame] = Field(min_length=2)
    source_sha256: Sha
    end_pts: str
    cut_ordinals: list[int]

    @property
    def clock(self) -> list[Fraction]:
        return [Fraction(f.pts) for f in self.frames] + [Fraction(self.end_pts)]

    @model_validator(mode="after")
    def validate_clock(self) -> Observations:
        times = self.clock
        cuts = self.cut_ordinals
        if times[0] or any(b <= a for a, b in pairwise(times)):
            raise ValueError("Expected an increasing clock starting at zero")
        if cuts != sorted(set(cuts)) or any(not 0 < c < len(self.frames) for c in cuts):
            raise ValueError("Invalid cut ordinals")
        names = self.frames[0].marks.keys()
        if not names or any(
            f.ordinal != i or f.marks.keys() != names for i, f in enumerate(self.frames)
        ):
            raise ValueError("Expected dense observations and consistent landmarks")
        return self

    def relative(self) -> list[dict]:
        # In units of anchor separation. Missing data stays missing, even across short gaps.
        return [observe([f.model_dump()])[0]["marks"] if f.anchors else {} for f in self.frames]


def analyze(source: Path, parts: Path | None = None) -> dict:
    if parts:
        return load(source, parts).model_dump()
    pin = sha256(source)
    data = local_input(source)
    meta, timeline = probe(data)
    (image,) = stream_rgb(data, meta["video"]["index"], [0])
    size = list(image.size)
    if sha256(source) != pin:
        raise ValueError("Source changed during analysis")
    return dict(
        source_sha256=pin,
        decoded_size=size,
        frames=meta["decoded_frames"],
        duration_s=meta["duration_s"],
        time_base=str(timeline.tick),
        next="Set two anchors and part markers in astrally.muse-track/1. See motion guide.",
    )


def load(source: Path, parts: Path | None) -> Observations:
    if parts:
        return Observations.model_validate(muse_tracking.track(source, read_json(parts)))
    if source.suffix.lower() != ".json":
        raise ValueError("Provide --parts with video or use an observations JSON file")
    return Observations.model_validate(read_json(source))


class Rule(Record):
    part: Name
    start: int = Field(default=0, ge=0)
    end: int | None = Field(default=None, gt=0)
    expected_fps: Annotated[FiniteFloat, Field(ge=0)] | None = None
    every: int | None = Field(default=None, ge=1)
    changes: list[int] | None = None
    tolerance_px: Positive = 0.5
    relative_to: Name | None = None
    max_drift_px: Positive | None = None
    max_acceleration: Positive | None = None

    @model_validator(mode="after")
    def check_mode(self) -> Rule:
        if sum(x is not None for x in (self.expected_fps, self.every, self.changes)) > 1:
            raise ValueError("Choose one timing expectation per interval")
        if self.relative_to == self.part:
            raise ValueError("Pick a distinct contact point")
        return self


class Plan(Record):
    source_sha256: Sha
    checks: list[Rule] = Field(min_length=1, max_length=512)


def _ranges(indices: list[int]) -> list[list[int]]:
    ranges: list[list[int]] = []
    for i in indices:
        if ranges and ranges[-1][1] == i:
            ranges[-1][1] += 1
        else:
            ranges.append([i, i + 1])
    return ranges


def _check(obs: Observations, relative: list[dict], times: list[Fraction], rule: Rule) -> dict:
    a, b = rule.start, rule.end or len(obs.frames)
    names = obs.frames[0].marks
    if rule.part not in names or (rule.relative_to and rule.relative_to not in names):
        raise ValueError("Unknown part or contact marker")
    if not a < b <= len(obs.frames) or any(a < c < b for c in obs.cut_ordinals):
        raise ValueError("Checks must stay within one shot")
    if rule.changes is not None and (
        rule.changes != sorted(set(rule.changes)) or any(not a < i < b for i in rule.changes)
    ):
        raise ValueError("Changes must be increasing interior frame ordinals")
    result: dict = dict(
        part=rule.part,
        start=a,
        end=b,
        interval=[str(times[a]), str(times[b])],
        relative_to=rule.relative_to,
        codes=[],
        status="review_required",
    )
    gaps = []
    points = []
    for i in range(a, b):
        p = relative[i].get(rule.part)
        q = relative[i].get(rule.relative_to) if rule.relative_to else [0, 0]
        if p is None or q is None:
            gaps.append(i)
        else:
            points.append(complex(*p) - complex(*q))
    if gaps or b - a < 2:
        return dict(result, unobserved=_ranges(gaps), reason="Incomplete track or too few samples")
    anchors = obs.frames[a].anchors
    assert anchors is not None
    scale = abs(complex(*anchors[0]) - complex(*anchors[1]))
    points = [p * scale for p in points]
    duration = float(times[b] - times[a])
    changes = []
    last = points[0]
    for i, p in enumerate(points[1:], a + 1):
        if abs(p - last) > rule.tolerance_px:
            changes.append(i)
            last = p
    drift = [abs(p - points[0]) for p in points]
    result.update(
        changes=len(changes),
        effective_fps=(1 + len(changes)) / duration if changes else 0.0,
        delivery_fps=(b - a) / duration,
        peak_drift_px=max(drift),
    )
    codes = result["codes"]
    expected = rule.changes
    if rule.every:
        expected = list(range(a + rule.every, b, rule.every))
    if expected is not None:
        missed = sorted(set(expected) - set(changes))
        extra = sorted(set(changes) - set(expected))
        if missed or extra:
            codes.append("EXPOSURE_MISMATCH")
            result.update(missed=_ranges(missed), unexpected=_ranges(extra))
    elif rule.expected_fps is not None:
        hz = rule.expected_fps
        if hz == 0:
            if max(drift) > rule.tolerance_px:
                codes.append("HOLD_DRIFT")
        elif hz > result["delivery_fps"] + 1 / duration:
            raise ValueError("Requested cadence exceeds observed frame rate")
        elif not changes or abs(1 + len(changes) - hz * duration) > 0.99:
            codes.append("UNEXPECTED_CADENCE" if changes else "FROZEN")
        # Report local stalls even when later bursts recover the average rate.
        if hz:
            stalls = [
                [i, j]
                for i, j in pairwise([a, *changes, b])
                if float(times[j] - times[i]) * hz > 2.01
            ]
            if stalls:
                codes.append("STALL")
                result["stalls"] = stalls
    if rule.max_drift_px:
        bad = [i for i, d in enumerate(drift, a) if d > rule.max_drift_px]
        if bad:
            codes.append("CONTACT_DRIFT")
            result["drift"] = _ranges(bad)
    if rule.max_acceleration:
        speed = [
            (points[i - a + 1] - points[i - a]) / float(times[i + 1] - times[i])
            for i in range(a, b - 1)
        ]
        bad = [
            i
            for i in range(a + 1, b - 1)
            if 2 * abs(speed[i - a] - speed[i - a - 1]) / float(times[i + 1] - times[i - 1])
            > rule.max_acceleration
        ]
        if bad:
            codes.append("ACCELERATION_SPIKE")
            result["acceleration"] = _ranges(bad)
    if codes:
        result["status"] = "candidate_defect"
    elif any(
        x is not None
        for x in (expected, rule.expected_fps, rule.max_drift_px, rule.max_acceleration)
    ):
        result["status"] = "no_flag"
    return result


def inspect(source: Path, parts: Path | None = None, plan: Path | None = None) -> dict:
    obs = load(source, parts)
    times = obs.clock
    if plan:
        document = read_json(plan)
        if document.get("version") == "astrally.muse-motion/1":
            review: dict = muse_motion.review(document, obs.model_dump())
            return review
        spec = Plan.model_validate(document)
        if obs.source_sha256 != spec.source_sha256:
            raise ValueError("Plan is for a different source")
        checks = spec.checks
    else:
        bounds = [0, *obs.cut_ordinals, len(obs.frames)]
        checks = [
            Rule(part=name, start=a, end=b, expected_fps=float((b - a) / (times[b] - times[a])))
            for a, b in pairwise(bounds)
            for name in obs.frames[0].marks
        ]
    relative = obs.relative()
    results = [_check(obs, relative, times, r) for r in checks]
    return dict(
        version="astrally.motion-inspection/1",
        source_sha256=obs.source_sha256,
        assumption=None if plan else "continuous motion at delivery rate",
        frames=len(obs.frames),
        checks=results,
        approval="pending",
        findings=sum(r["status"] == "candidate_defect" for r in results),
        unresolved=sum(r["status"] == "review_required" for r in results),
    )
