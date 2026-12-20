"""Swept contact rejection and forward kinematics for reference motion."""

import ctypes as ct
from functools import cache
from subprocess import TimeoutExpired

import numpy as np

from .host_cache import compiled_host


@cache
def library():
    try:
        with compiled_host("motion_scan") as binary:
            lib = ct.CDLL(str(binary))
        ptr = ct.c_void_p
        lib.swept_candidates.argtypes = [ct.c_int, *([ptr] * 4), ct.c_double, ct.c_int, ptr]
        lib.pose_globals.argtypes = [ct.c_int, *([ptr] * 5)]
        d = ct.c_double
        lib.guide_project.argtypes = [
            ct.c_int,
            ptr,
            ptr,
            ptr,
            d,
            d,
            ptr,
            ct.c_int,
            ptr,
            d,
            d,
            ct.c_int,
        ]
        lib.pose_keys.argtypes = [ct.c_int, *([ptr] * 4)]
        return lib
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def survivors(p, q, cloth, old, tri, found, thickness, *, precise=False):
    lib = library()
    if lib is None:
        return found
    found = list(found)
    if not 0 < len(found) <= 900:
        return found
    faces = tri[found]
    if (
        faces.shape != (len(found), 3)
        or faces.dtype.kind not in "iu"
        or cloth.shape != old.shape
        or cloth.ndim != 2
        or cloth.shape[1] != 3
        or p.shape != (3,)
        or q.shape != (3,)
        or any(x.dtype != np.float64 for x in (p, q, cloth, old))
    ):
        return found
    buffers = [np.require(x, requirements=["C", "A"]) for x in (p, q, cloth[faces], old[faces])]
    keep = np.empty(len(found), np.uint8)
    if lib.swept_candidates(
        len(found), *(x.ctypes.data for x in buffers), thickness, precise, keep.ctypes.data
    ):
        return found
    return [k for k, ok in zip(found, keep, strict=True) if ok]


@cache
def _compatible():
    # The BLAS dot product's reduction order varies by platform. Avoid any
    # change in normalized key values on incompatible NumPy installations.
    a, b = np.random.default_rng(81).normal(size=(2, 128, 4))
    for u, v in ((a, b), (a, a)):
        x, y, z, w = (u * v).T
        if not np.array_equal([p[:3] @ q[:3] for p, q in zip(u, v, strict=True)], x + y + z):
            return False
        if not np.array_equal([p @ q for p, q in zip(u, v, strict=True)], (x + z) + (y + w)):
            return False
    return True


def _parents(joints):
    return np.array([j.parent for j in joints], np.int32)


def globals_at(joints, root, proposed):
    n = len(joints)
    if not 1 <= n <= 1024 or not _compatible() or (lib := library()) is None:
        return None
    parents = _parents(joints)
    pose = np.array([[*j.translation, *j.rotation] for j in joints], np.float64)
    if pose.shape != (n, 7):
        return None
    absolute = np.zeros(n, np.uint8)
    if root is not None:
        pose[0, :3] = root
    if proposed:
        for i, q in proposed.items():
            if 0 <= i < n:
                pose[i, 3:] = q
                absolute[i] = 1
    points = np.empty((n, 3))
    rot = np.empty((n, 4))
    if lib.pose_globals(
        n,
        parents.ctypes.data,
        pose.ctypes.data,
        absolute.ctypes.data,
        points.ctypes.data,
        rot.ctypes.data,
    ):
        return None
    return points, rot


def local_keys(joints, rot, previous):
    n = len(joints)
    if not 1 <= n <= 1024 or not _compatible() or (lib := library()) is None:
        return None
    for value in (rot, previous):
        if value is not None and (
            value.shape != (n, 4)
            or value.dtype != np.float64
            or not value.flags.c_contiguous
            or not value.flags.aligned
        ):
            return None
    parents = _parents(joints)
    keys = np.empty((n, 4))
    if lib.pose_keys(
        n,
        parents.ctypes.data,
        rot.ctypes.data,
        previous.ctypes.data if previous is not None else None,
        keys.ctypes.data,
    ):
        return None
    return keys


@cache
def _complex_rounding():
    # In each cancellation only the inexact product can leave a residual.
    # CPython builds may contract either lane, or neither.
    x = 0.1
    y = -(x * x)
    first = (complex(x, y) * complex(x, -1)).real
    second = (complex(y, x) * complex(1, -x)).real
    return int(first != 0) + 2 * int(second != 0)


def project_guide(points, curvature, lengths, bend, stretch, widths, obstacles, rotation):
    n = len(points)
    if (
        not 3 <= n <= 128
        or len(curvature) != n - 2
        or len(lengths) != n - 1
        or len(widths) != n
        or len(obstacles) > 65536
        or _complex_rounding() == 3
        or (lib := library()) is None
    ):
        return None
    pos = np.array(points, np.complex128)
    rest = np.require(curvature, np.complex128, ["C", "A"])
    length = np.require(lengths, np.float64, ["C", "A"])
    width = np.require(widths, np.float64, ["C", "A"])
    if any(a.ndim != 1 for a in (pos, rest, length, width)):
        return None
    bounds = np.array(
        [
            (a.real, a.imag, b.real, b.imag, r, max(1e-20, abs(b - a) ** 2))
            for a, b, r, _ in obstacles
        ],
        np.float64,
    )
    if lib.guide_project(
        n,
        pos.ctypes.data,
        rest.ctypes.data,
        length.ctypes.data,
        bend,
        stretch,
        width.ctypes.data,
        len(obstacles),
        bounds.ctypes.data,
        rotation.real,
        rotation.imag,
        _complex_rounding(),
    ):
        # Recompute on the original positions to preserve the diagnostic.
        return None
    return pos.tolist()
