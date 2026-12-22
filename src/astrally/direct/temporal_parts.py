"""Visibility, pixel centroids and exact part updates for native history buffers."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def _kernel():
    try:
        with compiled_host("temporal_parts") as binary:
            scan = ct.CDLL(str(binary)).temporal_parts
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None
    flags = ("C_CONTIGUOUS", "ALIGNED")
    labels = np.ctypeslib.ndpointer(np.uint32, ndim=2, flags=flags)
    pixels = np.ctypeslib.ndpointer(np.uint8, ndim=3, flags=flags)
    rows = np.ctypeslib.ndpointer(np.int64, ndim=2, flags=(*flags, "WRITEABLE"))
    scan.argtypes = [ct.c_int] * 3 + [labels, labels, pixels, pixels, rows]
    scan.restype = ct.c_int
    return scan


def _numpy_parts(ids, obj, rgba, prior, old):
    result = {}
    for index in ids.values():
        selected = obj == index
        if not selected.any():
            continue
        y, x = np.nonzero(selected)
        location = complex(float(x.mean()), float(y.mean()))
        changed = (
            prior is None
            or not np.array_equal(obj == index, prior == index)
            or not np.array_equal(rgba[selected], old[selected])
        )
        result[index] = location, changed
    return result


def scanner(pixel_visits):
    # A first verified build costs about 0.3 s here. Avoid starting one for
    # short takes where the old per-part mask scans cost less than that.
    if pixel_visits < 64_000_000 and not _kernel.cache_info().currsize:
        return _numpy_parts
    return part_stats


def part_stats(ids, obj, rgba, prior, old):
    """Map each visible ID to its centroid and change flag. Background is ID zero."""
    n = len(ids)
    first = prior is None
    prev, pixels = (obj, rgba) if first else (prior, old)
    if (
        obj.ndim != 2
        or not 0 < min(obj.shape) <= max(obj.shape) <= 16384
        or rgba.shape != (*obj.shape, 4)
        or prev.shape != obj.shape
        or pixels.shape != rgba.shape
        or obj.dtype != np.uint32
        or prev.dtype != obj.dtype
        or rgba.dtype != np.uint8
        or pixels.dtype != rgba.dtype
        or not all(type(i) is int and 1 <= i <= n for i in ids.values())
        or not all(a.flags.c_contiguous and a.flags.aligned for a in (obj, rgba, prev, pixels))
        or (scan := _kernel()) is None
    ):
        return _numpy_parts(ids, obj, rgba, prior, old)

    rows = np.zeros((n + 1, 4), np.int64)
    status = scan(obj.shape[1], obj.shape[0], n, obj, prev, rgba, pixels, rows)
    if status == 1:
        # Preserve NumPy's handling of unlisted labels without indexing past rows.
        return _numpy_parts(ids, obj, rgba, prior, old)
    if status:
        raise RuntimeError("Lispect temporal scan failed")
    return {
        i: (complex(sx / (2 * count), sy / count), first or bool(update))
        for i, (count, sx, sy, update) in enumerate(rows.tolist())
        if i and count
    }
