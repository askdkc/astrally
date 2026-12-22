"""Batch placement for the two seeded procedural school generators."""

import ctypes as ct
import math
import random
import sys
from array import array
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("placements") as binary:
            scan = ct.CDLL(str(binary)).place_school
        ptr = ct.c_void_p
        scan.argtypes = [ct.c_int] * 3 + [
            ct.c_char_p,
            ct.c_int,
            ptr,
            ptr,
            ptr,
            ct.c_double,
            ptr,
            ptr,
            ct.POINTER(ct.c_int),
        ]
        return scan
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def place(builder, spec, names, clearance, gradient, counts):
    n = spec.count
    if (
        not 4096 <= n <= 500000
        or len(spec.size_m) != 3
        or len(clearance) != 3
        or sys.byteorder != "little"
        or sys.implementation.name != "cpython"
        or type(builder.rng) is not random.Random
        or not hasattr(builder, "rows")
        or not all(
            isinstance(builder.rows[k], array)
            and builder.rows[k].typecode == "f"
            and not builder.rows[k]
            for k in names
        )
    ):
        return False
    if spec.strands:
        counts = [
            2 * math.ceil(s * 0.5 / d) + 3 for s, d in zip(spec.size_m, clearance, strict=True)
        ]
    if (
        len(counts) != 3
        or math.prod(counts) > 16_000_000
        or min(counts) < 1
        or (scan := library()) is None
    ):
        return False
    shape = np.array(counts, np.int32)
    size = np.array(spec.size_m, np.float64)
    gap = np.array(clearance, np.float64)
    grid = np.zeros(math.prod(counts), np.int32)
    rows = np.empty((n, 5), np.float64)
    rng = random.Random(0)
    rng.setstate(builder.rng.getstate())
    i = 0
    while i < n:
        state = rng.getstate()
        words = min(262144, max(4096, (n - i) * 32))
        data = rng.randbytes(words * 4)
        used = ct.c_int()
        end = scan(
            int(spec.strands),
            n,
            i,
            data,
            words,
            shape.ctypes.data,
            size.ctypes.data,
            gap.ctypes.data,
            gradient,
            grid.ctypes.data,
            rows.ctypes.data,
            ct.byref(used),
        )
        if end <= i:
            return False
        # Replay only committed draws, including the per-instance scale.
        rng.setstate(state)
        rng.getrandbits(32 * used.value)
        i = end
    for i, name in enumerate(names):
        group = rows[i :: len(names)]
        block = np.zeros((len(group), 8), np.float32)
        block[:, :4] = group[:, :4]
        block[:, 5] = group[:, 4]
        block[:, 6] = np.arange(len(group))
        builder.rows[name].frombytes(block.tobytes())
    builder.rng.setstate(rng.getstate())
    return True
