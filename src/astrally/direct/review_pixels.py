"""Optional verified CPU kernels shared by frame, character and contour checks."""

import ctypes as ct
import math
import sys
from functools import cache
from subprocess import TimeoutExpired

import numpy as np
from PIL import Image

from .host_cache import compiled_host

# Skip toolchain startup on thumbnails and individual landmark crops.
MIN_PIXELS = 65536


@cache
def library():
    try:
        with compiled_host("review_pixels") as binary:
            lib = ct.CDLL(str(binary))
        flags = ("C_CONTIGUOUS", "ALIGNED")
        writable = (*flags, "WRITEABLE")
        plane = np.ctypeslib.ndpointer(np.uint8, ndim=2, flags=writable)
        blocks = np.ctypeslib.ndpointer(np.uint32, ndim=3, flags=writable)
        mask = np.ctypeslib.ndpointer(np.bool_, ndim=2, flags=flags)
        written_mask = np.ctypeslib.ndpointer(np.bool_, ndim=2, flags=writable)
        indices = np.ctypeslib.ndpointer(np.int64, ndim=1, flags=flags)
        distances = np.ctypeslib.ndpointer(np.int64, ndim=1, flags=writable)
        images = [ct.c_int, ct.c_int, ct.c_char_p, ct.c_char_p]
        lib.review_difference.argtypes = [ct.c_size_t, ct.c_char_p, ct.c_char_p, plane]
        lib.review_lines.argtypes = [*images, plane, plane, plane]
        lib.review_moments.argtypes = [*images, blocks]
        lib.review_distances.argtypes = [ct.c_int, ct.c_int, mask, ct.c_int, indices, distances]
        lib.review_edge_hits.argtypes = [ct.c_int, ct.c_int, mask, mask, ct.c_int, written_mask]
        lib.review_rgb16.argtypes = [
            ct.c_size_t,
            ct.c_char_p,
            ct.c_char_p,
            ct.c_void_p,
            ct.c_int,
            ct.POINTER(ct.c_uint64),
        ]
        return lib
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def difference(a, b):
    """Binary exact-difference mask and count for registered board panels."""
    n = a.width * a.height
    if a.mode != "RGBA" or b.mode != "RGBA" or a.size != b.size:
        raise ValueError("Expected registered RGBA images")
    if not MIN_PIXELS <= n <= 24_000_000 or (lib := library()) is None:
        return None
    mask = np.empty((a.height, a.width), np.uint8)
    count = lib.review_difference(n, a.tobytes(), b.tobytes(), mask)
    if count < 0:
        raise RuntimeError("Lispect RGBA comparison failed")
    result = Image.fromarray(mask)
    result.info = a.info.copy()  # Preserve ImageChops metadata in difference.png.
    return result, count


def rgba_stats(a, b):
    """Count exact RGBA differences and return the half-open changed bounds."""
    if a.mode != "RGBA" or b.mode != "RGBA" or a.size != b.size:
        raise ValueError("Expected registered RGBA images")
    if not 0 < a.width * a.height <= 25_000_000:
        raise ValueError("Invalid RGBA comparison size")
    result = difference(a, b)
    if result is not None:
        mask, count = result
        bounds = mask.getbbox()
        return count, list(bounds) if bounds else None, "lispect-cpu"
    mask = (np.asarray(a) != np.asarray(b)).any(axis=2)
    count = int(np.count_nonzero(mask))
    if not count:
        return 0, None, "numpy"
    xs = np.flatnonzero(mask.any(axis=0))
    ys = np.flatnonzero(mask.any(axis=1))
    return count, [int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1], "numpy"


