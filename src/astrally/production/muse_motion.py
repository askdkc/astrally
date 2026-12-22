"""Audit explicitly guided Muse motion, without altering or sending any media."""
from __future__ import annotations

from fractions import Fraction
from math import hypot, isfinite

from .art_direction_motion import observe
from .director_packet import compile_packet, _label

MOUTH = ("upper", "lower", "left", "right")
HAIR = ("root", "mid", "tip")


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Expected exact seconds as a string")
    return Fraction(value)


def _setting(job, name, default):
    value = job.get(name, default)
    if type(value) not in (int, float) or not isfinite(value) or value <= 0:
        raise ValueError(f"Invalid {name}")
    return value


def _rows(observations):
    """Validate the full decoded timeline, even where the head is occluded."""
    result = {}
    previous = None
    for ordinal, row in enumerate(observations):
        if type(row["ordinal"]) is not int or row["ordinal"] != ordinal:
            raise ValueError("Expected dense decoded ordinals starting at zero")
        pts = _time(row["pts"])
        if pts < 0 or (previous is not None and pts <= previous):
            raise ValueError("PTS must be nonnegative and increasing")
        previous = pts
        result[ordinal] = (pts, None if row["anchors"] is None else observe([row])[0]["marks"])
    if not result:
        raise ValueError("No observations")
    return result


def _window(job, timeline, max_gap, cuts):
    a, b = job["ordinals"]
    if type(a) is not int or type(b) is not int or not 0 <= a < b < len(timeline):
        raise ValueError("Invalid inclusive ordinal window")
    rows = [timeline[i] for i in range(a, b + 1)]
    if any(a < cut <= b for cut in cuts):
        return rows, "window crosses a supplied edit boundary"
    min_duration = _time(job.get("min_duration", "1/5"))
    if min_duration <= 0:
        raise ValueError("Minimum reliable duration must be positive")
    if rows[-1][0] - rows[0][0] < min_duration:
        return rows, "observation window too short"
    if any(y[0] - x[0] > max_gap for x, y in zip(rows, rows[1:])):
        return rows, "presentation gap"
    if any(marks is None for _, marks in rows):
        return rows, "unobserved head"
    return rows, None


def _features(rows, names):
    vectors = []
    for t, marks in rows:
        values = [marks.get(name) for name in names]
        if None in values:
            return None
        vectors.append((t, [complex(*v) for v in values]))
    return vectors


def _extent(points):
    return hypot(max(p.real for p in points) - min(p.real for p in points),
                 max(p.imag for p in points) - min(p.imag for p in points))


def _hair(job, vectors):
    if job.get("expect_motion") is False:
        return [], {"status": "not_expected"}
    if job.get("expect_motion") is not True:
        raise ValueError("Explicit expect_motion is required; camera motion is not a cue")
    source = _label(job.get("motion_source"), "director's wind or head-motion cue")
    mid_extent = _extent([mid - root for _, (root, mid, tip) in vectors])
    tip_extent = _extent([tip - root for _, (root, mid, tip) in vectors])
    roots = _extent([root for _, (root, mid, tip) in vectors])
    lengths = [abs(mid - root) + abs(tip - mid) for _, (root, mid, tip) in vectors]
    threshold = _setting(job, "min_extent", .015)
    max_root = _setting(job, "max_root_extent", .03)
    max_length_change = _setting(job, "max_length_change", .08)
    if not min(lengths):
        return None, {"reason": "collapsed hair markers"}
    spread = (max(lengths) - min(lengths)) / min(lengths)
    signals = []
    if max(mid_extent, tip_extent) < threshold:
        signals.append("HAIR_FROZEN")
    if roots > max_root or spread > max_length_change:
        signals.append("HAIR_SHAPE_CHECK")
    return signals, dict(motion_source=source, mid_extent=mid_extent, tip_extent=tip_extent,
                         root_extent=roots, projected_length_spread=spread)


