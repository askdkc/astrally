"""Plan matched short-film inspections. Only the schedule goes to Lispect."""

from pathlib import Path
from typing import Annotated

from pydantic import Field

from astrally.core.clock_math import floor_ratio, frame_at_sample
from astrally.movie.project import Dimension, Name, Record, Text
from astrally.scripts.cel_law import verify_program

Size = Annotated[list[Dimension], Field(min_length=2, max_length=2)]


class Cue(Record):
    sample: int = Field(ge=0)
    part: Name
    protect: Text


class Shorts(Record):
    fps: int = Field(ge=1, le=240)
    rate: int = Field(ge=8000, le=96000)
    frames: int = Field(ge=2, lt=2**31)
    lite: Size
    high: Size
    loop: bool = False
    hybrid: bool = False
    cel_hold: int = Field(default=1, ge=1, le=2**31 - 1)
    cues: dict[Name, Cue] = Field(min_length=1, max_length=64)


def plan(spec: Shorts, parts: dict) -> dict:
    fps, rate, frames = spec.fps, spec.rate, spec.frames
    w, h = spec.lite
    width, height = spec.high
    checks = [f"(matched-tiers {w} {h} {width} {height})"]
    windows = {}
    capture = {0, frames - 1}
    for name, cue in sorted(spec.cues.items(), key=lambda item: item[1].sample):
        if cue.part not in parts or parts[cue.part].kind == "region":
            raise ValueError(f"{name}: choose an assigned 3D part for {cue.part}")
        # Bound all i64 products before forming the proof. Use the same absolute
        # sample boundaries as movie.Project.window, including fractional steps.
        if cue.sample >= floor_ratio(frames * rate, fps):
            raise ValueError(f"{name}: sample {cue.sample} outside the cut")
        frame = frame_at_sample(cue.sample, rate, fps)
        left, right = frame - 1, frame + 1
        if spec.loop:
            left, right = left % frames, right % frames
        elif right == frames:
            right = -1
        checks.append(
            f"(review-window {cue.sample} {fps} {rate} n {str(spec.loop).lower()} "
            f"{left} {frame} {right})"
        )
        window = [f for f in (left, frame, right) if f >= 0]
        capture.update(window)
        windows[name] = dict(**cue.model_dump(), frame=frame, window=window)

    capture_frames = sorted(capture)
    poses = []
    for frame in capture_frames:
        index = floor_ratio(frame, spec.cel_hold)
        pose = index * spec.cel_hold
        checks.append(f"(cel-exposure {frame} {spec.cel_hold} {index} {pose})")
        poses.append(pose)

    law = Path(__file__).with_suffix(".lisp").read_text()
    program = law + (
        f"\n(defthm planned-short ((n i64)) (requires (= n {frames}))\n"
        f"  (and {' '.join(checks)}))\n"
    )
    proof = verify_program(
        program, 4, subject="shorts timing and tiers (lite must be smaller with equal aspect)"
    )
    views, steps = review_steps(spec, parts)
    return dict(
        fps=fps,
        rate=rate,
        frames=frames,
        loop=spec.loop,
        tiers=dict(lite=spec.lite, high=spec.high),
        cues=windows,
        capture_frames=capture_frames,
        cel_hold=spec.cel_hold,
        cel_pose_frames=poses,
        views=views,
        steps=steps,
        schedule_proof=dict(backend="Lispect", **proof),
        visual_review="pending",
    )


def review_steps(spec: Shorts, parts: dict) -> tuple[list[str], list[str]]:
    views = ["wire", "clay"]
    steps = [
        "Pin approved art, one editable world, camera, exposure and clock. Test a single "
        "module at closest approach before sharing geometry across placements.",
        "Separate moving parts at their pivots. Inspect front, back and edge clearance "
        "mid-motion in wire. Orbit to reveal hidden surfaces, then restore the film camera.",
        "Split wire and untextured clay against final at each capture frame. If a contact "
        "fails in clay, repair the shared geometry or pose and recheck every instance. "
        "If only final fails, isolate material, lighting and post effects.",
    ]
    if spec.cel_hold > 1:
        steps.append(
            "Sample only designated cel layers at cel_pose_frames. Keep camera and audio "
            "on capture_frames. Check contacts and fine lines across each pose change."
        )
    if spec.hybrid:
        views.extend(["real", "anime"])
        steps.append(
            "Isolate real and anime shading on the same geometry. Check silhouettes and "
            "occlusion through the transition before mixing the looks."
        )
    if any(part.kind == "fx" for part in parts.values()):
        steps.append(
            "Warm up FX before starting the clock. Compare sequential playback with a "
            "seek from the same seed and checkpoint. Check the driver before particle detail."
        )
    steps.append(
        "Track thin edges across foreground, subject and background at both resolutions. "
        "Record frame time and lost detail separately. Replay the full cut at delivery "
        "cadence with sound and muted."
    )
    if spec.loop:
        steps.append("Play twice through the seam. Check motion, simulation state and audio tails.")
    return [*views, "final"], steps
