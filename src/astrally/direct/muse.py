"""Transfer shot timing to Astrally without sending source media to a provider."""

from fractions import Fraction
from math import ceil
from typing import Literal

from pydantic import Field

from astrally.finish.storage import new_take, write
from astrally.finish.timeline import Edit, Sound
from astrally.movie.project import Dimension, Name, Record, Sha, Text, read_json
from astrally.production.director_packet import compile_packet

from .events import Plan, Timeline, rate


class Span(Record):
    id: Name
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class Timing(Record):
    version: Literal["astrally.muse-timing/1"]
    source_sha256: Sha | None = None
    fps: int | Text
    size: list[Dimension] = Field(min_length=2, max_length=2)
    shots: list[Span] = Field(min_length=1)


def _outputs(work, timing, cues, audio):
    """Translate absolute frames once. Every new picture sequence starts at local zero."""
    fps = rate(timing.fps)
    shots, clips = [], []
    for span in timing.shots:
        shots.append(
            dict(id=span.id, start=span.start * fps.denominator, end=span.end * fps.denominator)
        )
        clips.append(
            dict(
                **span.model_dump(),
                nodes=[
                    dict(
                        id="picture",
                        op="source",
                        source=f"plates/{span.id}/frame-{{frame:06d}}.png",
                    )
                ],
            )
        )
    plan = Plan(
        ticks_per_second=fps.numerator,
        fps=str(fps),
        shots=shots,
        cues=[
            dict(tick=frame * fps.denominator, kind=kind, note=note) for frame, kind, note in cues
        ],
    )
    Timeline(plan)
    edit = Edit(fps=str(fps), size=timing.size, clips=clips, audio=audio)
    edit.check()
    write(work / "events.json", plan.model_dump(exclude_defaults=True))
    write(work / "edit.json", edit.model_dump(exclude_defaults=True))
    write(work / "timing.json", timing.model_dump(exclude_none=True))


class _Meter:
    def __init__(self, backend):
        from .muse_rgb import numpy_stats, scanner

        self.scan = scanner(backend)
        self.backend = "numpy" if self.scan is numpy_stats else "lispect"
        self.rows = []
        self.previous = None
        self.size = None

    def __call__(self, i, image):
        if self.size and image.size != self.size:
            raise ValueError("Picture dimensions changed during the take")
        self.size = image.size
        current = image.tobytes()
        diff, total = self.scan(current, self.previous if i else current)
        self.rows.append(
            dict(
                frame=i,
                mean_rgb=total / len(current),
                mean_abs_change=diff / len(current) if i else None,
            )
        )
        self.previous = current


def _silences(meta, fps, cues):
    """Align measured quiet intervals to the picture origin, retaining the audio offset."""
    if not meta["audio"]:
        return None
    track = meta["audio_streams"][0]
    if "start_pts" not in track:
        return {"offset_seconds": None, "status": "unknown audio origin"}
    offset = track["start_pts"] * Fraction(track["time_base"]) - meta["origin_pts"] * Fraction(
        meta["video"]["time_base"]
    )
    for interval in meta["audio"]["silence"]:
        for key, note in (("start_s", "Quiet begins"), ("end_s", "Quiet ends")):
            t = offset + Fraction(str(interval[key]))
            frame = ceil(t * fps)
            if t >= 0 and frame < meta["decoded_frames"]:
                cues.append((frame, "sound", note))
    return {"offset_seconds": str(offset), "threshold_db": meta["audio"]["silence_db"]}


