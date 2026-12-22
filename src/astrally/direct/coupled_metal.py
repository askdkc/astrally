"""Single-submission PBD for the bounded, fixed-pin hair-cloth study."""

import ctypes as ct
from functools import cache
from itertools import zip_longest
from pathlib import Path

import numpy as np

from .host_cache import compiled_host


@cache
def _library():
    with compiled_host("coupled_metal") as binary:
        run = ct.CDLL(str(binary)).coupled_run
    floats = np.ctypeslib.ndpointer(np.float32, flags="C_CONTIGUOUS")
    ints = np.ctypeslib.ndpointer(np.int32, flags="C_CONTIGUOUS")
    run.argtypes = [
        ct.c_char_p,
        ints,
        floats,
        floats,
        ints,
        floats,
        ints,
        ints,
        floats,
        floats,
        floats,
        ct.POINTER(ct.c_double),
        ct.c_char_p,
        ct.c_size_t,
    ]
    run.restype = ct.c_int
    return run, Path(__file__).with_suffix(".metal").read_bytes()


def _schedule(groups, nh, mass, dt):
    # Interleave independent colours from the two bodies without changing
    # the order in which either body visits a shared endpoint.
    blocks, ends = [], [0]
    for pair in zip_longest(*groups):
        for group, offset, size in zip(pair, (0, nh), (nh, len(mass) - nh), strict=True):
            if group is None:
                continue
            a, b, _, alpha = group
            ids = np.concatenate((a, b))
            if (
                ids.dtype.kind not in "iu"
                or ids.min() < 0
                or ids.max() >= size
                or np.unique(ids).size != len(ids)
            ):
                raise ValueError("unsafe coupled distance colour")
            i, j = a + offset, b + offset
            divisor = mass[i] + mass[j] + alpha / dt**2
            blocks.append(np.column_stack((i, j, divisor, np.zeros(len(i)))))
        ends.append(ends[-1] + sum(len(g[0]) for g in pair if g is not None))
    links = np.ascontiguousarray(np.vstack(blocks), dtype=np.float32)
    if not np.isfinite(links).all() or np.any(links[:, 2] <= 0):
        raise ValueError("invalid coupled link")
    return links, np.asarray(ends, np.int32)


def prepare(
    h,
    c,
    wh,
    wc,
    triangles,
    anchors,
    groups,
    dt,
    iterations,
    mode,
    hair_accel,
    cloth_accel,
    frames,
    substeps,
    contact_order,
):
    nh, nc = len(h), len(c)
    n, ticks = nh + nc, (frames - 1) * substeps
    if (
        not 1 <= nh <= 512
        or not 3 <= nc <= 512
        or not 1 <= ticks <= 472
        or triangles.ndim != 2
        or triangles.shape[1] != 3
        or not 1 <= len(triangles) <= 900
        or triangles.dtype.kind not in "iu"
        or triangles.min() < 0
        or triangles.max() >= nc
        or wh.shape != (nh,)
        or wc.shape != (nc,)
        or h.shape != (nh, 3)
        or c.shape != (nc, 3)
    ):
        raise ValueError("invalid coupled topology")
    masses = np.concatenate((wh, wc))
    mass = masses.astype(np.float32)
    if np.any((mass == 0) != (masses == 0)):
        raise ValueError("inverse mass underflows on Metal")
    pins = (mass == 0).astype(np.int32)
    rest = np.vstack((h, c))
    base = np.ascontiguousarray(np.column_stack((rest - rest[0], mass)), dtype=np.float32)
    # Reject collapsed rest geometry before creating native buffers.
    a, b, d = base[nh:, :3][triangles].transpose(1, 0, 2)
    if np.any(np.linalg.norm(np.cross(b - a, d - a), axis=-1) <= 1e-11):
        raise ValueError("collapsed Metal contact face")
    drive = np.empty_like(base)
    drive[:nh, :3] = np.asarray(hair_accel) * dt**2
    drive[nh:, :3] = np.asarray(cloth_accel) * dt**2
    drive[:nh, 3], drive[nh:, 3] = 0.87, 0.90
    samples = np.array([(idx[0], idx[-1], r, 0) for idx, _, r in anchors], np.float32)
    if (
        samples.ndim != 2
        or not 1 <= len(samples) <= 1024
        or np.any(samples[:, 2] <= 0)
        or not np.isfinite(samples).all()
        or (samples[:, :2] < 0).any()
        or (samples[:, :2] >= nh).any()
        or (mass < 0).any()
        or not np.isfinite(base).all()
        or not np.isfinite(drive).all()
    ):
        raise ValueError("invalid coupled particles")
    faces = np.zeros((len(triangles), 4), np.int32)
    faces[:, :3] = triangles + nh
    links, ends = _schedule(groups, nh, mass, dt)
    transfer = {"off": 0, "hair-only": 1, "two-way": 2}[mode]
    args = np.array(
        [
            n,
            nh,
            len(faces),
            len(samples),
            len(ends) - 1,
            iterations,
            transfer,
            ticks,
            contact_order == "sequential",
        ],
        np.int32,
    )
    return args, rest, base, drive, pins, links, ends, faces, samples


