"""Optional CPU acceleration for reference-score. NumPy is the portable implementation."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("reference_kernel") as binary:
            lib = ct.CDLL(str(binary))
        doubles = np.ctypeslib.ndpointer(np.float64, flags=("C_CONTIGUOUS", "ALIGNED"))
        indices = np.ctypeslib.ndpointer(np.int64, flags=("C_CONTIGUOUS", "ALIGNED", "WRITEABLE"))
        lib.assign_cells.argtypes = [ct.c_int] * 5 + [
            ct.c_double,
            *([ct.c_int] * 4),
            doubles,
            doubles,
            doubles,
            indices,
        ]
        lib.assign_cells.restype = None
        lib.convolve.argtypes = [ct.c_int] * 3 + [doubles, doubles, doubles, ct.c_int]
        lib.convolve.restype = None
        return lib
    except (AttributeError, OSError, RuntimeError, TimeoutExpired):
        return None


def assign(lab, colors, positions, gh, gw, reach, far, *, window=None):
    h, w, channels = lab.shape
    height, width, top, left = window or (h, w, 0, 0)
    if height * width < 16384 or (lib := library()) is None:
        return None
    if not (
        channels == 3
        and 0 < gh <= height <= 800
        and 0 <= top < top + h <= height
        and 0 < gw <= width <= 800
        and 0 <= left < left + w <= width
        and colors.shape == (gh * gw, 3)
        and positions.shape == (gh * gw, 2)
        and 0 <= reach <= 4
    ):
        raise ValueError("Invalid reference-score grid")
    labels = np.empty((h, w), np.int64)
    lib.assign_cells(
        h, w, gh, gw, reach, far, height, width, top, left, lab, colors, positions, labels
    )
    return labels


def convolve(padded, kernel, shape, axis):
    h, w, c = shape
    if h * w < 16384 or (lib := library()) is None:
        return None
    expected = list(shape)
    expected[axis] += len(kernel) - 1
    if not (
        c == 3
        and 0 < h <= 800
        and 0 < w <= 800
        and axis in (0, 1)
        and kernel.ndim == 1
        and 0 < len(kernel) <= 21
        and tuple(expected) == padded.shape
    ):
        raise ValueError("Invalid reference-score filter")
    result = np.empty(shape)
    lib.convolve(h, w, len(kernel), kernel, padded, result, axis == 0)
    return result
