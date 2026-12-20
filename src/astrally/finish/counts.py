"""Count finite master pixels after save_exr has checked the half-float range."""

import ctypes
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from astrally.direct.host_cache import compiled_host


@cache
def _shared():
    try:
        with compiled_host("finish_lispect") as binary:
            library = ctypes.CDLL(str(binary))
            functions = (
                library.lispect_sum_flags,
                library.lispect_any_positive,
                library.lispect_any_zero,
                library.lispect_any_different,
            )
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None
    for fn, buffers in zip(functions, (2, 1, 1, 2), strict=True):
        fn.argtypes = [
            ctypes.c_size_t,
            *([ctypes.c_void_p, ctypes.c_size_t] * buffers),
            ctypes.POINTER(ctypes.c_uint64),
        ]
        fn.restype = ctypes.c_int
    return functions


@cache
def _kernel():
    if (shared := _shared()) is not None:

        def packed(frame, half, n):
            result = ctypes.c_uint64()
            if shared[0](n, frame, 16 * n, half, 8 * n, ctypes.byref(result)):
                raise RuntimeError("Lispect pixel count failed")
            return result.value

        return packed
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


def black_frame(half: np.ndarray) -> bool:
    """Exact max(RGB) == 0 on a finite, validated master. Ignore alpha."""
    if (
        half.dtype == np.float16
        and half.ndim == 3
        and half.shape[2] == 4
        and half.size
        and half.flags.c_contiguous
        and (shared := _shared()) is not None
    ):
        n, addr, size = half.size // 4, half.ctypes.data, half.nbytes
        result = ctypes.c_uint64()
        if shared[1](n, addr, size, ctypes.byref(result)):
            raise RuntimeError("Lispect positive channel scan failed")
        if result.value:
            return False
        # All negative is distinct from black. Both signs of zero compare equal.
        if shared[2](n, addr, size, ctypes.byref(result)):
            raise RuntimeError("Lispect zero channel scan failed")
        return bool(result.value)
    rgb = half[..., :3]
    if rgb.size and np.any(rgb[0, :32] > 0):
        return False
    return bool(np.max(rgb) == 0)


def same_frame(half: np.ndarray, previous: np.ndarray | None) -> bool:
    """Compare every stored RGBA component, including alpha and signed zeros."""
    if previous is None or half.shape != previous.shape:
        return False
    if (
        half.dtype == previous.dtype == np.float16
        and half.flags.c_contiguous
        and previous.flags.c_contiguous
        and (shared := _shared()) is not None
    ):
        result = ctypes.c_uint64()
        if shared[3](
            half.size,
            half.ctypes.data,
            half.nbytes,
            previous.ctypes.data,
            previous.nbytes,
            ctypes.byref(result),
        ):
            raise RuntimeError("Lispect frame comparison failed")
        return not result.value
    return bool(np.array_equal(half, previous))
