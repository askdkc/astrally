"""Check authored gait evidence in one world basis; never infer forces from motion."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

SEGMENTS = (("hip", "knee"), ("knee", "ankle"))
SIDES = ("left", "right")
SOLE = ("heel", "ball", "toe")
JOINTS = ("hip", "knee", "ankle", "shoulder", *SOLE)
REQUIRED = {"pelvis", *(f"{joint}_{side}" for joint in JOINTS for side in SIDES)}
POINTS = {name: index for index, name in enumerate(SOLE)}
MAX_FRAMES = 18000


def _number(value, name, lower, upper):
    if type(value) not in (int, float) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError(f"Invalid {name}; expected a finite value in {lower}..{upper}")
    return value


def _positions(document: dict) -> tuple[np.ndarray, list[str]]:
    raw = document.get("positions")
    if not isinstance(raw, dict) or set(raw) != REQUIRED:
        raise ValueError("Expected pelvis and bilateral hip, knee, ankle, shoulder, heel, ball and toe tracks")
    names = sorted(REQUIRED)
    tracks = [raw[name] for name in names]
    if not all(isinstance(track, list) and 2 <= len(track) <= MAX_FRAMES for track in tracks):
        raise ValueError("Expected 2..18000 frames for every position track")
    count = len(tracks[0])
    if any(len(track) != count for track in tracks):
        raise ValueError("Every position track must cover the same exact clock")
    if any(
        not isinstance(row, list) or len(row) != 3
        or any(type(component) not in (int, float) for component in row)
        for track in tracks for row in track
    ):
        raise ValueError("All positions must be 3D numeric coordinates")
    try:
        values = np.asarray(tracks, dtype=np.float64).transpose(1, 0, 2)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid world positions") from exc
    if not np.isfinite(values).all() or np.max(np.abs(values)) > 10000:
        raise ValueError("World position must be finite and within 10 km")
    return values, names


def _contact_trace(raw, count):
    if not isinstance(raw, dict) or set(raw) != set(SIDES):
        raise ValueError("Expected left/right declared contact schedules")
    result = []
    for side in SIDES:
        states = raw[side]
        if (not isinstance(states, list) or len(states) != count
                or any(state is not None and (not isinstance(state, str) or state not in POINTS)
                       for state in states)):
            raise ValueError(f"Invalid {side} contact schedule; specify heel, ball, toe or null per frame")
        result.append(np.array([-1 if state is None else POINTS[state] for state in states]))
    return np.stack(result, axis=1)


def _support_metrics(sole, phases, floor):
    count = len(phases)
    ground = phases >= 0
    chosen = sole[np.arange(count)[:, None], np.arange(2)[None, :], np.maximum(phases, 0), :]
    gap = np.abs(chosen[:, :, 2] - floor)
    penetration = np.maximum(0.0, floor - np.min(sole[..., 2], axis=(1, 2)))
    flight = ~ground.any(axis=1)
    clearance = np.min(sole[..., 2], axis=(1, 2)) - floor
    drift = np.zeros((count, 2))
    for side in range(2):
        phase = phases[:, side]
        start = np.r_[True, phase[:-1] != phase[1:]]
        first = np.maximum.accumulate(np.where(start, np.arange(count), 0))
        drift[:, side] = np.linalg.norm(chosen[:, side, :2] - chosen[first, side, :2], axis=1)
    return ground, gap, drift, penetration, flight, clearance


def _heading(span):
    if np.any(np.linalg.norm(span[:, :2], axis=1) < 1e-6):
        raise ValueError("Hip and shoulder side markers cannot coincide in the horizontal plane")
    return np.unwrap(np.arctan2(span[:, 1], span[:, 0]))


def audit(document: dict) -> dict:
    """Return technical disposition from rig samples and explicitly declared support, never art approval."""
    if not isinstance(document, dict) or document.get("version") != "astrally.gait-evidence/1":
        raise ValueError("Expected astrally.gait-evidence/1")
    if document.get("coordinates") != "world-m-z-up":
        raise ValueError("Expected world-m-z-up; transform the sampled rig explicitly")
    fps = _number(document.get("fps"), "fps", 1, 240)
    floor = _number(document.get("floor_z"), "floor_z", -1000, 1000)
    values, names = _positions(document)
    at = {name: values[:, i, :] for i, name in enumerate(names)}
    count = len(values)
    phases = _contact_trace(document.get("contacts"), count)
    if not np.any(phases >= 0):
        raise ValueError("Gait evidence must declare at least one support frame")
    kind = document.get("kind")
    if kind not in ("walk", "run", "transition"):
        raise ValueError("Expected walk, run or transition")
    travel = document.get("travel")
    if travel not in ("in_place", "world"):
        raise ValueError("Declare travel as in_place or world before checking support")
    rest = document.get("bind_lengths")
    if not isinstance(rest, dict) or set(rest) != {"left_upper", "left_lower", "right_upper", "right_lower"}:
        raise ValueError("Four bind thigh/shin lengths, measured on the target rig, are required")
    length_errors = {}
    for side in SIDES:
        for segment, (a, b) in zip(("upper", "lower"), SEGMENTS, strict=True):
            key = f"{side}_{segment}"
            length = _number(rest[key], key, .0001, 10)
            measured = np.linalg.norm(at[f"{a}_{side}"] - at[f"{b}_{side}"], axis=1)
            length_errors[key] = float(np.max(np.abs(measured - length)))
    sole = np.stack([np.stack([at[f"{k}_{side}"] for k in SOLE], axis=1) for side in SIDES], axis=1)
    ground, gap, drift, pen, fly, clearance = _support_metrics(sole, phases, floor)
    pivot_gap = float(gap[ground].max(initial=0.0))
    pivot_drift = float(drift[ground].max(initial=0.0))
    floor_pen = float(pen.max(initial=0.0))
    flight_clearance = float(clearance[fly].min()) if fly.any() else None
    hip_span = at["hip_left"] - at["hip_right"]
    hip_center = (at["hip_left"] + at["hip_right"]) * .5
    pelvis_error = float(np.linalg.norm(at["pelvis"] - hip_center, axis=1).max())
    shoulder_span = at["shoulder_left"] - at["shoulder_right"]
    pelvis_yaw = _heading(hip_span)
    chest_yaw = _heading(shoulder_span)
    yaw_difference = np.rad2deg(np.arctan2(np.sin(chest_yaw - pelvis_yaw), np.cos(chest_yaw - pelvis_yaw)))
    tol = {"bone_length": .002, "pelvis_midpoint": .003, "support_height": .005,
           "support_slide": .010, "sole_penetration": .003, "flight_clearance": .001}
    # These tolerances are engineering defaults for this evidence profile,
    # not a clinical definition of human normal gait.
    failures = [f"bone_length:{name}" for name, error in length_errors.items() if error > tol["bone_length"]]
    for key, metric in (("pelvis_midpoint", pelvis_error), ("support_height", pivot_gap),
                        ("sole_penetration", floor_pen)):
        if metric > tol[key]:
            failures.append(key)
    if travel == "world" and pivot_drift > tol["support_slide"]:
        failures.append("support_slide")
    if kind == "walk" and fly.any():
        failures.append("walking_support_gap")
    if flight_clearance is not None and flight_clearance < tol["flight_clearance"]:
        failures.append("flight_contacts_floor")
    status = "reject" if failures else "technical_pass" if travel == "world" else "diagnostic_only"
    return dict(status=status, artistic_approval=False, support_slide_applicable=travel == "world",
                frames=count, fps=fps, kind=kind, travel=travel, failures=failures, thresholds_m=tol,
                max_bone_errors_m=length_errors, max_pelvis_midpoint_error_m=pelvis_error,
                max_floor_penetration_m=floor_pen, max_support_height_error_m=pivot_gap,
                max_same_pivot_slide_m=pivot_drift, flight_frames=int(fly.sum()),
                double_support_frames=int(np.sum(ground.all(axis=1))),
                min_flight_clearance_m=flight_clearance,
                pelvis_travel_m=np.ptp(hip_center, axis=0).tolist(),
                pelvis_roll_excursion_deg=float(np.ptp(np.rad2deg(np.arctan2(
                    hip_span[:, 2], np.linalg.norm(hip_span[:, :2], axis=1))))),
                pelvis_yaw_excursion_deg=float(np.ptp(np.rad2deg(pelvis_yaw))),
                chest_relative_yaw_excursion_deg=float(np.ptp(yaw_difference)))


def audit_source(evidence: Path, source: Path) -> dict:
    """Read declared evidence only for the exact candidate animation or rig."""
    from astrally.movie.project import read_json, sha256

    report = read_json(evidence.resolve(strict=True))
    actual = sha256(source.resolve(strict=True))
    if not isinstance(report, dict) or report.get("source_sha256") != actual:
        raise ValueError("Gait evidence does not identify this saved rig or motion revision")
    return {**audit(report), "source_sha256": actual}
