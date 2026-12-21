"""Single-pass palette application and per-ID changes on registered cel planes."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np
from PIL import ImageColor

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("cel_paint") as binary:
            lib = ct.CDLL(str(binary))
        lib.paint_rgba.argtypes = [ct.c_size_t, *([ct.c_void_p] * 6)]
        lib.paint_stats.argtypes = [ct.c_size_t, *([ct.c_void_p] * 7)]
        lib.paint_majorities.argtypes = [ct.c_size_t, ct.c_size_t, *([ct.c_void_p] * 4)]
        return lib
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def _plane(a, shape, dtype):
    return a.shape == shape and a.dtype == dtype and a.flags.c_contiguous and a.flags.aligned


def majorities(groups, prior, count):
    """Strict nonzero majority by group. Zero means absent, tied or background."""
    if (
        groups.ndim != 2
        or groups.dtype not in (np.int32, np.uint16)
        or groups.size > 0xFFFFFFFF
        or not _plane(prior, groups.shape, np.uint16)
        or (lib := library()) is None
    ):
        return None
    labels = np.require(groups, dtype=np.int32, requirements=["C", "A"])
    work = np.zeros((count, 3), np.uint32)
    winners = np.zeros(count, np.uint16)
    if lib.paint_majorities(
        groups.size,
        count,
        labels.ctypes.data,
        prior.ctypes.data,
        work.ctypes.data,
        winners.ctypes.data,
    ):
        raise RuntimeError("Invalid temporal paint groups")
    return winners


def colorize(ids, line, owners, regions, palette, shades):
    if (
        ids.ndim != 2
        or ids.size < 65536
        or not _plane(ids, line.shape, np.uint16)
        or not _plane(line, ids.shape, np.uint8)
        or not _plane(owners, ids.shape, np.uint16)
        or (lib := library()) is None
    ):
        return None
    table = np.zeros((65536, 6), np.uint8)
    shadow = None
    for name, reg in regions.items():
        table[reg.id, :3] = ImageColor.getrgb(palette[reg.fill])
        table[reg.id, 3:] = ImageColor.getrgb(palette[reg.ink])
        for style in reg.shades:
            if shadow is None:
                shadow = np.zeros((*ids.shape, 4), np.uint8)
            mask = shades[name, style]
            if mask.shape != ids.shape or mask.dtype != np.bool_:
                return None
            if np.any(mask & ((ids != reg.id) | (shadow[..., 3] != 0))):
                raise ValueError(f"Overlapping or escaped shadow {name}.{style}")
            shadow[mask] = (*ImageColor.getrgb(palette[style]), 255)
    out = np.empty((*ids.shape, 4), np.uint8)
    if lib.paint_rgba(
        ids.size,
        ids.ctypes.data,
        owners.ctypes.data,
        line.ctypes.data,
        table.ctypes.data,
        shadow.ctypes.data if shadow is not None else None,
        out.ctypes.data,
    ):
        raise RuntimeError("Lispect palette application failed")
    return out


def stats(ids, line, rgba, old, prev, prior):
    shape = ids.shape

    def valid(i, ink, r):
        return (
            _plane(i, shape, np.uint16)
            and _plane(ink, shape, np.uint8)
            and _plane(r, (*shape, 4), np.uint8)
        )

    if (
        ids.size < 65536
        or not valid(ids, line, rgba)
        or (old is not None and not valid(old, prev, prior))
        or (lib := library()) is None
    ):
        return None
    rows = np.zeros((65536, 4), np.uint64)
    previous = [a.ctypes.data for a in (old, prev, prior)] if old is not None else [None] * 3
    if lib.paint_stats(
        ids.size, ids.ctypes.data, line.ctypes.data, rgba.ctypes.data, *previous, rows.ctypes.data
    ):
        raise RuntimeError("Lispect temporal paint scan failed")
    return rows
