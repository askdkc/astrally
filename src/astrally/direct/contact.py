"""Fused CPU constraint sweeps for validated moving world guides."""

import ctypes as ct
from functools import lru_cache

import numpy as np

from .host_cache import compiled_host


@lru_cache(maxsize=1)
def _library():
    with compiled_host("contact") as binary:
        step = ct.CDLL(str(binary)).project_step
    arr = np.ctypeslib.ndpointer(np.float64, flags="C_CONTIGUOUS")
    indices = np.ctypeslib.ndpointer(np.int32, flags="C_CONTIGUOUS")
    step.argtypes = [
        arr,
        arr,
        arr,
        ct.c_int,
        ct.c_int,
        arr,
        indices,
        ct.c_int,
        arr,
        ct.c_int,
        ct.c_int,
        arr,
    ]
    step.restype = ct.c_int
    return step


def topology(h, c, wh, wc, stations, anchors, triangles, groups, dt):
    mass = np.concatenate((wh, wc)).astype(float)
    radius = np.array([r for _, _, r in anchors])
    faces = np.ascontiguousarray(triangles, dtype=np.int32)
    if (
        faces.ndim != 2
        or faces.shape[1] != 3
        or faces.min() < 0
        or faces.max() >= len(c)
        or len(h) % stations
        or len(radius) != 2 * len(h) - len(h) // stations
    ):
        raise ValueError("Invalid native contact topology")
    edges = []
    for offset, group in zip((0, len(h)), groups, strict=True):
        for a, b, length, alpha in group:
            i, j = a + offset, b + offset
            edges.append(np.column_stack((i, j, length, mass[i] + mass[j] + alpha / dt**2)))
    links = np.ascontiguousarray(np.vstack(edges), dtype=float)
    if links[:, :2].min() < 0 or links[:, :2].max() >= len(mass):
        raise ValueError("Invalid native distance indices")
    return mass, radius, faces, links


def native_step(h, c, wh, wc, stations, anchors, triangles, groups, dt, iterations):
    step = _library()
    mass, radius, faces, links = topology(h, c, wh, wc, stations, anchors, triangles, groups, dt)
    x = np.empty((len(mass), 3))
    prev = np.empty_like(x)

    def project(ph, pc, losses, steps=iterations):
        x[: len(h)], x[len(h) :] = h, c
        prev[: len(h)], prev[len(h) :] = ph, pc
        stats = np.zeros(4)
        result = step(
            x,
            prev,
            mass,
            len(h),
            stations,
            radius,
            faces,
            len(faces),
            links,
            len(links),
            steps,
            stats,
        )
        if result == -2:
            raise ValueError("cloth starts on a pinned hair attachment")
        if result:
            raise ValueError("Native contact broadphase footprint exceeded")
        h[:], c[:] = x[: len(h)], x[len(h) :]
        for key, value in zip(
            ("candidates", "contacts", "hair_correction_m", "cloth_correction_m"),
            stats,
            strict=True,
        ):
            losses[key] += float(value)

    return project


@lru_cache(maxsize=1)
def _cast_library():
    with compiled_host("contact") as binary:
        run = ct.CDLL(str(binary)).project_cast
    with compiled_host("hybrid_guard") as binary:
        guard = ct.CDLL(str(binary))
    floats = np.ctypeslib.ndpointer(np.float64, flags="C_CONTIGUOUS")
    ints = np.ctypeslib.ndpointer(np.int32, flags="C_CONTIGUOUS")
    run.argtypes = [
        ints,
        ct.c_double,
        floats,
        floats,
        floats,
        floats,
        ints,
        floats,
        ct.c_void_p,
        floats,
        floats,
        ints,
    ]
    run.restype = ct.c_int
    for fn, n in ((guard.lispect_call_use_metal, 6), (guard.lispect_call_accept_metal, 2)):
        fn.argtypes = [ct.c_int64] * n + [ct.POINTER(ct.c_int64)]
        fn.restype = ct.c_int
    return run, guard


def _policy(name, *args):
    guard = _cast_library()[1]
    value = ct.c_int64()
    if getattr(guard, "lispect_call_" + name)(*args, ct.byref(value)):
        raise ValueError("Lispect rejected cast decision inputs")
    return bool(value.value)


def prefer_metal(actors, particles, ticks, pairs, iterations, available):
    return _policy("use_metal", actors, particles, ticks, pairs, iterations, available)


def accept_metal(peak_m, budget_um):
    import math

    if not math.isfinite(peak_m) or not 0 <= peak_m <= 1e6:
        return False
    return _policy("accept_metal", math.ceil(peak_m * 1e9), math.floor(budget_um * 1e3))


def run_cast(batch, dt, frames, substeps, iterations, report, *, indexed=False):
    """Dispatch one native task per independent actor. Wait for the whole cast."""
    import platform

    run, guard = _cast_library()
    count = len(batch)
    nh, stations = batch[0][:2]
    rest, forces, mass, radii, faces, links = (
        np.stack(items) for items in list(zip(*batch, strict=True))[2:]
    )
    n = rest.shape[1]
    ticks = (frames - 1) * substeps
    args = np.array(
        [
            count,
            n,
            nh,
            stations,
            faces.shape[1],
            links.shape[1],
            ticks,
            substeps,
            iterations,
            indexed,
        ],
        np.int32,
    )
    poses = np.empty((count, frames - 1, n, 3))
    stats = np.zeros((count, frames - 1, 4))
    errors = np.zeros(count, np.int32)
    if run(
        args,
        dt,
        rest,
        forces,
        mass,
        radii,
        faces,
        links,
        guard.lispect_call_valid_particle,
        poses,
        stats,
        errors,
    ):
        raise ValueError("Invalid native cast dimensions")
    for i in np.flatnonzero(errors):
        reason = {
            -1: "contact broadphase footprint exceeded",
            -2: "cloth starts on a pinned hair attachment",
        }
        raise ValueError(
            f"actor {i}: "
            + reason.get(errors[i], f"Lispect particle audit failed at tick {errors[i]}")
        )
    if not np.isfinite(stats).all():
        raise ValueError("nonfinite contact correction")
    report.update(
        actors=count,
        device="C++/NEON" if platform.machine() in ("arm64", "aarch64") else "C++",
        checked_particles=count * ticks * n,
        ticks=ticks,
        contact_order="sequential",
    )
    return [(x[:, :nh], x[:, nh:], s) for x, s in zip(poses, stats, strict=True)]