def _mouth_onsets(samples, opening, closing):
    """Use hysteresis; an already-open first frame is not a measured onset."""
    is_open = samples[0][1] >= opening
    events = []
    for t, aperture in samples[1:]:
        if not is_open and aperture >= opening:
            is_open = True
            events.append(t)
        elif is_open and aperture <= closing:
            is_open = False
    return events


def _event_matches(expected, measured, tolerance, match_limit):
    """Match events in order, maximizing pair count, then minimizing error."""
    previous = [(0, Fraction(0), ()) for _ in range(len(measured) + 1)]
    for goal in expected:
        current = [previous[0]]
        for j, sample in enumerate(measured, start=1):
            options = [previous[j], current[-1]]
            delta = sample - goal
            if abs(delta) <= match_limit:
                count, error, history = previous[j - 1]
                options.append((count + 1, error + abs(delta), (*history, delta)))
            current.append(max(options, key=lambda item: (item[0], -item[1])))
        previous = current
    count, _, lags = previous[-1]
    return len(expected)-count, len(measured)-count, lags, any(abs(lag)>tolerance for lag in lags)


def _mouth(job, vectors):
    guide = job.get("guide")
    if guide is None:
        return None, {"reason": "no timed dialogue/viseme reference; audio loudness is not a guide"}
    reference = _label(guide.get("reference"), "timed dialogue reference")
    if guide.get("kind") not in ("manual", "aligned_phonemes", "reviewed_performance"):
        raise ValueError("Unsupported timing guide kind")
    opens = [_time(t) for t in guide["open_onsets"]]
    if opens != sorted(set(opens)) or any(not vectors[0][0] < t <= vectors[-1][0] for t in opens):
        raise ValueError("Onsets must be unique, ordered and inside the measurable interval")
    tolerance = _time(guide.get("tolerance", "7/100"))
    match_limit = _time(guide.get("match_limit", "1/5"))
    if not 0 < tolerance <= match_limit:
        raise ValueError("Expected 0 < tolerance <= match_limit")
    opening = _setting(job, "open_ratio", .18)
    closing = _setting(job, "close_ratio", .09)
    if closing >= opening:
        raise ValueError("close_ratio must be less than open_ratio")
    if any(abs(right-left) < .01 for _, (upper, lower, left, right) in vectors):
        return None, {"reason": "collapsed mouth-width marks"}
    apertures = [(t, abs(lower-upper)/abs(right-left)) for t, (upper, lower, left, right) in vectors]
    widths = [abs(right-left) for _, (_, _, left, right) in vectors]
    spread = _extent([complex(a, w) for (_, a), w in zip(apertures, widths)])
    measured = _mouth_onsets(apertures, opening, closing)
    missing, extra, lags, shifted = _event_matches(opens, measured, tolerance, match_limit)
    codes = []
    if (opens or guide.get("viseme_changes_expected") is True) and spread < _setting(job, "min_spread", .04):
        codes.append("LIP_FROZEN")
    elif missing:
        codes.append("LIP_MISSED_ONSET")
    if extra:
        codes.append("LIP_OVERACTIVE" if len(measured) > len(opens) else "LIP_UNPLANNED_ONSET")
    if shifted:
        codes.append("LIP_TIMING_OFFSET")
    return codes, dict(reference=reference, expected=[str(t) for t in opens],
                       measured=[str(t) for t in measured], extra=extra, missing=missing,
                       lags=[str(t) for t in lags], aperture_width_spread=spread)


def _instruction(name, kind):
    common = "Do not warp, stretch, interpolate artwork, or alter approved motion outside this region."
    if kind == "hair":
        return (f"Revise only hair lock {name}. Keep its design and anchored root; "
                "use an editable rig guide and draw the exposed contour/occlusion. " + common)
    return ("Revise only the active speaker mouth using original audio and the supplied timing "
            "guide. Draw viseme poses with appropriate holds, without extra open-close cycles. " + common)


