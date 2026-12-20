"""Count finite master pixels after save_exr has checked the half-float range."""

import ctypes
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from astrally.direct.host_cache import compiled_host


@cache
def _kernel():
    try:
        with compiled_host("finish_counts") as binary:
            kernel = ctypes.CDLL(str(binary)).astrally_finish_counts
    except (OSError, RuntimeError, TimeoutExpired):
        # A C++ toolchain and executable build cache are optional for finishing.
        return None
    kernel.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    kernel.restype = ctypes.c_uint64
    return kernel


def _numpy_counts(frame, half):
    def outside(channel):
        return (channel < 0) | (channel > 1)

    mask = outside(frame[..., 0]) | outside(frame[..., 1]) | outside(frame[..., 2])
    return int(np.count_nonzero(mask)), int(np.count_nonzero(half[..., 3] < 1))


def count_pixels(frame: np.ndarray, half: np.ndarray) -> tuple[int, int]:
    """Count out-of-SDR RGB before rounding and transparent alpha after rounding."""
    if frame.ndim != 3 or frame.shape[-1] != 4 or frame.shape != half.shape:
        raise ValueError("Expected two matching RGBA frames")
    pixels = frame.size // 4
    if (
        frame.dtype == np.float32
        and half.dtype == np.float16
        and frame.flags.c_contiguous
        and half.flags.c_contiguous
        and pixels < 0xFFFFFFFF
        and (kernel := _kernel()) is not None
    ):
        packed = kernel(frame.ctypes.data, half.ctypes.data, pixels)
        outside, transparent = packed & 0xFFFFFFFF, packed >> 32
        if outside > pixels or transparent > pixels:
            raise RuntimeError("Invalid Lispect pixel counts")
        return outside, transparent
    return _numpy_counts(frame, half)
