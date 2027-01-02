"""Batch bridge for the Lispect crop kernels. No silent backend substitution."""

import ctypes as ct
from functools import cache
from pathlib import Path

import numpy as np

from astrally.direct.host_cache import compiled_host
from astrally.movie.project import sha256

KERNEL = Path(__file__).with_name("crop.lisp")
BRIDGE = Path(__file__).with_name("crop_buffers.lisp")
ONE = 1 << 20


@cache
def library():
    with compiled_host("crop") as binary:
        lib = ct.CDLL(str(binary))
    lib.crop_resample.argtypes = [ct.c_int] * 5 + [ct.c_void_p] * 4
    lib.crop_spans.argtypes = [ct.c_int] * 3 + [ct.c_size_t] + [ct.c_void_p] * 3
    lib.crop_over.argtypes = [ct.c_size_t] + [ct.c_void_p] * 4
    return lib


def backend():
    library()
    return dict(
        name="lispect", verified=True, source_sha256=sha256(KERNEL), bridge_sha256=sha256(BRIDGE)
    )


def _call(fn, *args):
    if fn(*(a.ctypes.data if isinstance(a, np.ndarray) else a for a in args)):
        raise RuntimeError("Lispect crop kernel rejected its input")


def _fixed(values):
    if not np.isfinite(values).all():
        raise ValueError("Nonfinite channel")
    return np.ascontiguousarray(np.rint(values.clip(0, 1) * ONE), dtype=np.int32)


def spans(size, samples, x, y):
    w, h = size
    if (
        not 0 < w <= 16384
        or not 0 < h <= 16384
        or samples not in (1, 2, 4, 8, 16)
        or x.ndim != 1
        or x.shape != y.shape
        or len(x) % 2
    ):
        raise ValueError("Invalid span grid")
    packed = np.ascontiguousarray(np.rint(x * ONE), dtype=np.int64)
    rows = np.ascontiguousarray(y[::2] // samples, dtype=np.int64)
    result = np.zeros((h, w), np.int32)
    _call(library().crop_spans, w, h, samples, rows.size, rows, packed, result)
    return result.astype("f") / (samples * ONE)


@cache
def weights():
    d = np.arange(-3, 5) - np.arange(4096)[:, None] / 4096
    taps = np.sinc(d) * np.sinc(d / 4)
    table = np.rint(ONE * taps / taps.sum(1, keepdims=True)).astype(np.int32)
    table[:, 3] += ONE - table.sum(1)
    if np.abs(table).sum(1).max() >= 2 * ONE:
        raise ValueError("Unbounded filter coefficients")
    return table


def resample(data, matrix, size):
    if len(size) != 2 or not all(type(v) is int and 0 < v <= 16384 for v in size):
        raise ValueError("Invalid destination dimensions")
    if np.shape(matrix) != (2, 3):
        raise ValueError("Expected a 2x3 transform")
    h, w, c = data.shape
    if not (0 < w <= 32768 and 0 < h <= 32768 and c in (3, 4)):
        raise ValueError("Expected a three or four channel crop source up to 32768 px")
    inverse = np.linalg.inv(np.vstack((matrix, [0.0, 0.0, 1.0])))[:2]
    # Prove the host conversion to Q32.32 and both affine accumulations fit.
    limits = np.abs(inverse) @ np.array([size[0], size[1], 1])
    if not np.isfinite(limits).all() or limits.max() >= 2**30:
        raise ValueError("Crop transform exceeds the signed coordinate range")
    coeff = np.ascontiguousarray(np.rint(inverse * 2**32), dtype=np.int64)
    output = np.empty((size[1], size[0], c), np.int32)
    _call(library().crop_resample, w, h, c, *size, _fixed(data), coeff, weights(), output)
    return output.astype("f") / ONE


def composite(foreground, alpha, back):
    if foreground.shape != back.shape or foreground.shape != (*alpha.shape, 3) or alpha.ndim != 2:
        raise ValueError("Inconsistent compositing buffers")
    output = np.empty(foreground.shape, dtype=np.int32)
    _call(library().crop_over, alpha.size, _fixed(foreground), _fixed(alpha), _fixed(back), output)
    return output.astype("f") / ONE
