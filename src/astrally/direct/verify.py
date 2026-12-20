"""Check the edit compiler and optional saved sample stream against the source plan."""

import json
import subprocess
import sys
from contextlib import ExitStack, nullcontext
from hashlib import sha256 as digest
from itertools import groupby

from astrally.finish.storage import new_take, write
from astrally.movie.project import read_json, sha256

from .event_contract import Contract
from .event_proof import prove, theorems
from .events import Plan, Timeline


class MismatchError(ValueError):
    def __init__(self, field, expected, actual, **location):
        self.witness = dict(property=field, expected=expected, actual=actual, **location)
        super().__init__(json.dumps(self.witness, ensure_ascii=False))


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def identical(value, other):
    """JSON equality without Python's bool/int/float coercion."""
    if type(value) is not type(other):
        return False
    if isinstance(value, dict):
        return len(value) == len(other) and all(
            k in other and identical(v, other[k]) for k, v in value.items()
        )
    if isinstance(value, list):
        return len(value) == len(other) and all(
            identical(a, b) for a, b in zip(value, other, strict=True)
        )
    return value == other


def compare(expected, actual, origin):
    if identical(expected, actual):
        return
    where = dict(origin=origin, shot=expected["cut"], frame=expected["frame"])
    if "fps" in expected:
        where["fps"] = expected["fps"]
    if not isinstance(actual, dict):
        raise MismatchError("record", expected, actual, **where)
    for field, value in expected.items():
        if field not in actual:
            raise MismatchError(field, value, "<missing>", **where)
        other = actual[field]
        if field == "cels" and isinstance(other, list):
            value, other = sorted(value, key=canonical), sorted(other, key=canonical)
        if not identical(value, other):
            raise MismatchError(field, value, other, **where)
    for extra in actual.keys() - expected.keys():
        raise MismatchError(extra, "<absent>", actual[extra], **where)


def check_events(expected, rows, origin):
    # Simultaneous changes can be enumerated in different part orders.
    def order(row):
        return (
            row["tick"],
            *(row.get(k, "") for k in ("kind", "character", "part", "note")),
        )

    ordered = sorted(expected, key=order)
    actual = sorted(rows, key=order)
    for i, event in enumerate(ordered):
        compare(event, actual[i] if i < len(actual) else None, origin)
    if len(actual) > len(expected):
        raise MismatchError("extra-event", None, actual[len(expected)], origin=origin)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field in trace")
    return result


def coverage(mask, frames):
    result = dict(ranges=[], gaps=[], frames=sum(mask), total=len(frames))
    start = frames.start
    for covered, run in groupby(mask[start:]):
        end = start + sum(1 for _ in run)
        result["ranges" if covered else "gaps"].append([start, end])
        start = end
    return result


def review_rows(report, events, frames, comparison):
    """Check the planned windows independently of full-clock sample coverage."""
    field = "compare_samples" if comparison else "samples"
    if report is None:
        return None, None
    window = "compare_window" if comparison else "window"
    covered = bytearray(frames.stop)
    regular = bytearray(frames.stop)
    for event in events:
        start, stop = event[window]
        covered[start:stop] = b"\x01" * (stop - start)
        if event["kind"] == "regular":
            regular[start:stop] = covered[start:stop]
    if not comparison:
        planned = coverage(covered, frames)
    if report.get("scan_all"):
        covered[frames.start:] = b"\x01" * len(frames)
    if not comparison:
        for key, expected in (
            ("regular", coverage(regular, frames)),
            ("planned", planned),
            ("inspected", coverage(covered, frames) if field in report else None),
        ):
            if canonical(report[key]) != canonical(expected):
                raise MismatchError(key, expected, report[key], origin="review")
    if field not in report:
        return None, None
    rows = report[field]
    if not isinstance(rows, list) or len(rows) != sum(covered):
        raise MismatchError(
            field, sum(covered), len(rows) if isinstance(rows, list) else None, origin="review"
        )
    return covered, iter(rows)


def read_review(path, plan_pin, contract):
    report = read_json(path)
    clocks = contract.clocks
    header = dict(
        plan_sha256=plan_pin,
        fps=str(clocks[0].fps),
        compare_fps=str(clocks[1].fps) if len(clocks) > 1 else None,
        start=clocks[0].first(contract.spans[0].start),
        endExclusive=clocks[0].first(contract.spans[-1].end),
    )
    for key, value in header.items():
        if key not in report or canonical(report[key]) != canonical(value):
            raise MismatchError(key, value, report.get(key), origin="review")
    primary = report["inspected"] is not None
    comparison = report["clock_comparison"] is not None
    if (
        type(report.get("scan_all", False)) is not bool
        or (report.get("scan_all") and not primary)
        or primary != ("samples" in report)
        or comparison != ("compare_samples" in report)
        or (comparison and (not primary or len(clocks) != 2))
    ):
        raise ValueError("Inconsistent review sample coverage")
    return report