class DeliveryQuality:
    """Whole-sequence RGB error against display-referred 16-bit master samples."""

    def __init__(self, width, height):
        self.lib = library()
        if self.lib is None or sys.byteorder != "little":
            raise RuntimeError("Quality measurement requires Lispect on a little-endian host")
        self.n = width * height
        if not 0 < self.n <= 2**27:
            raise ValueError("Invalid quality scan size")
        self.history = np.empty((self.n, 3), np.int32)
        self.errors = []
        self.changes = []
        self.peak = 0

    def add(self, master, decoded):
        if any(type(b) is not bytes or len(b) != self.n * 8 for b in (master, decoded)):
            raise ValueError("Expected matching RGBA64LE samples")
        sums = (ct.c_uint64 * 3)()
        if self.lib.review_rgb16(
            self.n, master, decoded, self.history.ctypes.data, not self.errors, sums
        ):
            raise RuntimeError("Lispect delivery quality scan failed")
        if self.errors:
            self.changes.append(sums[1])
        self.errors.append(sums[0])
        self.peak = max(self.peak, sums[2])

    def report(self):
        if not self.errors:
            raise ValueError("No frames measured")

        def mse(values):
            return sum(values) / (3 * self.n * len(values) * 65535**2)

        spatial = mse(self.errors)
        return dict(
            frames=len(self.errors),
            rgb_mse=spatial,
            peak_rgb_error_16bit=self.peak,
            rgb_psnr_db=-10 * math.log10(spatial) if spatial else None,
            worst_frame=self.errors.index(max(self.errors)),
            temporal_mse=mse(self.changes) if self.changes else None,
            worst_change_end=self.changes.index(max(self.changes)) + 1 if self.changes else None,
        )


def line_filters(gray, alpha):
    w, h = gray.size
    if (
        gray.mode != "L"
        or alpha.mode != "L"
        or alpha.size != gray.size
        or min(w, h) < 5
        # Three 5x5 rank filters dominate even a small engineering panel.
        or not 8192 <= w * h <= 2**31 - 1
        or (lib := library()) is None
    ):
        return None
    left, right = gray.tobytes(), alpha.tobytes()
    if len(left) != w * h or len(right) != w * h:
        return None
    tmp, paper, interior = (np.empty((h, w), np.uint8) for _ in range(3))
    if lib.review_lines(w, h, left, right, tmp, paper, interior):
        return None
    return Image.fromarray(paper), Image.fromarray(interior)


def moments(a, b):
    w, h = a.size
    if (
        a.size != b.size
        or not MIN_PIXELS <= w * h <= (2**31 - 1) // 3
        or (lib := library()) is None
    ):
        return None
    left, right = ((im if im.mode == "RGB" else im.convert("RGB")).tobytes() for im in (a, b))
    if len(left) != 3 * w * h or len(right) != 3 * w * h:
        return None
    count = ((w + 7) // 8) * ((h + 7) // 8)
    out = np.empty((count, 5, 3), np.uint32)
    if lib.review_moments(w, h, left, right, out):
        return None
    return out


def distances(target, indices):
    if (
        target.ndim != 2
        or target.dtype != np.bool_
        or target.size < MIN_PIXELS
        or max(target.shape) > 32767
        or indices.ndim != 1
        or indices.dtype != np.int64
        or indices.size > target.size
        or (lib := library()) is None
    ):
        return None
    h, w = target.shape
    mask = np.ascontiguousarray(target)
    points = np.require(indices, requirements=["C", "A"])
    out = np.empty(len(points), np.int64)
    if lib.review_distances(w, h, mask, len(points), points, out):
        return None
    return out


def edge_hits(source, target, radius_squared):
    """Mark source samples within the squared pixel radius of a target sample."""
    if (
        source.ndim != 2
        or source.shape != target.shape
        or source.dtype != np.bool_
        or target.dtype != np.bool_
        or source.size < MIN_PIXELS
        or max(source.shape) > 32767
        or not 0 <= radius_squared <= 256
        or (lib := library()) is None
    ):
        return None
    h, w = source.shape
    out = np.empty((h, w), dtype=bool)
    if lib.review_edge_hits(
        w, h, np.ascontiguousarray(source), np.ascontiguousarray(target), radius_squared, out
    ):
        raise RuntimeError("Lispect contour search failed")
    return out