def run_batch(prepared, substeps, report, *, indexed=False):
    """One dispatch per phase for equally sized, independent systems."""
    actors = len(prepared)
    args = prepared[0][0]
    n, nh, _, _, colours, _, _, ticks, sequential = map(int, args)
    if not 1 <= actors <= 64 or n * ticks * actors > 4194304 or ticks % substeps:
        raise ValueError("invalid coupled batch size")
    if any(
        not np.array_equal(item[0], args) or len(item[5]) != len(prepared[0][5])
        for item in prepared[1:]
    ):
        raise ValueError("incompatible coupled batch")
    args = np.append(args, np.int32(actors))
    if indexed and sequential:
        args[8] = 2
    rest, base, drive, pins, links, ends, faces, samples = (
        np.stack(values) if actors > 1 else values[0][None]
        for values in list(zip(*prepared, strict=True))[1:]
    )
    trace = np.empty((ticks, actors, n, 4), np.float32)
    stats = np.empty((ticks, actors, 4), np.float32)
    gpu = ct.c_double()
    msg = ct.create_string_buffer(4096)
    run, shader = _library()
    if run(
        shader,
        args,
        base,
        drive,
        pins,
        links,
        ends,
        faces,
        samples,
        trace,
        stats,
        ct.byref(gpu),
        msg,
        len(msg),
    ):
        raise RuntimeError(msg.value.decode(errors="replace"))
    if not np.isfinite(stats).all() or (stats < 0).any():
        raise ValueError("invalid coupled contact statistics")
    if np.any(trace[:, pins != 0, :3]) or not np.isfinite(trace).all():
        raise ValueError("invalid audited coupled displacement")
    if report is not None:
        report.update(
            device=msg.value.decode(),
            gpu_ms=gpu.value,
            ticks=ticks,
            checked_particles=n * ticks * actors,
            actors=actors,
            submissions=1,
            colours=colours,
            contact_order="sequential" if sequential else "batched",
        )
    poses = rest + trace[substeps - 1 :: substeps, :, :, :3]
    metrics = stats.reshape(ticks // substeps, substeps, actors, 4).sum(axis=1, dtype=float)
    return [(poses[:, i, :nh], poses[:, i, nh:], metrics[:, i]) for i in range(actors)]


def solve(
    h,
    c,
    wh,
    wc,
    triangles,
    anchors,
    groups,
    dt,
    iterations,
    mode,
    hair_accel,
    cloth_accel,
    frames,
    substeps,
    report,
    contact_order,
):
    plan = prepare(
        h,
        c,
        wh,
        wc,
        triangles,
        anchors,
        groups,
        dt,
        iterations,
        mode,
        hair_accel,
        cloth_accel,
        frames,
        substeps,
        contact_order,
    )
    return run_batch([plan], substeps, report)[0]
