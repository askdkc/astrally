"""Adapt exact Python integers and rationals to the Lispect clock kernels."""

import ctypes as ct
from fractions import Fraction
from functools import cache, lru_cache
from math import lcm
from subprocess import TimeoutExpired

_I64_MAX = (1 << 63) - 1


@cache
def _library():
    from astrally.direct.host_cache import compiled_host

    try:
        with compiled_host("clock_math") as binary:
            library = ct.CDLL(str(binary))
    except (OSError, RuntimeError, TimeoutExpired):
        return None
    signatures = (("floor_ratio", 2), ("ceil_ratio", 2), ("round_ratio", 2), ("retime_frame", 5))
    for name, count in signatures:
        function = getattr(library, name)
        function.argtypes = [ct.c_int64] * count
        function.restype = ct.c_int64
    library.union_windows.argtypes = [ct.c_int64] * 3 + [ct.POINTER(ct.c_int64)] * 4
    library.union_windows.restype = None
    return library


def floor_ratio(numerator, denominator):
    if (
        -_I64_MAX - 1 <= numerator <= _I64_MAX
        and 0 < denominator <= _I64_MAX
        and (library := _library()) is not None
    ):
        return library.floor_ratio(numerator, denominator)
    return numerator // denominator


def ceil_ratio(numerator, denominator):
    if (
        -_I64_MAX - 1 <= numerator <= _I64_MAX
        and 0 < denominator <= _I64_MAX
        and (library := _library()) is not None
    ):
        return library.ceil_ratio(numerator, denominator)
    return -(-numerator // denominator)


def round_ratio(numerator, denominator):
    if (
        -_I64_MAX - 1 <= numerator <= _I64_MAX
        and 0 < denominator <= _I64_MAX
        and (library := _library()) is not None
    ):
        return library.round_ratio(numerator, denominator)
    return round(Fraction(numerator, denominator))


def frame_at_sample(sample, rate, fps):
    """Locate the frame owning a PCM sample under floored frame boundaries."""
    return floor_ratio((sample + 1) * fps - 1, rate)


def sample_at_edit_frame(frame, rate, fps):
    tick, fps = Fraction(frame * rate), Fraction(fps)
    return round_ratio(tick.numerator * fps.denominator, tick.denominator * fps.numerator)


@lru_cache(maxsize=256)
def coefficients(speed, ramp, intervals):
    step = Fraction(speed)
    bend = (Fraction(ramp) - step) / (2 * max(1, intervals - 2)) if ramp else Fraction(0)
    denominator = lcm(step.denominator, bend.denominator)
    step = step.numerator * (denominator // step.denominator)
    bend = bend.numerator * (denominator // bend.denominator)
    return step, bend, denominator


def retime(first, frame, step, bend, denominator):
    # Keep Python's arbitrary-precision behavior for very large legacy clocks.
    speed_bound = abs(step) + abs(bend) * abs(frame - 1)
    position_bound = speed_bound * abs(frame)
    if (
        type(frame) is int
        and abs(frame) < _I64_MAX
        and 0 <= first <= _I64_MAX
        and 0 < denominator <= _I64_MAX
        and max(speed_bound, position_bound, abs(bend)) <= _I64_MAX
        and first <= _I64_MAX - position_bound // denominator
        and (library := _library()) is not None
    ):
        return library.retime_frame(first, frame, step, bend, denominator)
    return first + (frame * (step + (frame - 1) * bend)) // denominator


def coverage(windows, start, end):
    if not (
        type(start) is type(end) is int
        and max(abs(start), abs(end)) < 1 << 31
        and all(type(a) is type(b) is int and max(abs(a), abs(b)) < 1 << 31 for a, b in windows)
        and (library := _library()) is not None
    ):
        return None
    size = len(windows)
    window_data = (ct.c_int64 * (2 * size))(*(edge for span in windows for edge in span))
    merged, gaps = (ct.c_int64 * (2 * size))(), (ct.c_int64 * (2 * (size + 1)))()
    summary = (ct.c_int64 * 3)()
    library.union_windows(size, start, end, window_data, merged, gaps, summary)
    return dict(
        ranges=[merged[2 * i : 2 * i + 2] for i in range(summary[0])],
        gaps=[gaps[2 * i : 2 * i + 2] for i in range(summary[1])],
        frames=summary[2], total=end - start,
    )
