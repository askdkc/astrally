"""Independent interpretation of the event plan. Only the document types are shared."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby, pairwise
from math import ceil
from pathlib import Path

from astrally.movie.project import read_json, sha256

from .events import Exposure, Plan, Segment


@dataclass(frozen=True)
class Clock:
    fps: Fraction
    ticks_per_second: int

    def first(self, tick):
        num = tick.numerator * self.fps.numerator
        den = tick.denominator * self.fps.denominator * self.ticks_per_second
        return -(-num // den)

    def frames(self, start, end):
        return range(self.first(start), self.first(end))


@dataclass(frozen=True)
class Span:
    shot: str
    start: int
    end: int
    segment: Segment | None

    def samples(self, clock, tracks):
        """Advance exposure cursors through a span using integer barycentric weights."""
        seg = self.segment
        p, q = clock.fps.as_integer_ratio()
        width = (self.end - self.start) * p
        fps = str(clock.fps)
        if seg:
            speed = str(Fraction(seg.stop - seg.first, self.end - self.start))
        positions = [0] * len(tracks)
        for n in clock.frames(self.start, self.end):
            sample = dict(fps=fps, frame=n, seconds=str(Fraction(n * q, p)), cut=self.shot)
            if seg:
                right = n * q * clock.ticks_per_second - self.start * p
                number = (seg.first * (width - right) + seg.stop * right) // width
                cels = []
                for i, keys in enumerate(tracks):
                    while positions[i] < len(keys) and keys[positions[i]].frame <= number:
                        positions[i] += 1
                    if positions[i]:
                        key = keys[positions[i] - 1]
                        cels.append(
                            dict(
                                character=key.character, part=key.part, cel=key.cel, since=key.frame
                            )
                        )
                sample.update(
                    source=seg.source,
                    camera=seg.camera,
                    source_frame=number,
                    source_frames_per_tick=speed,
                    cels=cels,
                )
            yield sample


def native_keys(source, path: Path, pin):
    """Read each part vertically from the pinned rows, independently of capture()."""
    data = read_json(path)
    if sha256(path) != pin:
        raise ValueError(f"Changed source report: {path}")
    start = data["start"]
    rows = []
    parts = set()
    for n, row in enumerate(data["frames"], start):
        if row["frame"] != n or row["kind"] != "rig":
            raise ValueError(f"Invalid native frame {n} in {path}")
        layers = [dict(bone="drawing", cel=row["drawing"])] if "drawing" in row else row["layers"]
        cells = {}
        for layer in layers:
            if "cel" in layer:
                name = layer["bone"]
                if name in cells or type(layer["cel"]) not in (int, str):
                    raise ValueError(f"Ambiguous native cel at frame {n} in {path}")
                cells[name] = str(layer["cel"])
        parts.update(cells)
        rows.append(cells)
    for part in sorted(parts):
        column = (row.get(part) for row in rows)
        for cel, run in groupby(enumerate(column, start), key=lambda item: item[1]):
            yield Exposure(
                source=source, character=data["character"], part=part, frame=next(run)[0], cel=cel
            )


class Contract:
    def __init__(self, plan: Plan, root: Path):
        self.clocks = [
            Clock(Fraction(rate), plan.ticks_per_second)
            for rate in (plan.fps, plan.compare_fps)
            if rate is not None
        ]
        self.tracks = {}
        keys = list(plan.exposures)
        for source, take in plan.takes.items():
            keys.extend(native_keys(source, root / take.report, take.sha256))
        for key in keys:
            parts = self.tracks.setdefault(key.source, {})
            track = parts.setdefault((key.character, key.part), [])
            if not track or track[-1].cel != key.cel:
                track.append(key)

        self.spans = []
        self.derived = []
        period = plan.ticks_per_second / self.clocks[0].fps
        cursor = plan.shots[0].start
        for shot in plan.shots:
            if shot.start != cursor:
                raise ValueError(f"Non-contiguous shot {shot.id}")
            if self.spans:
                self.derived.append(dict(kind="edit", tick=str(cursor), cut=shot.id, note=shot.id))
            midpoint = Fraction(shot.start + shot.end, 2)
            tick = max(shot.start, midpoint - midpoint % period)
            self.derived.append(dict(kind="regular", tick=str(tick)))
            previous = None
            for seg in shot.segments or [None]:
                end = seg.until if seg else shot.end
                if not self.clocks[0].frames(cursor, end) or end > shot.end:
                    raise ValueError(f"Invalid frame interval in {shot.id}")
                span = Span(shot.id, cursor, end, seg)
                self.spans.append(span)
                if seg:
                    boundary = dict(tick=str(cursor), cut=shot.id)
                    if previous:
                        if seg.join == "continuous":
                            self.derived.append(dict(boundary, kind="speed"))
                        else:
                            self.derived.append(dict(boundary, kind="edit", note=seg.camera))
                    if seg.first == seg.stop:
                        self.derived.append(dict(boundary, kind="hold", until=end))
                    self.derived.extend(self.transitions(span, previous))
                previous, cursor = seg, end
            if cursor != shot.end:
                raise ValueError(f"Incomplete shot {shot.id}")
        self.cues = plan.cues

    def parts(self, span):
        if not span.segment:
            return []
        return list(self.tracks.get(span.segment.source, {}).values())

    def transitions(self, span, previous):
        seg = span.segment
        moving_join = previous and seg.join == "continuous" and previous.first < previous.stop
        for keys in self.parts(span):
            for old, key in pairwise(keys):
                if not (
                    seg.first < key.frame < seg.stop or (moving_join and key.frame == seg.first)
                ):
                    continue
                tick = Fraction(span.start)
                if key.frame > seg.first:
                    tick += Fraction(
                        (key.frame - seg.first) * (span.end - span.start), seg.stop - seg.first
                    )
                kind = "exit" if key.cel is None else "reentry" if old.cel is None else "cel_change"
                yield dict(
                    kind=kind,
                    tick=str(tick),
                    cut=span.shot,
                    source=seg.source,
                    camera=seg.camera,
                    character=key.character,
                    part=key.part,
                    previous=old.cel,
                    cel=key.cel,
                    source_frame=key.frame,
                )

    def events(self):
        """Index events on each clock. A final sub-frame event can fall past the edit."""
        events = list(self.derived)
        for cue in self.cues:
            events.append(dict(cue.model_dump(exclude_none=True), tick=str(cue.tick)))
        spans = iter(self.spans)
        span = next(spans)
        clock = self.clocks[0]
        radius = ceil(clock.fps / 5)
        start, end = self.spans[0].start, self.spans[-1].end
        first, last = clock.first(start), clock.first(end)
        timed = [(Fraction(e["tick"]), e) for e in events]
        for tick, raw in sorted(timed, key=lambda entry: entry[0]):
            while tick >= span.end:
                span = next(spans)
            n = clock.first(tick)
            event = dict(raw, cut=span.shot, frame=n, seconds=str(n / clock.fps), displayed=False)
            lo = max(first, n - radius)
            hi = min(last, n + radius + int(raw["kind"] != "regular"))
            event["window"] = [lo, hi]
            if len(self.clocks) == 2:
                other = self.clocks[1]
                scale = int(other.fps / clock.fps)
                event.update(
                    compare_frame=other.first(tick),
                    compare_display=dict(displayed=False),
                    compare_window=[
                        other.first(start) if lo == first else lo * scale,
                        min(other.first(end), hi * scale),
                    ],
                )
            yield event

    def samples(self, clock, events, *, comparison):
        """Join changes to actual display times in one pass, including skipped cels."""
        pending = {}
        for event in events:
            frame = event["compare_frame" if comparison else "frame"]
            pending.setdefault(frame, []).append(event)
        for span in self.spans:
            for sample in span.samples(clock, self.parts(span)):
                for event in pending.pop(sample["frame"], ()):
                    display = event["compare_display"] if comparison else event
                    if Fraction(event["tick"]) < span.start:
                        display["sampled_cut"] = span.shot
                    elif "source_frame" in event:
                        key = dict(
                            character=event["character"],
                            part=event["part"],
                            cel=event["cel"],
                            since=event["source_frame"],
                        )
                        display.update(
                            displayed=key in sample["cels"],
                            displayed_source_frame=sample["source_frame"],
                        )
                    else:
                        display["displayed"] = "until" not in event or sample[
                            "frame"
                        ] < clock.first(event["until"])
                yield sample
