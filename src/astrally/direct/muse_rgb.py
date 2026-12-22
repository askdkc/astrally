"""Adjacent RGB variation and total intensity in one Lispect batch."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


def _checked_size(current: bytes, previous: bytes) -> int:
    n = len(current)
    if n != len(previous) or n > 960 * 960 * 3:
        raise ValueError("Expected matching RGB buffers up to 960 by 960")
    return n


def numpy_stats(current: bytes, previous: bytes) -> tuple[int, int]:
    _checked_size(current, previous)
    a = np.frombuffer(current, np.uint8)
    b = np.frombuffer(previous, np.uint8)
    return int(np.abs(np.subtract(a, b, dtype=np.int16)).sum()), int(a.sum())


@cache
def scanner(backend: str):
    if backend == "numpy":
        return numpy_stats
    if backend not in ("auto", "lispect"):
        raise ValueError(f"Unknown RGB backend: {backend}")
    try:
        with compiled_host("muse_rgb") as binary:
            scan = ct.CDLL(str(binary)).muse_rgb
        scan.argtypes = [ct.c_uint32, ct.c_char_p, ct.c_char_p, ct.POINTER(ct.c_uint32)]
        scan.restype = ct.c_int
    except (AttributeError, OSError, RuntimeError, TimeoutExpired) as exc:
        if backend == "auto":
            return numpy_stats
        raise RuntimeError(f"Lispect RGB scan unavailable: {exc}") from exc

    def stats(current: bytes, previous: bytes) -> tuple[int, int]:
        n = _checked_size(current, previous)
        result = (ct.c_uint32 * 2)()
        if scan(n, current, previous, result):
            raise RuntimeError("Lispect RGB scan failed")
        return result[0], result[1]

    return stats
