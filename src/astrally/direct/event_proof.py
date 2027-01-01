"""Closed Lispect verification units. Batch claims only under a common domain."""

import json
import subprocess
from fractions import Fraction

from astrally import lispect
from astrally.scripts.cel_law import verify_batches

# Keep the size of Lispect's short-circuit expressions bounded.
BLOCK = 64


def conjunction(claims):
    return claims[0] if len(claims) == 1 else "(and " + "\n       ".join(claims) + ")"


def mapping(contract, span, name, clock, last, membership, domain, coverage):
    seg = span.segment
    a, b = (clock.ticks_per_second / clock.fps).as_integer_ratio()
    start, stop = span.start * b, span.end * b
    width = stop - start
    first, delta = seg.first, seg.stop - seg.first
    limit = max(seg.stop, first + 1)
    # Lispect i64 arithmetic wraps. Bound both endpoint products, their weighted
    # sum and the upper floor witness before claiming exact integer arithmetic.
    if limit * width >= 1 << 63:
        raise ValueError(f"Lispect i64 retime overflow on {span.shot}")
    weighted = f"(+ (* {first} (- {stop} (* n {a}))) (* {seg.stop} (- (* n {a}) {start})))"
    claims = [
        f"(>= r {first})",
        f"(< r {limit})",
        f"(<= (* r {width}) y)",
        f"(< y (* (+ r 1) {width}))",
    ]
    source = f"(+ {first} (/ (* (- (* n {a}) {start}) {delta}) {width}))"
    variables = "(n i64)"
    bounds = f"(>= n 0) (<= n {last})"
    thresholds = sorted(
        {
            key.frame
            for track in contract.parts(span)
            for key in track
            if first < key.frame < seg.stop
        }
    )
    lo = clock.first(span.start)
    aligned = delta > 1 and start % a == 0 and width % (a * delta) == 0
    if coverage is not None:
        coverage["authored"] += len(thresholds)
        coverage["covered"] += delta - 1 if aligned else len(thresholds)
    if aligned:
        # One theorem for every possible interior source boundary, even keys
        # absent from this cut. Check exact cancellation against original weights.
        stride = width // (a * delta)
        source = f"(+ {first} (/ (- n {lo}) {stride}))"
        variables += " (k i64)"
        bounds += f" (> k {first}) (< k {seg.stop})"
        claims.extend(
            [
                f"(= (* {lo} {a}) {start})",
                f"(= (* {stride} (* {a} {delta})) {width})",
                f"(= (>= r k) (>= n (+ {lo} (* (- k {first}) {stride}))))",
            ]
        )
    else:
        for k in thresholds:
            tick = span.start + Fraction((k - first) * (span.end - span.start), delta)
            claims.append(f"(= (>= r {k}) (>= n {clock.first(tick)}))")
    for index in range(0, len(claims), BLOCK):
        body = conjunction(claims[index : index + BLOCK])
        yield (
            f"(defthm mapping-{name}-{index} ({variables})\n"
            f"  (requires (and {bounds}))\n"
            f"  (and {membership}\n"
            f"    (if {domain}\n"
            f"      (let ((r {source}) (y {weighted}))\n"
            f"        {body}) true)))"
        )


def theorems(contract, coverage=None):
    end = contract.spans[-1].end
    for i, clock in enumerate(contract.clocks):
        a, b = (clock.ticks_per_second / clock.fps).as_integer_ratio()
        last = clock.first(end)
        if last * a >= 1 << 63:
            raise ValueError(f"Lispect i64 clock overflow at {clock.fps} fps")
        checks = []
        for j, span in enumerate(contract.spans):
            frames = clock.frames(span.start, span.end)
            domain = f"(and (>= n {frames.start}) (< n {frames.stop}))"
            ticks = f"(and (>= (* n {a}) {span.start * b}) (< (* n {a}) {span.end * b}))"
            membership = f"(= {ticks} {domain})"
            if span.segment:
                yield from mapping(
                    contract, span, f"{i}-{j}", clock, last, membership, domain, coverage
                )
            else:
                checks.append(membership)
        for cue in contract.cues:
            for tick in (cue.tick, cue.until):
                if tick is not None:
                    checks.append(f"(= (>= (* n {a}) {tick * b}) (>= n {clock.first(tick)}))")
        for offset in range(0, len(checks), BLOCK):
            yield (
                f"(defthm clock-{i}-{offset} ((n i64))\n"
                f"  (requires (and (>= n 0) (<= n {last})))\n"
                f"  {conjunction(checks[offset : offset + BLOCK])})"
            )


def prove(program, count, executable):
    if executable == "lispect":
        executable = lispect.compiler()
        if not executable:
            raise ValueError("Lispect is required for the event proof")

    def verify(batch, size):
        _verify(batch, size, executable)

    verify_batches(program, count, executable, "event plan", verify, timeout=120)
    return dict(status="proved", theorems=count, obligations=2 * count + program.count("(/ "))


def _verify(program, count, executable):
    result = subprocess.run(
        [executable, "--json", "verify", "-"],
        input=program,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise ValueError((result.stderr or result.stdout).strip() or "Lispect failed")
    evidence = json.loads(result.stdout)
    # Each generated requires has a consistency check. Each theorem also has
    # its goal and one safety obligation per division in the emitted program.
    expected = 2 * count + program.count("(/ ")
    if (
        not isinstance(evidence, dict)
        or not count
        or evidence.get("ok") is not True
        or type(evidence.get("theorems")) is not int
        or evidence["theorems"] != count
        or type(evidence.get("obligations")) is not int
        or evidence["obligations"] != expected
    ):
        raise ValueError("Incomplete Lispect proof evidence")
