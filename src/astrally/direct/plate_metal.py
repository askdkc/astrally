"""Metal silhouette lighting and Lispect-checked, display-referred RGBA64LE."""

import ctypes as ct
from functools import cache

import numpy as np

from .host_cache import compiled_host
from .layer_scan import _display_tables, rgb8_table


@cache
def library():
    with compiled_host("plate_metal") as binary:
        lib = ct.CDLL(str(binary))
    ptr = ct.c_void_p
    timing = ct.POINTER(ct.c_double)
    lib.metal_display.argtypes = [ct.c_size_t, ptr, ct.c_int, ptr, ptr, timing]
    lib.metal_rgb8.argtypes = [ct.c_size_t, ptr, ptr, ptr, timing]
    lib.metal_rim.argtypes = [ct.c_int, ct.c_int, ct.c_int, ptr, ptr, ptr, timing]
    return lib


@cache
def _lut():
    return np.stack(_display_tables())


def display(half, alpha, *, rgb8=False):
    if (
        half.ndim != 3
        or half.shape[2] != 4
        or half.dtype != np.float16
        or not half.flags.c_contiguous
        or not 0 < half.size // 4 <= 2**26
    ):
        raise ValueError("Expected a contiguous half RGBA master")
    output = np.empty(half.shape, np.uint8 if rgb8 else "<u2")
    ms = ct.c_double()
    # Keep this specific buffer alive through dispatch. Concurrent first calls
    # can populate functools.cache with different, otherwise temporary arrays.
    table = rgb8_table() if rgb8 else _lut()
    args = (table.ctypes.data, output.ctypes.data, ct.byref(ms))
    if rgb8:
        status = library().metal_rgb8(half.size // 4, half.ctypes.data, *args)
    else:
        status = library().metal_display(half.size // 4, half.ctypes.data, int(not alpha), *args)
    if status == 2:
        raise ValueError("Grade frame into SDR range before encoding")
    if status == 3:
        raise ValueError("Composite over an opaque background before encoding")
    if status:
        raise RuntimeError("Lispect Metal display pass failed")
    return output.tobytes(), ms.value


@cache
def _rim_tables():
    import cv2

    # Match the scene's Gaussian (sigma 4.5), Q8 error diffusion and byte
    # multiplication including halfway cases in the installed OpenCV build.
    kernel = cv2.getGaussianKernel(29, 4.5).ravel()
    left = []
    error = 0.0
    for v in kernel[:14]:
        value = v * 256 + error
        left.append(round(value))
        error = value - left[-1]
    taps = np.array([*left, 256 - 2 * sum(left), *reversed(left)], np.uint16)
    a, b = np.indices((256, 256), dtype=np.uint8)
    table = np.stack([cv2.multiply(a, b, scale=s) for s in (0.0035, 0.0038)])
    return taps, table


def warm_rim(rgba, shift):
    """Apply the court's warm key to a rendered 3D character layer in place."""
    h, w, c = rgba.shape
    if (
        rgba.dtype != np.uint8
        or c != 4
        or not rgba.flags.c_contiguous
        or not rgba.flags.writeable
        or not -w <= shift <= w
        or min(h, w) < 15
        or h * w > 2**26
    ):
        raise ValueError("Expected a writable RGBA8 render and an in-bounds offset")
    taps, gains = _rim_tables()
    ms = ct.c_double()
    if library().metal_rim(
        w, h, shift, rgba.ctypes.data, taps.ctypes.data, gains.ctypes.data, ct.byref(ms)
    ):
        raise RuntimeError("Metal rim pass failed")
    return ms.value


@cache
def _bounds():
    with compiled_host("depth_metal") as binary:
        fn = ct.CDLL(str(binary)).depth_bounds
    fn.argtypes = [ct.c_int, ct.c_int, ct.c_int, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_double)]
    return fn


def depth_bounds(depth):
    """Half-open xyxy boxes for rendered depth planes. Empty layers have right=0."""
    if (
        depth.ndim < 2
        or depth.dtype != np.float32
        or not depth.flags.c_contiguous
        or not depth.flags.aligned
        or not 0 < depth.size <= 2**26
    ):
        raise ValueError("Expected packed float32 depth planes")
    h, w = depth.shape[-2:]
    n = depth.size // (w * h)
    if n > 256 or max(h, w) > 65536:
        raise ValueError("Unsupported depth layout")
    boxes = np.empty((*depth.shape[:-2], 4), dtype=np.int32)
    ms = ct.c_double()
    if _bounds()(n, w, h, depth.ctypes.data, boxes.ctypes.data, ct.byref(ms)):
        raise RuntimeError("Metal depth bounds failed")
    return boxes, ms.value
