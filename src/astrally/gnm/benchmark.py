"""Matched, warm model timings and full-mesh positional differences."""

import platform
from statistics import median
from time import perf_counter

import numpy as np

from astrally.movie.project import sha256

from . import Shape

SEED = 41
TARGET_SPEEDUP = 500
MAX_VERTEX_ERROR_M = 1e-5


def _measure(reference, candidate, repeats):
    reference_ms, candidate_ms = [], []
    for repeat in range(repeats):
        order = [(reference, reference_ms), (candidate, candidate_ms)]
        for evaluate, samples in order[::(-1 if repeat % 2 else 1)]:
            start = perf_counter()
            evaluate()
            samples.append((perf_counter() - start) * 1000)
    return median(reference_ms), median(candidate_ms)


def compare(path, device, frames, repeats):
    if not 1 <= frames <= 256 or not 3 <= repeats <= 101:
        raise ValueError("GNM benchmark requires 1–256 frames and 3–101 repeats")
    digest = sha256(path)
    start = perf_counter()
    shape = Shape.load(path, device=device)
    setup_ms = 1000 * (perf_counter() - start)
    model = shape.model
    rng = np.random.default_rng(SEED)
    identity = rng.normal(0, 0.25, model.identity_dim).astype(np.float32)
    rotations = rng.normal(0, 0.15, (frames, model.num_joints, 3)).astype(np.float32)
    translations = rng.normal(0, 0.02, (frames, 3)).astype(np.float32)
    dense = rng.normal(0, 0.3, (frames, model.expression_dim)).astype(np.float32)
    sparse = np.zeros_like(dense)
    for row, values in zip(sparse, dense, strict=True):
        active = rng.choice(model.expression_dim, min(6, model.expression_dim), replace=False)
        row[active] = values[active]
    zero = np.zeros_like(dense)
    case_inputs = {
        "unposed": (zero, np.zeros_like(rotations)),
        "pose_only": (zero, rotations),
        "sparse_expression": (sparse, rotations),
        "dense_expression": (dense, rotations),
    }
    prepared = shape.prepare(identity)
    cases = {}
    for label, (expression, rotation) in case_inputs.items():
        parameters = list(zip(expression, rotation, translations, strict=True))

        def reference(parameters=parameters):
            return np.stack([model(identity, *item) for item in parameters])

        def candidate(parameters=parameters):
            return np.stack([prepared.evaluate(*item) for item in parameters])

        actual = candidate().astype(np.float64)
        baseline = reference()
        identity64 = identity.astype(np.float64)
        fp64 = np.stack([
            model(identity64, *(value.astype(np.float64) for value in item))
            for item in parameters
        ])
        if fp64.dtype != np.float64:
            raise ValueError("The dense NumPy evaluator did not preserve float64 inputs")
        baseline_rms = _rms(baseline - fp64)
        candidate_rms = _rms(actual - fp64)
        error = actual - baseline
        squared = np.einsum("...i,...i->...", error, error)
        worst_frame, worst_vertex = np.unravel_index(squared.argmax(), squared.shape)
        baseline_ms, fast_ms = _measure(reference, candidate, repeats)
        cases[label] = dict(
            dense_numpy_ms_per_frame=baseline_ms / frames, astrally_ms_per_frame=fast_ms / frames,
            speedup=baseline_ms / fast_ms, max_vertex_error_m=float(np.sqrt(squared.max())),
            rms_vertex_error_m=float(np.sqrt(squared.mean())),
            dense_numpy_rms_vs_fp64_m=baseline_rms,
            astrally_rms_vs_fp64_m=candidate_rms,
            rms_error_reduction=baseline_rms / candidate_rms if candidate_rms else None,
            worst_frame=int(worst_frame), worst_vertex=int(worst_vertex),
        )
    return dict(
        model_sha256=digest, model_version=model.version.value, variant=model.variant.value,
        baseline="astrally-dense-numpy",
        vertices=model.num_vertices, triangles=len(model.triangles), device=device,
        platform=platform.platform(), numpy=np.__version__, frames=frames, repeats=repeats,
        seed=SEED, setup_ms=setup_ms, max_allowed_vertex_error_m=MAX_VERTEX_ERROR_M,
        parity_pass=all(row["max_vertex_error_m"] <= MAX_VERTEX_ERROR_M for row in cases.values()),
        target_speedup=TARGET_SPEEDUP,
        speed_target_pass=all(row["speedup"] >= TARGET_SPEEDUP for row in cases.values()),
        cases=cases,
    )


def _rms(error):
    return float(np.sqrt(np.einsum("...i,...i->...", error, error).mean()))
