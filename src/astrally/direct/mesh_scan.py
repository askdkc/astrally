"""Batch the two CPU rasterizers without changing their different depth rules."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("mesh_scan") as binary:
            lib = ct.CDLL(str(binary))
        dims = [ct.c_int] * 3
        ptr = ct.c_void_p
        lib.mask_samples.argtypes = [ct.c_int, ct.c_int, ct.c_size_t, ptr, ptr, ct.c_double, ptr]
        lib.mask_samples.restype = None
        lib.hand_scan.argtypes = [*dims, ptr, ptr, ct.c_int, *([ptr] * 5)]
        lib.hand_edges.argtypes = [ct.c_int, ct.c_int, ptr, ptr, ct.c_int, ct.c_int, ptr]
        lib.surface_scan.argtypes = [*dims, *([ptr] * 5)]
        return lib
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def _supported(tri, width, height, columns):
    return (
        0 < width <= 32768
        and 0 < height <= 32768
        and 64 <= len(tri) <= 2**31 - 1
        and tri.shape == (len(tri), 3, columns)
        and tri.dtype == np.float64
        and np.isfinite(tri).all()
        and np.max(np.abs(tri)) <= 1e12
    )


def hand(tri, labels, depth, ids, masks, owners, face_ids, perspective):
    h, w = depth.shape
    if any(
        plane.shape != (h, w)
        or plane.dtype != dtype
        or not plane.flags.c_contiguous
        or not plane.flags.aligned
        or not plane.flags.writeable
        for plane, dtype in ((depth, np.float64), (ids, np.uint8), (masks, np.uint8))
    ):
        return False
    if not _supported(tri, w, h, 3) or (lib := library()) is None:
        return False
    labels = np.asarray(labels)
    n = len(tri)
    if (
        labels.shape != (n,)
        or labels.dtype.kind not in "iu"
        or labels.min() < 0
        or labels.max() > 255
    ):
        return False
    if owners is not None:
        face_ids = np.asarray(face_ids)
        if (
            owners.shape != (h, w)
            or owners.dtype != np.int32
            or not owners.flags.c_contiguous
            or not owners.flags.aligned
            or not owners.flags.writeable
            or face_ids.shape != (n,)
            or face_ids.dtype.kind not in "iu"
            or face_ids.min() < -(2**31)
            or face_ids.max() >= 2**31
        ):
            return False
        face_ids = np.require(face_ids, np.int32, ["C", "A"])
    xyz = np.require(tri, requirements=["C", "A"])
    labels = np.ascontiguousarray(labels, np.uint8)
    if lib.hand_scan(
        w,
        h,
        n,
        xyz.ctypes.data,
        labels.ctypes.data,
        int(perspective),
        depth.ctypes.data,
        ids.ctypes.data,
        masks.ctypes.data,
        owners.ctypes.data if owners is not None else None,
        face_ids.ctypes.data if owners is not None else None,
    ):
        raise RuntimeError("Hand visibility scan failed")
    return True


def surface(tri, z, triangles, w, h, ownership):
    w, h = int(w), int(h)
    if not _supported(tri, w, h, 2) or (lib := library()) is None:
        return None
    xy = np.require(tri, requirements=["C", "A"])
    depths = np.require(z[triangles], np.float64, ["C", "A"])
    if depths.shape != (len(tri), 3) or not np.isfinite(depths).all():
        return None
    depth = np.full(w * h, np.inf)
    owner = np.full(w * h, -1, np.int32)
    weights = None if ownership else np.empty((w * h, 3), np.float32)
    if lib.surface_scan(
        w,
        h,
        len(tri),
        xy.ctypes.data,
        depths.ctypes.data,
        depth.ctypes.data,
        owner.ctypes.data,
        weights.ctypes.data if weights is not None else None,
    ):
        return None
    return owner, weights


def edges(outline, inner, outer_radius, inner_radius):
    h, w = outline.shape
    if (
        min(w, h) < 1
        or max(w, h) > 32768
        or w * h < 65536
        or not 0 <= inner_radius <= outer_radius <= 16
        or outline.dtype != np.bool_
        or inner.dtype != np.bool_
        or inner.shape != outline.shape
        or (lib := library()) is None
    ):
        return None
    outline = np.ascontiguousarray(outline)
    inner = np.ascontiguousarray(inner)
    ink = np.full((h, w), 255, np.uint8)
    if lib.hand_edges(
        w, h, outline.ctypes.data, inner.ctypes.data, outer_radius, inner_radius, ink.ctypes.data
    ):
        return None
    return ink


def sample(field, xy, outside):
    h, w = field.shape
    if (
        not 0 < min(h, w) <= max(h, w) <= 2**31 - 1
        or len(xy) < 4096
        or xy.shape != (len(xy), 2)
        or xy.dtype != np.float64
        or field.dtype != np.float64
        or not field.flags.c_contiguous
        or not field.flags.aligned
        or (lib := library()) is None
    ):
        return None
    xy = np.require(xy, requirements=["C", "A"])
    out = np.empty(len(xy), np.float64)
    lib.mask_samples(w, h, len(xy), field.ctypes.data, xy.ctypes.data, outside, out.ctypes.data)
    return out
