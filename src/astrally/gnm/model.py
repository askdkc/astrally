"""GNM archive loading, with joint and UDIM decisions compiled by Lispect."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from enum import Enum
from functools import cache
from pathlib import Path

import numpy as np

from astrally.direct.host_cache import compiled_host


class Version(str, Enum):
    V3 = "3.0"
    V4 = "4.0"


class Variant(str, Enum):
    HEAD = "head"
    BODY = "body"
    OPENXR_HEAD = "openxr_head"


class RotationFrame(str, Enum):
    WORLD = "world_aligned"
    BONE = "bone_aligned"


@cache
def _rules():
    with compiled_host("gnm_model") as binary:
        lib = ct.CDLL(str(binary))
    functions = []
    for name, arity in (("parent_valid", 2), ("deformation_route", 4), ("udim_offset", 1)):
        fn = getattr(lib, f"lispect_call_{name}")
        fn.argtypes = [ct.c_int64] * arity + [ct.POINTER(ct.c_int64)]
        fn.restype = ct.c_int
        functions.append(fn)
    return functions


def _call(rule, *values):
    result = ct.c_int64()
    if rule(*(int(value) for value in values), ct.byref(result)):
        raise RuntimeError("Lispect rejected a GNM model rule invocation")
    return result.value


def _real(archive, key, shape):
    data = archive[key]
    if data.shape != shape or data.dtype.kind not in "iuf":
        raise ValueError(f"GNM {key} must have numeric shape {shape}")
    with np.errstate(over="ignore", invalid="ignore"):
        result = np.ascontiguousarray(data, dtype=np.float32)
    if not np.isfinite(result).all():
        raise ValueError(f"GNM {key} must be finite")
    return result


def _indices(archive, key, shape):
    data = archive[key]
    if (
        data.shape != shape or data.dtype.kind not in "iu"
        or (data.size and (data.min() < -(2**31) or data.max() >= 2**31))
    ):
        raise ValueError(f"GNM {key} must have int32 indices of shape {shape}")
    return np.ascontiguousarray(data, dtype=np.int32)


def _names(archive, key):
    data = archive[key]
    if data.ndim != 1 or data.dtype.kind not in "US":
        raise ValueError(f"GNM {key} must be a string vector")
    return tuple(data.astype(str).tolist())


def _enum(archive, key, choices, *, default=None):
    if key not in archive and default is not None:
        return default
    value = archive[key]
    if value.shape != () or value.dtype.kind not in "US":
        raise ValueError(f"GNM {key} must be a string scalar")
    return choices(str(value.astype(str).item()))


@dataclass(frozen=True)
class DeformationRig:
    joint_names: tuple[str, ...]
    skinning_weights: np.ndarray
    control_joint_indices: np.ndarray
    twist_driver_indices: np.ndarray
    twist_fractions: np.ndarray
    routes: np.ndarray


def _rig(archive, joints, vertices):
    prefix = "deformation_rig/"
    required = {
        prefix + name for name in (
            "joint_names", "skinning_weights", "control_joint_indices",
            "twist_driver_indices", "twist_fractions",
        )
    }
    actual = {key for key in archive if key.startswith(prefix)}
    if not actual:
        return None
    if actual != required:
        raise ValueError("Incomplete or unknown GNM deformation rig fields")
    names = _names(archive, prefix + "joint_names")
    count = len(names)
    if count < joints:
        raise ValueError("GNM deformation rig must include all control joints")
    controls = _indices(archive, prefix + "control_joint_indices", (count,))
    drivers = _indices(archive, prefix + "twist_driver_indices", (count,))
    return DeformationRig(
        names, _real(archive, prefix + "skinning_weights", (count, vertices)), controls, drivers,
        _real(archive, prefix + "twist_fractions", (count,)),
        deformation_routes(controls, drivers, joints),
    )


def deformation_routes(controls, drivers, joints):
    rule = _rules()[1]
    mappings = enumerate(zip(controls, drivers, strict=True))
    routes = np.fromiter(
        (_call(rule, row, c, d, joints) for row, (c, d) in mappings),
        dtype=np.int32, count=len(controls),
    )
    if len(routes) < joints or np.any(routes < 0):
        raise ValueError("Invalid GNM deformation joint indices")
    return routes


def _region_bits(archive, num_vertices):
    names = _names(archive, "vertex_group_names")
    groups = _real(archive, "vertex_groups", (len(names), num_vertices))
    masks = dict(zip(names, groups > 1e-4, strict=True))
    for current, legacy in (
        ("upper_teeth_and_gums", "upper_teeth"), ("lower_teeth_and_gums", "lower_teeth"),
        ("eye_interiors", "eyeball_interior"), ("eye_exteriors", "eyeball_exterior"),
    ):
        if current not in masks and legacy in masks:
            masks[current] = masks[legacy]
    bits = np.zeros(num_vertices, dtype=np.uint8)
    for bit, groups in enumerate((
        ("skin",), ("left_eye", "eye_interiors"), ("left_eye", "eye_exteriors"),
        ("right_eye", "eye_interiors"), ("right_eye", "eye_exteriors"),
        ("upper_teeth_and_gums", "lower_teeth_and_gums"), ("tongue",),
    )):
        if all(group in masks for group in groups):
            combine = np.logical_or if bit == 5 else np.logical_and
            bits[combine.reduce([masks[group] for group in groups])] |= 1 << bit
    return bits


@cache
def _udim_lookup():
    rule = _rules()[2]
    return np.array([_call(rule, mask) for mask in range(128)], dtype=np.int8)


def _topology(archive, names, corners, bits):
    faces = _indices(archive, names, (len(archive[names]), corners))
    if np.any(faces < 0) or np.any(faces >= len(bits)):
        raise ValueError(f"GNM {names} contain out-of-range vertex indices")
    uvs = _real(archive, names[:-1] + "_uvs", (*faces.shape, 2))
    offsets = _udim_lookup()[np.bitwise_and.reduce(bits[faces], axis=1)]
    if np.any(offsets < 0):
        raise ValueError(f"GNM {names} must belong to exactly one UDIM region")
    udim = uvs.copy()
    udim[..., 0] += offsets[:, None]
    return faces, udim


class Model:
    @classmethod
    def load(cls, path: Path):
        archive = np.load(path, allow_pickle=False)
        if not isinstance(archive, np.lib.npyio.NpzFile):
            raise ValueError("GNM models must be NPZ archives")
        with archive:
            return cls(archive)

    def __init__(self, archive):
        self.version = _enum(archive, "version", Version)
        self.variant = _enum(archive, "variant", Variant)
        self.rotation_frame = _enum(
            archive, "rotation_frame", RotationFrame, default=RotationFrame.WORLD,
        )
        self.num_vertices = len(archive["template_vertex_positions"])
        self.joint_names = _names(archive, "joint_names")
        self.num_joints = len(self.joint_names)
        if not self.num_joints or not self.num_vertices:
            raise ValueError("GNM requires nonempty vertices and joints")
        self.identity_dim = len(_names(archive, "identity_names"))
        self.expression_dim = len(_names(archive, "expression_names"))

        v, j = self.num_vertices, self.num_joints
        self.template_vertex_positions = _real(archive, "template_vertex_positions", (v, 3))
        self.template_joint_positions = _real(archive, "template_joint_positions", (j, 3))
        self.vertex_identity_basis = _real(
            archive, "vertex_identity_basis", (self.identity_dim, v, 3),
        )
        self.joint_identity_basis = _real(
            archive, "joint_identity_basis", (self.identity_dim, j, 3),
        )
        self.expression_basis = _real(archive, "expression_basis", (self.expression_dim, v, 3))
        self.skinning_weights = _real(archive, "skinning_weights", (j, v))
        self.joint_parent_indices = _indices(archive, "joint_parent_indices", (j,))
        rule = _rules()[0]
        if any(not _call(rule, n, parent) for n, parent in enumerate(self.joint_parent_indices)):
            raise ValueError("GNM joint parents must precede their children")

        self.pose_correctives_regressor = None
        if "pose_correctives_regressor" in archive:
            self.pose_correctives_regressor = _real(
                archive, "pose_correctives_regressor", (j * 9, v * 3),
            )
        orientation_key = "bone_aligned_template_joint_orientations"
        self.bone_aligned_template_joint_orientations = (
            _real(archive, orientation_key, (j, 3, 3)) if orientation_key in archive else None
        )
        self.deformation_rig = _rig(archive, j, v)
        if (
            self.deformation_rig is not None and np.any(self.deformation_rig.routes)
            and self.bone_aligned_template_joint_orientations is None
        ):
            raise ValueError("GNM twist helpers require template joint orientations")

        bits = _region_bits(archive, v)
        self.quads, self.quad_uvs_udim = _topology(archive, "quads", 4, bits)
        self.triangles, self.triangle_uvs_udim = _topology(archive, "triangles", 3, bits)

    def __call__(self, identity=None, expression=None, rotations=None, translation=None):
        """Evaluate the model with dense NumPy as a comparison or diagnostic."""
        from .pose import dense_frame

        shapes = (self.identity_dim,), (self.expression_dim,), (self.num_joints, 3), (3,)
        given = identity, expression, rotations, translation
        dtype = np.result_type(np.float32, *(
            np.asarray(value).dtype for value in given if value is not None
        ))
        if dtype.kind != "f":
            raise ValueError("GNM parameters must be real-valued")
        arrays = [
            np.zeros(shape, dtype) if value is None else np.asarray(value, dtype=dtype)
            for value, shape in zip(given, shapes, strict=True)
        ]
        for value, shape in zip(arrays, shapes, strict=True):
            if value.shape[-len(shape):] != shape or not np.isfinite(value).all():
                raise ValueError(f"GNM parameter must be finite with trailing shape {shape}")
        batch = np.broadcast_shapes(*(
            value.shape[:-len(shape)] for value, shape in zip(arrays, shapes, strict=True)
        ))
        if not batch:
            return dense_frame(self, *arrays)
        values = [
            np.broadcast_to(value, (*batch, *shape))
            for value, shape in zip(arrays, shapes, strict=True)
        ]
        result = np.empty((*batch, self.num_vertices, 3), dtype)
        for frame in np.ndindex(batch):
            result[frame] = dense_frame(self, *(array[frame] for array in values))
        return result