def distill(args):
    from astrally.reference_video import analyze

    with new_take(args.out) as work:
        try:
            cuts = [Fraction(c) for c in args.cut] if args.cut else None
        except ZeroDivisionError as exc:
            raise ValueError("Invalid cut time") from exc
        if args.single_shot:
            cuts = []
        meter = _Meter(args.backend)
        report = analyze(
            args.video,
            work / "reference",
            threshold=args.threshold,
            cuts=cuts,
            require_cfr=True,
            on_frame=meter,
        )
        digest = report["source"]["sha256"]
        video = report["measured"]["video"]
        if video.get("sample_aspect_ratio", "1:1") != "1:1" or any(
            data.get("rotation") for data in video.get("side_data_list", [])
        ):
            raise ValueError("Use square pixels with rotation applied before creating an edit")
        fps = rate(report["measured"]["edit_fps"])
        rows, backend = meter.rows, meter.backend
        if len(rows) != report["measured"]["decoded_frames"]:
            raise ValueError("Frame count changed during measurement")
        spans, stats, cues = [], [], []
        for shot in report["shots"]:
            a, b = shot["start_frame"], shot["end_frame"]
            spans.append(Span(id=shot["id"], start=a, end=b))
            # Only differences inside a shot describe its pacing. A cut is a separate event.
            changes = rows[a + 1 : b]
            peak = max(changes, key=lambda r: r["mean_abs_change"], default=None)
            frame = peak["frame"] if peak and peak["mean_abs_change"] else None
            if frame is not None:
                cues.append((frame, "motion", "Inspect largest within-shot RGB change"))
            stats.append(
                dict(
                    id=shot["id"],
                    frames=b - a,
                    peak_frame=frame,
                    entry_change=rows[a]["mean_abs_change"],
                    first_mean_rgb=rows[a]["mean_rgb"],
                    last_mean_rgb=rows[b - 1]["mean_rgb"],
                    identical_pairs=sum(r["mean_abs_change"] == 0 for r in changes),
                )
            )
        timing = Timing(
            version="astrally.muse-timing/1",
            source_sha256=digest,
            fps=str(fps),
            size=[video["width"], video["height"]],
            shots=spans,
        )
        audio = _silences(report["measured"], fps, cues)
        _outputs(work, timing, cues, [])
        summary = dict(
            source_sha256=digest,
            backend=backend,
            audio=audio,
            frames=len(rows),
            segmentation=report["segmentation"]["mode"],
            shots=stats,
            review="pending",
            scope="Decoded review RGB changes, including light and FX",
        )
        write(work / "study.json", summary)
        write(work / "frames.json", rows)
    return dict(
        out=str(args.out),
        frames=len(rows),
        shots=len(spans),
        backend=backend,
        segmentation=summary["segmentation"],
        review="pending",
    )


class Reference(Record):
    kind: Literal["Image", "Video", "Audio"]
    asset: Text
    role: Text


class Beat(Record):
    frame: int = Field(ge=0)
    action: Text
    check: Text
    kind: Literal["motion", "contact", "hold", "flash", "landing", "takeoff", "reentry"] = "motion"
    speaker: Text | None = None
    line: Text | None = None
    sound: Text | None = None


class Direction(Record):
    intent: Text
    camera: Text
    light: Text
    beats: list[Beat] = Field(min_length=1)
    references: list[Reference] = Field(default_factory=list)
    join_check: Text | None = None
    continue_previous: bool = False
    change: list[Text] = Field(min_length=1)


class Sequence(Record):
    version: Literal["astrally.muse-direction/1"]
    reference_revision: Text
    transfer_stage: Literal["observe", "production"]
    references: list[Reference] = Field(default_factory=list)
    protect: list[Text] = Field(min_length=1)
    shots: dict[Name, Direction]
    audio: list[Sound] = Field(default_factory=list)
    music: Text = "No music."


