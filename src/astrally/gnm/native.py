"""Buffer marshaling for the CPU library generated from Astrally's Lispect source."""

import ctypes as ct
from functools import cache

import numpy as np

from astrally.direct.host_cache import compiled_host

from .model import RotationFrame


@cache
def _library():
    with compiled_host("gnm_cpu") as binary:
        lib = ct.CDLL(str(binary))
    functions = {
        "pose": (3, 14), "add_basis": (2, 4), "mass": (1, 3),
        "translate": (1, 3), "skin": (1, 6),
    }
    for name, (counts, buffers) in functions.items():
        fn = getattr(lib, f"gnm_cpu_{name}")
        fn.argtypes = [ct.c_int64] * counts + [ct.c_void_p] * buffers
        fn.restype = None
    return lib


def _call(name, counts, *buffers):
    function = getattr(_library(), f"gnm_cpu_{name}")
    function(*counts, *(item.ctypes.data for item in buffers))


def add_basis(out, coefficients, basis):
    """Accumulate contiguous float32 basis rows into a writable vector array."""
    _call("add_basis", (out.size, len(coefficients)),
          np.ascontiguousarray(coefficients, dtype=np.float32),
          np.ascontiguousarray(basis, dtype=np.float32), out, np.empty(out.size, np.float64))


def skin(positions, affine, starts, joints, weights, out):
    _call("skin", (len(out),), positions, affine, starts, joints, weights, out)


def weight_mass(starts, weights):
    mass = np.empty(len(starts) - 1, dtype=np.float64)
    _call("mass", (len(mass),), starts, weights, mass)
    return mass


def translate(vertices, translation, mass):
    _call("translate", (len(vertices),),
          np.ascontiguousarray(translation, dtype=np.float32), mass, vertices)


class Pose:
    """Checked joint topology pinned once, with scratch buffers owned by each call."""

    def __init__(self, model, routes):
        self.controls = model.num_joints
        self.parents = np.array(model.joint_parent_indices, dtype=np.int32)
        if (
            not self.controls or self.parents.shape != (self.controls,)
            or self.parents[0] not in (-1, 0)
            or np.any(self.parents[1:] < 0)
            or np.any(self.parents[1:] >= np.arange(1, self.controls))
        ):
            raise ValueError("GNM joint parents must precede their children")
        rig = model.deformation_rig
        if rig is None:
            self.follows = np.arange(self.controls, dtype=np.int32)
            self.drivers = np.full(self.controls, -1, dtype=np.int32)
            self.routes = np.zeros(self.controls, dtype=np.int32)
            self.fractions = np.zeros(self.controls, dtype=np.float64)
        else:
            self.follows = np.array(rig.control_joint_indices, dtype=np.int32)
            self.drivers = np.array(rig.twist_driver_indices, dtype=np.int32)
            self.routes = np.array(routes, dtype=np.int32)
            self.fractions = np.array(rig.twist_fractions, dtype=np.float64)
        self.deformation = len(self.follows)
        if (
            self.drivers.shape != (self.deformation,) or self.routes.shape != (self.deformation,)
            or self.fractions.shape != (self.deformation,)
            or np.any((self.follows < 0) | (self.follows >= self.controls))
            or np.any((self.routes < 0) | (self.routes > 2))
            or np.any((self.routes > 0) & ((self.drivers < 0) | (self.drivers >= self.controls)))
        ):
            raise ValueError("Invalid GNM deformation joint indices")
        orientations = model.bone_aligned_template_joint_orientations
        self.bone_aligned = int(
            model.rotation_frame == RotationFrame.BONE and orientations is not None
        )
        if orientations is None and self.routes.any():
            raise ValueError("GNM twist helpers require template joint orientations")
        self.orientations = (
            np.empty((0,), dtype=np.float64) if orientations is None
            else np.array(orientations, dtype=np.float64, order="C")
        )
        if orientations is not None and self.orientations.shape != (self.controls, 3, 3):
            raise ValueError("Invalid GNM template joint orientations")

    def affine(self, joints, rotations, translation):
        count = self.controls
        affine = np.empty((self.deformation, 3, 4), np.float64)
        features = np.empty(count * 9, np.float64)
        _call(
            "pose", (count, self.deformation, self.bone_aligned),
            np.ascontiguousarray(joints, dtype=np.float64),
            np.ascontiguousarray(rotations, dtype=np.float64),
            np.ascontiguousarray(translation, dtype=np.float64),
            self.orientations, self.parents, self.follows, self.drivers, self.routes,
            self.fractions,
            np.empty((count, 3), np.float64), np.empty((count, 3, 3), np.float64),
            np.empty((count, 3), np.float64), features, affine,
        )
        return affine, features
