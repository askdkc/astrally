"""Sparse linear blend skinning, retaining every nonzero source influence."""

import ctypes as ct
import sys
from functools import cache

import numpy as np

from astrally.direct.host_cache import compiled_host


@cache
def _cpu_function():
    with compiled_host("gnm_cpu") as binary:
        skin = ct.CDLL(str(binary)).gnm_skin_cpu
    skin.argtypes = [ct.c_int, *([ct.c_void_p] * 6)]
    skin.restype = None
    return skin


@cache
def _metal_function():
    if sys.platform != "darwin":
        raise RuntimeError("GNM Metal requires macOS and Lispect")
    with compiled_host("gnm_metal") as binary:
        skin = ct.CDLL(str(binary)).gnm_skin
    skin.argtypes = [ct.c_int, ct.c_int, *([ct.c_void_p] * 8), ct.c_size_t]
    skin.restype = ct.c_int
    return skin


class Skinning:
    def __init__(self, weights, device):
        joints, vertices = weights.shape
        if not joints or not vertices or not np.isfinite(weights).all():
            raise ValueError("Expected nonempty finite GNM skinning weights")
        self.device = device
        if device == "numpy":
            self._groups = []
            for joint, row in enumerate(weights):
                indices = np.flatnonzero(row)
                if indices.size:
                    self._groups.append((joint, indices, row[indices, None]))
            return

        vertex, joint = np.nonzero(weights.T)
        counts = np.bincount(vertex, minlength=vertices)
        if device == "cpu":
            if len(vertex) > np.iinfo(np.int32).max or max(weights.shape) > np.iinfo(np.int32).max:
                raise ValueError("GNM CPU skinning exceeds supported buffer sizes")
            self._cpu = _cpu_function()
            self.mass = weights.sum(axis=0, dtype=np.float64)[:, None]
            self._buffers = (
                np.r_[0, counts.cumsum()].astype(np.int32),
                joint.astype(np.int32),
                np.ascontiguousarray(weights[joint, vertex], dtype=np.float32),
            )
            return
        if counts.max() > 8 or joints > min(vertices, 1024) or vertices > 1_000_000:
            raise ValueError(
                "GNM Metal requires at most 8 influences per vertex and supported sizes"
            )
        self._metal = _metal_function()
        slots = np.arange(len(vertex)) - np.repeat(counts.cumsum() - counts, counts)
        indices = np.zeros((2, vertices, 4), np.int32)
        packed = np.zeros_like(indices, dtype=np.float32)
        indices[slots // 4, vertex, slots % 4] = joint
        packed[slots // 4, vertex, slots % 4] = weights[joint, vertex]
        self._buffers = (*indices, *packed)

    def apply(self, vertices, affine):
        linear, offset = affine[:, :, :3], affine[:, :, 3]
        if self.device == "numpy":
            result = np.zeros_like(vertices)
            for joint, indices, weights in self._groups:
                result[indices] += weights * (vertices[indices] @ linear[joint].T + offset[joint])
            return result

        n = len(vertices)
        result = np.empty(vertices.shape, dtype=np.float32)
        if self.device == "cpu":
            buffers = (
                np.ascontiguousarray(vertices, dtype=np.float32),
                np.ascontiguousarray(affine, dtype=np.float64),
                *self._buffers,
                result,
            )
            self._cpu(n, *(item.ctypes.data for item in buffers))
            return result

        joints = len(affine)
        points = np.ones((n, 4), np.float32)
        points[:, :3] = vertices
        # The generated runtime uses grid-sized buffers. Metal matrices are column-major.
        matrices = np.zeros((n, 4, 4), np.float32)
        matrices[:joints, :, :3] = affine.transpose(0, 2, 1)
        error = ct.create_string_buffer(1024)
        buffers = (points, matrices, *self._buffers, result)
        if self._metal(n, joints, *(item.ctypes.data for item in buffers), error, len(error)):
            raise RuntimeError(f"GNM Metal: {error.value.decode(errors='replace')}")
        return result
