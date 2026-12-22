"""Verified Lispect reductions for finite float32 frames and lossless half EXRs."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired
from warnings import warn

import numpy as np

from astrally.direct.host_cache import compiled_host


@cache
def load():
    with compiled_host("finish_metal") as binary:
        fn = ct.CDLL(str(binary)).finish_scan
    fn.argtypes = [
        ct.c_size_t,
        *([ct.c_void_p] * 3),
        ct.POINTER(ct.c_uint64),
        ct.POINTER(ct.c_double),
    ]
    fn.restype = ct.c_int
    if fn(0, None, None, None, None, None):
        raise RuntimeError("Cannot create Lispect Metal pipelines")
    return fn


@cache
def available():
    try:
        load()
    except (AttributeError, OSError, RuntimeError, TimeoutExpired) as exc:
        warn(f"Using CPU for finish checks: {exc}", RuntimeWarning, stacklevel=2)
        return False
    return True


def eligible(frame):
    return (
        frame.ndim == 3
        and frame.shape[2] == 4
        and frame.dtype == np.float32
        and frame.flags.c_contiguous
        and 65536 <= frame.size // 4 <= 2**28
    )


def scan(frame, saved=None, previous=None):
    """Return four fields and GPU milliseconds. Fail closed after dispatch."""
    shape = frame.shape
    check = saved is not None
    if not check and previous is not None:
        raise ValueError("Expected EXR readback")
    arrays = (frame, saved, previous if previous is not None else frame) if check else (frame,)
    if (
        len(shape) != 3
        or shape[-1] != 4
        or not 0 < frame.size // 4 <= 2**28
        or any(
            a.shape != shape
            or a.dtype != (np.float16 if check else np.float32)
            or not a.flags.c_contiguous
            for a in arrays
        )
    ):
        raise ValueError("Invalid Lispect Metal RGBA buffers")
    ptrs = [a.ctypes.data for a in arrays]
    result = (ct.c_uint64 * 4)()
    gpu = ct.c_double()
    if load()(frame.size // 4, *ptrs, *([None] * (3 - len(ptrs))), result, ct.byref(gpu)):
        raise RuntimeError("Lispect Metal finish scan failed")
    return tuple(result), gpu.value


def validate(frame):
    (outside, transparent, invalid, _), _ms = scan(frame)
    if invalid:
        raise ValueError("Unrepresentable half float")
    return outside, transparent


def verify(half, saved, previous):
    # A positive RGB sample and one changed component settle both predicates.
    # Keep lossless EXR verification even when no global scan is necessary.
    if (
        saved.shape == half.shape
        and saved.dtype == half.dtype == np.float16
        and (previous is None or (previous.shape == half.shape and previous.dtype == half.dtype))
        and np.any(half[0, :32, :3] > 0)
        and (previous is None or np.any(half[0, :32] != previous[0, :32]))
    ):
        if not np.array_equal(half.view("H"), saved.view("H")):
            raise ValueError("EXR channel verification failed")
        return False, False
    (positive, zero, different, corrupt), _ms = scan(half, saved, previous)
    if corrupt:
        raise ValueError("EXR channel verification failed")
    return not positive and bool(zero), previous is not None and not different


def save(path, frame, previous=None):
    import OpenEXR

    outside, transparent = validate(frame)
    half = frame.astype("e")
    OpenEXR.File({}, {"RGBA": half}).write(str(path))
    with OpenEXR.File(str(path)) as exr:
        saved = exr.channels()["RGBA"].pixels
        black, repeat = verify(half, saved, previous)
    return half, outside, transparent, black, repeat
