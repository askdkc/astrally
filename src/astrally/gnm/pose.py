"""Floating-point evaluation of a checked GNM joint and deformation plan."""

import numpy as np

from .model import RotationFrame


def _rotation_matrix(vectors):
    # Rodrigues' formula with the GNM small-angle floor.
    dtype = vectors.dtype
    theta = np.sqrt(np.maximum(np.sum(vectors * vectors, axis=-1), 1e-8))
    x, y, z = (vectors / theta[..., None]).T
    skew = np.zeros((len(vectors), 3, 3), dtype)
    skew[:, 0, 1], skew[:, 0, 2], skew[:, 1, 2] = -z, y, -x
    skew[:, 1, 0], skew[:, 2, 0], skew[:, 2, 1] = z, -y, x
    theta = theta[:, None, None]
    return np.eye(3, dtype=dtype) + np.sin(theta) * skew + (1 - np.cos(theta)) * (skew @ skew)


def _twist(rotations, axes):
    h2 = 0.25 * np.sum(rotations * rotations, axis=1)
    small = h2 <= 1e-5
    half = np.sqrt(np.where(small, 1, h2))
    real = np.where(small, 1 - h2 * (0.5 - h2 / 24), np.cos(half))
    scale = np.where(
        small, 0.5 * (1 - h2 * (1 / 6 - h2 / 120)), 0.5 * np.sin(half) / half,
    )
    return 2 * np.arctan2(scale * np.sum(rotations * axes, axis=1), real)


def solve(model, joints, rotations, translation, routes=None):
    """Return world rotation blocks, posed centers and local corrective features."""
    orientations = model.bone_aligned_template_joint_orientations
    if model.rotation_frame == RotationFrame.BONE and orientations is not None:
        rotations = (orientations @ rotations[..., None])[..., 0]
    local = _rotation_matrix(rotations)
    world = np.empty_like(local)
    centers = np.empty_like(joints)
    world[0] = local[0]
    centers[0] = joints[0] + translation
    for child, parent in enumerate(model.joint_parent_indices[1:], 1):
        world[child] = world[parent] @ local[child]
        centers[child] = centers[parent] + world[parent] @ (joints[child] - joints[parent])

    rig = model.deformation_rig
    if rig is None:
        return world, centers, joints, local

    follow = rig.control_joint_indices
    world = world[follow]
    routes = rig.routes if routes is None else routes
    driven = routes > 0
    if np.any(driven):
        axes = orientations[follow[driven], :, 2].astype(rotations.dtype, copy=False)
        scale = rig.twist_fractions[driven].astype(rotations.dtype, copy=False)
        scale = scale - (routes[driven] == 1)
        angles = scale * _twist(rotations[rig.twist_driver_indices[driven]], axes)
        world[driven] = world[driven] @ _rotation_matrix(axes * angles[:, None])
    return world, centers[follow], joints[follow], local


def correctives(model, local):
    features = (local - np.eye(3, dtype=local.dtype)).reshape(-1)
    deltas = features @ model.pose_correctives_regressor
    return deltas.reshape(model.num_vertices, 3)


def dense_frame(model, identity, expression, rotations, translation):
    """Dense reference without compacted bases, sparse skinning or prepared frames."""
    def basis(coefficients, rows):
        return np.tensordot(coefficients, rows, axes=1)

    vertices = model.template_vertex_positions + basis(identity, model.vertex_identity_basis)
    vertices += basis(expression, model.expression_basis)
    joints = model.template_joint_positions + basis(identity, model.joint_identity_basis)
    world, posed, bind, local = solve(model, joints, rotations, translation)
    if model.pose_correctives_regressor is not None:
        vertices += correctives(model, local)
    rig = model.deformation_rig
    weights = model.skinning_weights if rig is None else rig.skinning_weights
    shifted = vertices[None, ...] - bind[:, None, :]
    moved = shifted @ world.transpose(0, 2, 1) + posed[:, None, :]
    return np.einsum("jv,jvc->vc", weights, moved)
