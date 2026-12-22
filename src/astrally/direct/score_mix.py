"""Block the stereo delay taps of a score voice in one native call."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("score_mix") as binary:
            mix = ct.CDLL(str(binary)).score_mix
        mix.argtypes = [ct.c_int, ct.c_int, *([ct.c_void_p] * 5)]
        return mix
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def stereo(dry, reflected, taps):
    n = len(dry)
    if (
        not 4096 <= n <= 288000
        or len(taps) != 2
        or len(taps[0]) != len(taps[1])
        or not 3 <= len(taps[0]) <= 35
        or any(
            a.shape != (n,)
            or a.dtype != np.float64
            or not a.flags.c_contiguous
            or not a.flags.aligned
            for a in (dry, reflected)
        )
        or (mix := library()) is None
    ):
        return None
    delays, gains = zip(*(tap for channel in taps for tap in channel), strict=True)
    delays = np.array(delays, np.int32)
    gains = np.array(gains, np.float64)
    out = np.empty((n, 2))
    if mix(
        n,
        len(taps[0]),
        dry.ctypes.data,
        reflected.ctypes.data,
        delays.ctypes.data,
        gains.ctypes.data,
        out.ctypes.data,
    ):
        return None
    return out
