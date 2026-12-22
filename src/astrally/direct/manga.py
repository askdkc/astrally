"""Verified byte operations for local manga tools and the exact 2x RGB fast path."""

import ctypes as ct
from functools import cache, lru_cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    with compiled_host("manga") as path:
        lib = ct.CDLL(str(path))
    lib.half_rgb.argtypes = [ct.c_size_t, ct.c_size_t, *([ct.c_void_p] * 6)]
    lib.ink_mask.argtypes = [ct.c_size_t, *([ct.c_void_p] * 3)]
    lib.apply_repair.argtypes = [ct.c_size_t, *([ct.c_void_p] * 5)]
    return lib


def _bytes(a, shape):
    if a.shape != shape or a.dtype != np.uint8:
        raise ValueError("Expected aligned 8-bit planes")
    return np.ascontiguousarray(a)


def ink_mask(sketch, alpha):
    h, w = sketch.shape
    args = [_bytes(a, (h, w)) for a in (sketch, alpha)]
    out = np.empty((h, w), np.uint8)
    if library().ink_mask(out.size, *(a.ctypes.data for a in args), out.ctypes.data):
        raise RuntimeError("Lispect ink conversion failed")
    return out


def repair(base, candidate, mask, guard):
    h, w = mask.shape
    args = [_bytes(a, (h, w, 3)) for a in (base, candidate)]
    args.extend(_bytes(a, (h, w)) for a in (mask, guard))
    out = np.empty((h, w, 3), np.uint8)
    if library().apply_repair(mask.size, *(a.ctypes.data for a in args), out.ctypes.data):
        raise RuntimeError("Lispect repair failed")
    return out


@lru_cache(maxsize=8)
def _taps(size):
    # Pixel centers relative to the sample center at 2:1 reduction.
    t = (np.arange(12) - 5.5) / 2
    k = np.sinc(t) * np.sinc(t / 3)
    taps = np.tile(k, (size, 1))
    for i in range(3):
        taps[i, : 5 - 2 * i] = 0
        taps[-i - 1, 7 + 2 * i :] = 0
    fixed = np.rint(taps * (2**22 / taps.sum(axis=1, keepdims=True))).astype(np.int32)
    if np.max(np.abs(fixed).sum(axis=1)) * 255 > np.iinfo(np.int32).max:
        raise ArithmeticError("Lanczos accumulator overflow")
    return fixed


def half_rgb(src):
    """Return None for unsupported inputs or installations without Lispect."""
    h, w, c = src.shape
    if (
        min(w, h) < 12
        or w % 2
        or h % 2
        or c != 3
        or src.dtype != np.uint8
        or not src.flags.c_contiguous
    ):
        return None
    try:
        lib = library()
    except (OSError, RuntimeError, TimeoutExpired, AttributeError):
        return None
    # On tall images Pillow can reverse the two passes. Rounding between
    # axes is observable. Probe the installed build before matching its order.
    if h > 2 * w and _vertical_first():
        swapped = half_rgb(np.ascontiguousarray(src.transpose(1, 0, 2)))
        return np.ascontiguousarray(swapped.transpose(1, 0, 2))
    tmp = np.empty((h, w // 2, 3), np.uint8)
    dst = np.empty((h // 2, w // 2, 3), np.uint8)
    arrays = (src, tmp, dst, _taps(w // 2), _taps(h // 2), np.zeros(h, np.uint8))
    if lib.half_rgb(w // 2, h // 2, *(a.ctypes.data for a in arrays)):
        raise RuntimeError("Lispect RGB reduction failed")
    return dst


@cache
def _vertical_first():
    from PIL import Image

    probe = Image.fromarray(np.arange(30 * 14 * 3, dtype=np.uint8).reshape(30, 14, 3))
    method = Image.Resampling.LANCZOS
    vertical = probe.resize((14, 15), method).resize((7, 15), method)
    return probe.resize((7, 15), method).tobytes() == vertical.tobytes()
