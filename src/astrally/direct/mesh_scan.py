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
        lib.quad_normals.argtypes = [ct.c_int, ct.c_int, *([ptr] * 4)]
        lib.orthogonal_hull.argtypes = [ct.c_int, *([ptr] * 6)]
        lib.mask_samples.argtypes = [ct.c_int, ct.c_int, ct.c_size_t, ptr, ptr, ct.c_double, ptr]
        lib.mask_samples.restype = None
        lib.atlas_visible.argtypes = [*dims, *([ptr] * 6)]
        lib.atlas_median.argtypes = [ct.c_int, ct.c_int, ptr, ptr]
        lib.hand_scan.argtypes = [*dims, ptr, ptr, ct.c_int, *([ptr] * 5)]
        lib.hand_edges.argtypes = [ct.c_int, ct.c_int, ptr, ptr, ct.c_int, ct.c_int, ptr]
        lib.resolve_surface.argtypes = [*dims, *([ptr] * 5)]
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


def visible_samples(xy, faces, owner, mask):
    """Return the observed texels and their source pixel rows and columns."""
    h, w = mask.shape
    n = len(faces)
    arrays = (
        (xy, (n, 2), np.float64),
        (faces, (n,), np.int64),
        (owner, (2 * h, 2 * w), np.int32),
        (mask, (h, w), np.bool_),
    )
    if (
        not 0 < n <= 65536
        or not 0 < w * h <= (2**31 - 1) // 4
        or any(
            a.shape != shape or a.dtype != dtype or not a.flags.c_contiguous or not a.flags.aligned
            for a, shape, dtype in arrays
        )
        or (lib := library()) is None
    ):
        return None
    hits = np.empty(n, np.int64)
    pixels = np.empty(n, np.int64)
    count = lib.atlas_visible(
        n,
        w,
        h,
        xy.ctypes.data,
        faces.ctypes.data,
        owner.ctypes.data,
        mask.ctypes.data,
        hits.ctypes.data,
        pixels.ctypes.data,
    )
    if count < 0:
        return None
    return hits[:count], np.divmod(pixels[:count], w)


def median(votes):
    if (
        votes.ndim != 3
        or votes.dtype != np.float32
        or not 1 <= len(votes) <= 32
        or votes.shape[2] != 3
        or votes.shape[1] > 65536
        or not votes.flags.c_contiguous
        or not votes.flags.aligned
        or (lib := library()) is None
    ):
        return None
    result = np.empty(votes.shape[1:], np.float32)
    if lib.atlas_median(len(votes), result.size, votes.ctypes.data, result.ctypes.data):
        return None
    return result


def resolve(size, owner, weights, triangles, colors):
    w, h = map(int, size)
    if (
        not 0 < min(w, h) <= max(w, h) <= 16384
        or w * h < 4096
        or owner.shape != (4 * h * w,)
        or owner.dtype != np.int32
        or not owner.flags.c_contiguous
        or not owner.flags.aligned
        or not 0 < len(triangles) < 2**31
        or (lib := library()) is None
    ):
        return None
    alpha = np.empty((h, w), np.float64)
    rgb = None
    taps = palette = output = None
    if colors is not None:
        if (
            colors.ndim != 2
            or colors.shape[1] != 3
            or colors.dtype.kind not in "iu"
            or colors.dtype.itemsize < 4
            or not colors.size
            or colors.min() < 0
            or colors.max() > 255
            or triangles.shape != (len(triangles), 3)
            or triangles.dtype.kind not in "iu"
            or weights is None
            or weights.shape != (4 * h * w, 3)
            or weights.dtype != np.float32
            or not weights.flags.c_contiguous
            or not weights.flags.aligned
        ):
            return None
        table = np.ascontiguousarray(colors[triangles], np.uint8)
        rgb = np.zeros((h, w, 3), np.uint8)
        taps, palette, output = weights.ctypes.data, table.ctypes.data, rgb.ctypes.data
    if lib.resolve_surface(
        w, h, len(triangles), owner.ctypes.data, taps, palette, alpha.ctypes.data, output
    ):
        return None
    return rgb, alpha


def orthogonal_hull(front, side, top, center, span):
    """Intersect three binary extrusions on the union of their grid planes."""
    n = front.shape[0]
    masks = (front, side, top)
    if not 2 <= n <= 4096 or any(m.shape != (n, n) for m in masks):
        raise ValueError("Expected equal square masks up to 4096 pixels")
    lib = library()
    if lib is None:
        raise RuntimeError("Orthogonal reconstruction requires Lispect, Z3 and Clang")
    planes = [np.require(m, np.float64, ["C", "A"]) for m in masks]
    # HULL_N includes padding. At most one vertex and three faces per grid point.
    vertices = np.empty((32**3, 3), np.int32)
    faces = np.empty((3 * 32**3, 4), np.int32)
    counts = np.empty(2, np.int32)
    arrays = [*planes, vertices, faces, counts]
    status = lib.orthogonal_hull(n, *(a.ctypes.data for a in arrays))
    if status < 0:
        raise RuntimeError("Lispect orthogonal hull failed")
    if not status:
        raise ValueError("Need compatible binary orthographic views with manifold, sparse cuts")
    nv, nf = counts
    points = (vertices[:nv] - n / 2) * (span / n) + center
    return dict(
        version="astrally.world-mesh/1", vertices=points.tolist(), faces=faces[:nf].tolist()
    )


def quad_normals(points, faces):
    """Smooth authored quads independently of the diagonal used for rasterization."""
    points = np.require(points, np.float64, ["C", "A"])
    faces = np.asarray(faces)
    if (
        points.ndim != 2
        or points.shape[1] != 3
        or not 3 <= len(points) < 2**31
        or faces.ndim != 2
        or faces.shape[1] != 4
        or not 0 < len(faces) < 2**30
        or faces.dtype.kind not in "iu"
        or not np.isfinite(points).all()
        or np.max(np.abs(points)) > 1e4
    ):
        raise ValueError("Expected finite bounded positions and integer quads")
    faces = np.require(faces, np.int64, ["C", "A"])
    lib = library()
    if lib is None:
        raise RuntimeError("Quad normals require Lispect, Z3 and Clang")
    triangles = np.empty((2 * len(faces), 3), np.int64)
    normals = np.zeros_like(points)
    arrays = points, faces, triangles, normals
    status = lib.quad_normals(len(points), len(faces), *(x.ctypes.data for x in arrays))
    if status < 0:
        raise RuntimeError("Lispect quad normal computation failed")
    if status:
        raise ValueError("Invalid quad vertex index")
    return points, triangles, normals
