"""Reusable Google GNM Shape evaluator for Astrally."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .model import Model, deformation_routes
from .pose import correctives, solve
from .skinning import Skinning

PARAMETERS = ("identity", "expression", "rotations", "translation")
DEVICES = ("cpu", "metal", "numpy")


def _parameter(value, shape, name):
    if value is None:
        return np.zeros(shape, np.float32)
    array = np.asarray(value)
    if array.dtype.kind not in "iuf":
        raise ValueError(f"{name} must be numeric")
    with np.errstate(over="ignore", invalid="ignore"):
        array = np.asarray(array, dtype=np.float32)
    if array.shape[-len(shape):] != shape or not np.isfinite(array).all():
        raise ValueError(f"{name} must be finite with trailing shape {shape}")
    return array


def _blend(coefficients, basis):
    active = np.flatnonzero(coefficients)
    if len(active) == 0:
        return 0.0
    # A few active sliders should read only their own rows. Use BLAS for dense input.
    if len(active) <= 8:
        return sum(coefficients[index] * basis[index] for index in active)
    return (coefficients @ basis.reshape(len(basis), -1)).reshape(basis.shape[1:])


class _ExpressionBasis:
    """Group components that affect exactly the same vertices and discard zero blocks."""

    def __init__(self, basis):
        support = np.any(basis != 0, axis=2)
        if np.count_nonzero(support) * 2 > support.size:
            self._dense = basis
            self._blocks = ()
            return
        groups = {}
        for index, row in enumerate(np.packbits(support, axis=1)):
            groups.setdefault(row.tobytes(), []).append(index)
            if len(groups) > 16:
                self._dense = basis
                self._blocks = ()
                return
        self._dense = None
        self._blocks = []
        for mask in sorted(groups):
            coefficients = np.asarray(groups[mask])
            vertices = np.flatnonzero(support[coefficients[0]])
            if len(vertices):
                block = basis[coefficients[:, None], vertices]
                self._blocks.append((coefficients, vertices, block))

    def apply(self, base, expression):
        vertices = base.copy()
        if not expression.any():
            return vertices
        if self._dense is not None:
            vertices += _blend(expression, self._dense)
            return vertices
        for coefficients, indices, basis in self._blocks:
            active = expression[coefficients]
            if active.any():
                vertices[indices] += _blend(active, basis)
        return vertices


class Shape:
    """Load once and optionally pin an identity for successive expressions and poses.

    Keep the model data immutable for the lifetime of this evaluator.
    Leading parameter axes broadcast. Coordinates and angles use the source model's
    space and rotation frame.
    """

    def __init__(self, model, *, device="cpu"):
        if device not in DEVICES:
            raise ValueError(f"Unknown GNM device: {device}")
        self.model = model
        self.device = device
        self.rig = model.deformation_rig
        self._routes = getattr(self.rig, "routes", None)
        if self.rig is not None and self._routes is None:
            self._routes = deformation_routes(
                self.rig.control_joint_indices, self.rig.twist_driver_indices, model.num_joints,
            )
        weights = model.skinning_weights if self.rig is None else self.rig.skinning_weights
        self.skin = Skinning(weights, device)
        self._expressions = _ExpressionBasis(model.expression_basis)

    @classmethod
    def load(cls, path: Path, *, device="cpu"):
        return cls(Model.load(path), device=device)

    def prepare(self, identity=None):
        identity = _parameter(identity, (self.model.identity_dim,), "identity")
        if identity.ndim != 1:
            raise ValueError("Prepare expects one shared identity vector")
        model = self.model
        base = model.template_vertex_positions + _blend(identity, model.vertex_identity_basis)
        joints = model.template_joint_positions + _blend(identity, model.joint_identity_basis)
        return PreparedShape(self, base, joints)

    def evaluate(self, identity=None, expression=None, rotations=None, translation=None):
        identity = _parameter(identity, (self.model.identity_dim,), "identity")
        if identity.ndim == 1:
            return self.prepare(identity).evaluate(expression, rotations, translation)
        expression, rotations, translation = self._motion(expression, rotations, translation)
        batch = np.broadcast_shapes(
            identity.shape[:-1], expression.shape[:-1], rotations.shape[:-2], translation.shape[:-1]
        )
        identity = np.broadcast_to(identity, (*batch, self.model.identity_dim))
        expression, rotations, translation = self._broadcast(
            batch, expression, rotations, translation
        )
        result = np.empty((*batch, self.model.num_vertices, 3), np.float32)
        for frame in np.ndindex(batch):
            result[frame] = self.prepare(identity[frame])._frame(
                expression[frame], rotations[frame], translation[frame]
            )
        return result

    def _motion(self, expression, rotations, translation):
        return (
            _parameter(expression, (self.model.expression_dim,), "expression"),
            _parameter(rotations, (self.model.num_joints, 3), "rotations"),
            _parameter(translation, (3,), "translation"),
        )

    def _broadcast(self, batch, expression, rotations, translation):
        return (
            np.broadcast_to(expression, (*batch, self.model.expression_dim)),
            np.broadcast_to(rotations, (*batch, self.model.num_joints, 3)),
            np.broadcast_to(translation, (*batch, 3)),
        )


class PreparedShape:
    """A bind mesh and joint centers for one identity, reused across frames."""

    def __init__(self, shape, base, joints):
        self._shape = shape
        self._base = base
        self._joints = joints

    def evaluate(self, expression=None, rotations=None, translation=None):
        shape = self._shape
        expression, rotations, translation = shape._motion(expression, rotations, translation)
        batch = np.broadcast_shapes(
            expression.shape[:-1], rotations.shape[:-2], translation.shape[:-1]
        )
        if not batch:
            return self._frame(expression, rotations, translation)
        expression, rotations, translation = shape._broadcast(
            batch, expression, rotations, translation
        )
        result = np.empty((*batch, shape.model.num_vertices, 3), np.float32)
        for frame in np.ndindex(batch):
            result[frame] = self._frame(expression[frame], rotations[frame], translation[frame])
        return result

    def _frame(self, expression, rotations, translation):
        shape = self._shape
        model = shape.model
        vertices = shape._expressions.apply(self._base, expression)
        if shape.device == "cpu" and not rotations.any():
            vertices += translation
            vertices *= shape.skin.mass
            result = vertices
        else:
            world, posed, bind, local = solve(
                model, self._joints, rotations, translation, shape._routes,
            )
            if model.pose_correctives_regressor is not None:
                vertices += correctives(model, local)
            dtype = np.float64 if shape.device == "cpu" else np.float32
            affine = np.empty((len(world), 3, 4), dtype)
            affine[:, :, :3] = world
            affine[:, :, 3] = posed - (affine[:, :, :3] @ bind[..., None])[..., 0]
            result = shape.skin.apply(vertices, affine)
        if not np.isfinite(result).all():
            raise ValueError("GNM parameters produced non-finite vertices")
        return result