def _repair(spec, job, codes, rows):
    a = rows[0][0]
    # Half-open scope must include the final measured picture, without touching the next one.
    end = _time(spec["observation_end"][job["ordinals"][1]])
    stage = "secondary_motion" if job["kind"] == "hair" else "final_motion"
    name = _label(job.get("feature"), "feature identity")
    intent = _instruction(name, job["kind"])
    brief = dict(version="astrally.director-brief/1", shot=spec["shot"],
                 reference_revision=spec["reference_revision"], story_intent=spec["story_intent"],
                 interval=[str(a), str(end)], transfer_stage="production",
                 protect=spec["protect"], change=[name],
                 beats=[dict(interval=[str(a), str(end)], intent=intent, observable=", ".join(codes))],
                 tools_by_phase={stage: ["Muse candidate, if scoped edit is available",
                                         "Astrally authored parts / non-warp composite"]})
    return dict(brief=brief, packet=compile_packet(brief),
                delivery_gate="Independent all-frame comparison; wait for human approval; no upload",
                provider_status="unsupported until the actual provider contract is verified")


def review(spec, observations):
    if spec.get("version") != "astrally.muse-motion/1":
        raise ValueError("Unsupported Muse motion review version")
    if isinstance(observations, dict):
        if (observations.get("version") != "astrally.muse-observations/1" or
                observations.get("source_sha256") != spec.get("source_sha256") or
                not observations.get("source_sha256") or
                _time(observations["end_pts"]) != _time(spec["end_pts"]) or
                observations.get("cut_ordinals") != spec["cut_ordinals"]):
            raise ValueError("Tracking evidence does not match the shot source or clock")
        observations = observations["frames"]
    elif spec.get("source_sha256") is not None:
        raise ValueError("A source-bound review requires source-bound observations")
    timeline = _rows(observations)
    end = _time(spec["end_pts"])
    if end <= timeline[len(timeline) - 1][0]:
        raise ValueError("end_pts must be after the last picture")
    max_gap = _time(spec["max_gap"])
    if not 0 < max_gap:
        raise ValueError("max_gap must be positive")
    spec = {**spec, "observation_end": [
        str(timeline[i + 1][0]) if i + 1 < len(timeline) else str(end)
        for i in range(len(timeline))]}
    cuts = spec["cut_ordinals"]
    if (any(type(cut) is not int or not 0 < cut < len(timeline) for cut in cuts)
            or sorted(set(cuts)) != cuts):
        raise ValueError("cut_ordinals must be increasing decoded interior frame numbers")
    checks = []
    if not spec["checks"]:
        raise ValueError("No motion checks specified")
    for job in spec["checks"]:
        name = _label(job.get("feature"), "feature identity")
        kind = job["kind"]
        if kind not in ("hair", "mouth"):
            raise ValueError(f"Unknown motion check: {kind}")
        rows, reason = _window(job, timeline, max_gap, cuts)
        keys = HAIR if kind == "hair" else MOUTH
        marks = [_label(job["marks"].get(key), f"{name}.{key} marker") for key in keys]
        if len(set(marks)) != len(keys):
            raise ValueError("A feature requires distinct landmarks")
        vectors = None if reason else _features(rows, marks)
        codes, evidence = (
            (None, {"reason": reason or "unobserved feature"}) if vectors is None else
            (_hair if kind == "hair" else _mouth)(job, vectors)
        )
        status = "review_required" if codes is None else "candidate_defect" if codes else "no_flag"
        start = job["ordinals"][0]
        unavailable = [start + i for i, (_, seen) in enumerate(rows)
                       if seen is None or any(seen.get(mark) is None for mark in marks)]
        item = dict(feature=name, ordinals=job["ordinals"], status=status,
                    codes=codes or [], unavailable_ordinals=unavailable, evidence=evidence)
        if codes:
            item["repair"] = _repair(spec, job, codes, rows)
        checks.append(item)
    return dict(version="astrally.muse-motion-report/1", frames=len(timeline), checks=checks,
                scope="screen-space diagnostics, not artistic approval", human_final_approval="pending")
