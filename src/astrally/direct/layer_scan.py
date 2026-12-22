"""Native passes for linear compositing and rigid cel history."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("layer_scan") as binary:
            lib = ct.CDLL(str(binary))
        n, i, f, p = ct.c_size_t, ct.c_int, ct.c_float, ct.c_void_p
        lib.decode8.argtypes = lib.decode16.argtypes = [n, i, p, p, p, p]
        lib.pack_sdr.argtypes = [n, p, p, p, i, p]
        lib.display_bytes.argtypes = [n, p, p]
        lib.pack_rgb8.argtypes = [n, p, p, p]
        lib.blend_layers.argtypes = [n, p, p, f, f, i, p]
        lib.layer_write.argtypes = [n, i, p, ct.c_uint32, f, p, p, p, p, p]
        lib.layer_history.argtypes = [n, i, i, p, ct.c_uint32, p, p, p, p, p]
        for func in (
            lib.decode8,
            lib.decode16,
            lib.blend_layers,
            lib.layer_write,
            lib.layer_history,
        ):
            func.restype = None
        return lib
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def _packed(x, shape, dtype):
    return x.shape == shape and x.dtype == dtype and x.flags.c_contiguous and x.flags.aligned


@cache
def _tables(dtype):
    from astrally.finish.composite import linear

    limit = np.iinfo(dtype).max
    alpha = np.arange(limit + 1, dtype=np.float32) / limit
    return linear(alpha), alpha


def decode(src):
    if (
        src.ndim != 3
        or src.shape[2] not in (3, 4)
        or src.dtype not in (np.uint8, np.uint16)
        or src.size < 3 * 65536
        or not src.flags.c_contiguous
        or not src.flags.aligned
        or (lib := library()) is None
    ):
        return None
    h, w, c = src.shape
    rgb, alpha = _tables(src.dtype)
    if rgb.dtype != np.float32 or alpha.dtype != np.float32:
        return None
    out = np.empty((h, w, 4), np.float32)
    fn = lib.decode8 if src.dtype == np.uint8 else lib.decode16
    fn(h * w, c, src.ctypes.data, rgb.ctypes.data, alpha.ctypes.data, out.ctypes.data)
    return out


def blend(a, b, weight, over):
    if (
        a.ndim != 3
        or a.shape[-1] != 4
        or a.size < 4 * 65536
        or type(weight) not in (int, float)
        or not 0 <= weight <= 1
        or not _packed(a, a.shape, np.float32)
        or not _packed(b, a.shape, np.float32)
        or (lib := library()) is None
    ):
        return None
    out = np.empty_like(a)
    lib.blend_layers(
        a.size // 4, a.ctypes.data, b.ctypes.data, weight, 1 - weight, int(over), out.ctypes.data
    )
    return out


def add(passes, mask, obj, z, transform):
    shape = passes.shape
    h, w = shape
    buffers = (passes.parts, passes.depth, passes.motion, passes.invalid)
    if (
        not 65536 <= h * w < 2**31
        or mask.shape != shape
        or not 0 < obj < 2**32
        or not _packed(passes.parts, shape, np.uint32)
        or not _packed(passes.depth, shape, np.float32)
        or not _packed(passes.motion, (*shape, 2), np.float32)
        or not _packed(passes.invalid, shape, np.bool_)
        or not all(x.flags.writeable for x in buffers)
        or (
            transform is not None
            and (
                not _packed(passes.last, shape, np.uint32)
                or any(type(x) not in (complex, float, int, np.complex128) for x in transform)
            )
        )
        or (lib := library()) is None
    ):
        return False
    pixels = np.flatnonzero(mask).astype(np.int64, copy=False)
    n = len(pixels)
    here = np.empty(n, np.complex128) if transform is not None else None
    lib.layer_write(
        n,
        w,
        pixels.ctypes.data,
        obj,
        z,
        *(x.ctypes.data for x in buffers),
        here.ctypes.data if here is not None else None,
    )
    if here is not None:
        old, base, rotation = transform
        prev = old + (here - base) * rotation
        lib.layer_history(
            n,
            w,
            h,
            pixels.ctypes.data,
            obj,
            here.ctypes.data,
            prev.ctypes.data,
            passes.last.ctypes.data,
            passes.motion.ctypes.data,
            passes.invalid.ctypes.data,
        )
    return True


@cache
def _display_tables():
    from astrally.finish.composite import display

    values = np.arange(15361, dtype=np.uint16).view(np.float16).astype(np.float32)
    return tuple(np.rint(a * 65535).astype("<u2") for a in (display(values), values))


@cache
def rgb8_table():
    codes, _ = _display_tables()
    expected = ((codes.astype(np.uint32) + 128) // 257).astype(np.uint8)
    if (lib := library()) is None:
        return expected
    result = np.empty_like(expected)
    if lib.display_bytes(codes.size, codes.ctypes.data, result.ctypes.data) or not np.array_equal(
        result, expected
    ):
        raise RuntimeError("Lispect display table differs from nearest RGB8")
    return result


def pack_sdr(half, alpha, *, rgb8=False):
    """Match the display transform and rounding of linear half RGBA masters."""
    if (
        half.ndim != 3
        or half.shape[2] != 4
        or not _packed(half, half.shape, np.float16)
        or (lib := library()) is None
    ):
        return None
    if rgb8:
        table = rgb8_table()
        output = np.empty(half.shape, dtype=np.uint8)
        status = lib.pack_rgb8(
            half.size // 4, half.ctypes.data, table.ctypes.data, output.ctypes.data
        )
    else:
        rgb, opacity = _display_tables()
        output = np.empty(half.shape, dtype="<u2")
        status = lib.pack_sdr(
            half.size // 4,
            half.ctypes.data,
            rgb.ctypes.data,
            opacity.ctypes.data,
            int(alpha),
            output.ctypes.data,
        )
    if status == 2:
        raise ValueError("Composite over an opaque background before encoding")
    if status:
        raise ValueError("Grade frame into SDR range before encoding")
    return output.tobytes()
