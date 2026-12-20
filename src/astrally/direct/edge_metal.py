"""Exact squared distances from queries to compressed contour runs."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("edge_metal") as binary:
            fn = ct.CDLL(str(binary)).edge_distances
        fn.argtypes = [
            ct.c_int,
            ct.c_int,
            ct.c_void_p,
            ct.c_int,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_int,
            ct.POINTER(ct.c_double),
        ]
        fn.restype = ct.c_int
        return fn
    except (AttributeError, OSError, RuntimeError, TimeoutExpired):
        return None


def distances(target, indices, *, device="metal", gpu_ms=None):
    if (
        target.ndim != 2
        or target.dtype != np.bool_
        or max(target.shape) > 32767
        or indices.ndim != 1
        or indices.dtype != np.int64
        or not 1 <= indices.size <= min(target.size, 2**22)
        or (fn := library()) is None
    ):
        return None
    h, w = target.shape
    mask = np.ascontiguousarray(target)
    points = np.require(indices, requirements=["C", "A"])
    out = np.empty(indices.size, np.int64)
    mode = {"metal": 0, "cpu": 1, "auto": 2}[device]
    if fn(w, h, mask.ctypes.data, points.size, points.ctypes.data, out.ctypes.data, mode, gpu_ms):
        return None
    return out