def check_samples(contract, timeline, events, trace, output, report):
    summaries = []
    for i, clock in enumerate(contract.clocks):
        frames = clock.frames(contract.spans[0].start, contract.spans[-1].end)
        bounds = (
            (timeline.compare_start, timeline.compare_end) if i else (timeline.start, timeline.end)
        )
        if bounds != (frames.start, frames.stop):
            raise MismatchError("bounds", [frames.start, frames.stop], bounds, fps=str(clock.fps))
        covered, rows = review_rows(report, events, frames, bool(i))
        mapped = 0
        rate = str(timeline.fps * (timeline.multiple if i else 1))
        for expected in contract.samples(clock, events, comparison=bool(i)):
            n = expected["frame"]
            row = timeline.locate(n, compare=bool(i))
            actual = dict(fps=rate, **row)
            compare(expected, actual, "timeline")
            if trace is not None:
                line = trace.readline()
                compare(
                    expected,
                    json.loads(line, object_pairs_hook=unique) if line else None,
                    "trace",
                )
            if rows is not None and covered[n]:
                saved = next(rows)
                # Pixel statistics and filenames have their own media checks.
                observation = {
                    k: v
                    for k, v in saved.items()
                    if k not in ("picture", "original", "previous", "intentional_edit", "rgba_mae")
                }
                observation.setdefault("fps", report["compare_fps" if i else "fps"])
                compare(expected, observation, "review")
            if output is not None:
                output.write(canonical(actual) + "\n")
            mapped += int("source" in expected)
        summaries.append(
            dict(
                fps=str(clock.fps),
                start=frames.start,
                endExclusive=frames.stop,
                frames=len(frames),
                mapped=mapped,
                review_samples=sum(covered) if rows is not None else 0,
            )
        )
    if trace is not None and (line := trace.readline()):
        raise MismatchError(
            "extra-record", None, json.loads(line, object_pairs_hook=unique), origin="trace"
        )
    return summaries


def verify(path, *, trace=None, review=None, out=None, lispect=None):
    from .event_review import capture

    pins = {path: sha256(path)}
    raw = read_json(path)
    plan = Plan.model_validate(raw)
    for extra in (trace, review):
        if extra:
            pins[extra] = sha256(extra)
    for take in plan.takes.values():
        pins[path.parent / take.report] = take.sha256

    # The compiler may append exposures and normalize tracks. Isolate the specification.
    compiled = Plan.model_validate(raw)
    capture(compiled, path.parent)
    timeline = Timeline(compiled)
    contract = Contract(plan, path.parent)
    report = read_review(review, pins[path], contract) if review else None
    with new_take(out) if out else nullcontext() as work:
        with ExitStack() as files:
            stream = files.enter_context(trace.open("rb")) if trace else None
            output = (
                files.enter_context((work / "trace.jsonl").open("x", encoding="utf8"))
                if work
                else None
            )
            events = list(contract.events())
            clocks = check_samples(contract, timeline, events, stream, output, report)
        check_events(events, timeline.events, "events")
        if report is not None:
            check_events(events, report["events"], "review")
        proof = dict(status="not_run")
        if work or lispect is not None:
            boundaries = dict(authored=0, covered=0)
            laws = list(theorems(contract, boundaries))
            program = "\n".join(laws) + "\n"
            if lispect is not None:
                proof = prove(program, len(laws), lispect)
                proof["exposure_boundaries"] = boundaries
            proof.update(program_sha256=digest(program.encode()).hexdigest(), generated=len(laws))
            if work:
                (work / "timeline.lisp").write_text(program, encoding="utf8")
        result = dict(
            success=True,
            scope="event-plan",
            plan_sha256=pins[path],
            clocks=clocks,
            unmapped_shots=[s.id for s in plan.shots if not s.segments],
            cues=len(plan.cues),
            sound_cues=sum(c.kind == "sound" for c in plan.cues),
            changes=[e for e in events if "source_frame" in e],
            proof=proof,
            trace_sha256=pins.get(trace),
            review_sha256=pins.get(review),
            unchecked=["rendered_pixels", "audio_samples", "artistic_approval"],
        )
        if work:
            result.update(
                report=str(out / "report.json"), generated_trace_sha256=sha256(work / "trace.jsonl")
            )
            write(work / "report.json", dict(result, events=events))
        for source, pin in pins.items():
            if sha256(source) != pin:
                raise ValueError(f"Input changed during verification: {source}")
    return result


def command(args):
    try:
        result = verify(
            args.plan, trace=args.trace, review=args.review, out=args.out, lispect=args.lispect
        )
    except MismatchError as exc:
        result = dict(success=False, counterexample=exc.witness)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ZeroDivisionError,
        AttributeError,
        subprocess.TimeoutExpired,
    ) as exc:
        result = dict(success=False, error=str(exc))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=None if args.quiet else 2))
    elif not result["success"]:
        print(result.get("error") or canonical(result.get("counterexample")), file=sys.stderr)
    elif not args.quiet:
        for clock in result["clocks"]:
            print(
                f"{clock['fps']} fps: {clock['frames']} frames checked, "
                f"{clock['mapped']} source-mapped, {clock['review_samples']} saved review samples"
            )
        print(
            f"Lispect: {result['proof']['status']}. Pixels, audio and artistic approval unchecked."
        )
        if args.out:
            print(result["report"])
    return 0 if result["success"] else 1