def _compile(span, shot, sequence, fps, previous, cues):
    def seconds(frame):
        return str(Fraction(frame) / fps)

    if bool(previous) != bool(shot.join_check) or (shot.continue_previous and not previous):
        raise ValueError("Supply a join_check only and always after the first shot")
    if shot.beats[0].frame != 0:
        raise ValueError("Start each shot at local beat frame 0")
    lines, bindings, counts = [], [], {}
    if shot.continue_previous:
        lines.append("Continue from the last frame of the previous video.")
    for ref in sequence.references + shot.references:
        counts[ref.kind] = counts.get(ref.kind, 0) + 1
        tag = f"@{ref.kind}{counts[ref.kind]}"
        bindings.append(dict(tag=tag, **ref.model_dump()))
        lines.append(f"Use {tag} for {ref.role}.")
    beats = []
    for i, beat in enumerate(shot.beats):
        a = span.start + beat.frame
        b = span.start + shot.beats[i + 1].frame if i + 1 < len(shot.beats) else span.end
        if not a < b <= span.end:
            raise ValueError(f"Expected ordered local beats inside {span.id}")
        if bool(beat.speaker) != bool(beat.line):
            raise ValueError("Supply both speaker and line for dialogue")
        action = beat.action
        if beat.speaker:
            action += f" {beat.speaker} says “{beat.line}”."
            cues.append((a, "sound", f"{beat.speaker}: {beat.line}"))
        if beat.sound:
            action += f" {beat.sound}"
            cues.append((a, "sound", beat.sound))
        lines.append(action)
        cues.append((a, beat.kind, beat.check))
        beats.append(dict(interval=[seconds(a), seconds(b)], intent=action, observable=beat.check))
    lines.extend([shot.camera, shot.light])
    if not any(b.speaker for b in shot.beats):
        lines.append("No speech.")
    lines.append(sequence.music)
    if shot.join_check:
        cues.append((span.start, "motion", shot.join_check))
    context = [shot.intent, shot.camera, shot.light, sequence.music]
    if shot.join_check:
        context.append(f"Check the cut from {previous}: {shot.join_check}")
    context.extend(f"{ref['asset']} for {ref['role']}" for ref in bindings)
    brief = dict(
        version="astrally.director-brief/1",
        shot=span.id,
        reference_revision=sequence.reference_revision,
        story_intent=" ".join(context),
        interval=[seconds(span.start), seconds(span.end)],
        beats=beats,
        transfer_stage=sequence.transfer_stage,
        protect=sequence.protect,
        change=shot.change,
    )
    duration = Fraction(span.end - span.start) / fps
    notes = []
    if duration.denominator != 1 or not 4 <= duration <= 30:
        notes.append("Group at cut points or use edit handles for a whole 4–30 second request.")
    if duration > 10 and len(shot.beats) > 1:
        notes.append("Check for lost or reordered beats before extending.")
    for kind, limit in (("Image", 20), ("Video", 5), ("Audio", 5)):
        if counts.get(kind, 0) > limit:
            notes.append(f"More than {limit} {kind} references in this shot.")
    return dict(
        muse_request_notes=notes,
        prompt=" ".join(lines),
        attachments=bindings,
        duration_seconds=str(duration),
        previous_video=previous if shot.continue_previous else None,
        join_check=shot.join_check,
        brief=brief,
        packet=compile_packet(brief),
    )


def plan(args):
    timing = Timing.model_validate(read_json(args.timing))
    sequence = Sequence.model_validate(read_json(args.direction))
    if sequence.shots.keys() != {s.id for s in timing.shots}:
        raise ValueError("Direction must cover exactly the timed shot IDs")
    fps = rate(timing.fps)
    cues, shots = [], {}
    previous = None
    for span in timing.shots:
        shots[span.id] = _compile(span, sequence.shots[span.id], sequence, fps, previous, cues)
        previous = span.id
    for sound in sequence.audio:
        cues.append((sound.start, "sound", sound.stem))
    with new_take(args.out) as work:
        _outputs(work, timing, cues, sequence.audio)
        write(work / "direction.json", sequence.model_dump(exclude_none=True))
        write(
            work / "shots.json",
            dict(
                shots=shots,
                human_final_approval="pending",
                source_sha256=timing.source_sha256,
                execution="local plan only",
            ),
        )
        for name, shot in shots.items():
            write(work / f"{name}.brief.json", shot["brief"])
    return dict(
        out=str(args.out),
        shots=len(shots),
        frames=timing.shots[-1].end,
        human_final_approval="pending",
    )
