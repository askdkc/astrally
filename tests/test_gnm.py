"""GNM skinning parity, including the Body preview's extra joint influences."""

import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from astrally.gnm import Shape, _ExpressionBasis
from astrally.gnm.cli import _export, _parameters
from astrally.gnm.skinning import Skinning


def _skin_inputs():
    rng = np.random.default_rng(171)
    vertices = rng.normal(0, 1, (23, 3)).astype(np.float32)
    affine = rng.normal(0, 1, (9, 3, 4)).astype(np.float32)
    weights = rng.random((9, len(vertices)), dtype=np.float32)
    weights[weights < 0.5] = 0
    weights[:, 0] = 0
    weights[:, 1] = 0
    weights[1:9, 1] = 0.125
    homogeneous = np.c_[vertices, np.ones(len(vertices), dtype=np.float32)]
    expected = np.einsum("jv,jab,vb->va", weights, affine, homogeneous, dtype=np.float64)
    return vertices, affine, weights, expected


@pytest.mark.parametrize("device", ["numpy", "cpu", "metal"])
def test_sparse_skinning_retains_all_influences(device):
    if device == "metal" and not os.getenv("ASTRALLY_TEST_LISPECT_METAL"):
        pytest.skip("Requires access to Apple Metal and the Lispect toolchain")
    vertices, affine, weights, expected = _skin_inputs()
    actual = Skinning(weights, device).apply(vertices, affine)
    np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6)
    if device == "cpu":
        np.testing.assert_array_equal(actual, expected.astype(np.float32))


def test_expression_compaction_preserves_overlapping_support():
    rng = np.random.default_rng(31)
    components = rng.standard_normal((30, 64, 3), dtype=np.float32)
    components[:12, 12:] = 0
    components[12:27, :9] = 0
    components[12:27, 20:] = 0
    components[27:] = 0
    evaluator = _ExpressionBasis(components)
    base = rng.standard_normal((64, 3), dtype=np.float32)
    values = rng.standard_normal(30, dtype=np.float32)
    expected = base + np.einsum("e,evc->vc", values, components)
    np.testing.assert_allclose(evaluator.apply(base, values), expected, atol=2e-6, rtol=1e-6)
    np.testing.assert_array_equal(evaluator.apply(base, np.zeros_like(values)), base)


@pytest.fixture
def tiny_archive(tmp_path):
    if not shutil.which(os.environ.get("LISPECT", "lispect")):
        pytest.skip("Requires the Lispect toolchain")
    points = np.array([[1, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0]], np.float32)
    arrays = dict(
        version="4.0", variant="body",
        template_vertex_positions=points, template_joint_positions=np.zeros((2, 3)),
        joint_names=("root", "driver"), identity_names=("scale",), expression_names=("raise",),
        joint_parent_indices=[-1, 0], vertex_identity_basis=np.zeros((1, 4, 3)),
        joint_identity_basis=np.zeros((1, 2, 3)), expression_basis=np.zeros((1, 4, 3)),
        skinning_weights=np.array([[1] * 4, [0] * 4]),
        quads=[[0, 1, 2, 3]], triangles=[[0, 1, 2], [0, 2, 3]],
        quad_uvs=np.zeros((1, 4, 2)), triangle_uvs=np.zeros((2, 3, 2)),
        vertex_group_names=["tongue"], vertex_groups=np.ones((1, 4)),
        bone_aligned_template_joint_orientations=np.stack([np.eye(3)] * 2),
    )
    arrays.update({
        "deformation_rig/joint_names": ("root", "driver", "helper"),
        "deformation_rig/control_joint_indices": [0, 1, 0],
        "deformation_rig/twist_driver_indices": [-1, -1, 1],
        "deformation_rig/twist_fractions": [0, 0, 0.5],
        "deformation_rig/skinning_weights": np.array([[0] * 4, [0] * 4, [1] * 4]),
    })
    path = tmp_path / "compact.npz"
    return path, arrays


def test_checked_archive_twist_and_udim(tiny_archive):
    path, arrays = tiny_archive
    np.savez(path, **arrays)
    evaluator = Shape.load(path, device="numpy")
    result = evaluator.evaluate(rotations=[[0, 0, 0], [0, 0, np.pi / 2]], translation=[0, 0, 1])
    np.testing.assert_allclose(result[0], [2**-0.5, 2**-0.5, 1], atol=1e-6)
    np.testing.assert_array_equal(evaluator.model.quad_uvs_udim[0], [[6, 0]] * 4)
    np.testing.assert_array_equal(evaluator.model.triangle_uvs_udim[0], [[6, 0]] * 3)


def test_lispect_cpu_evaluates_bases_and_pose(tiny_archive, monkeypatch):
    from astrally.gnm import pose

    path, arrays = tiny_archive
    arrays["vertex_identity_basis"][0, 0, 0] = 2
    arrays["expression_basis"][0, 0, 1] = 1
    np.savez(path, **arrays)

    def fail(*args, **kwargs):
        pytest.fail("CPU evaluation called the independent NumPy pose reference")

    monkeypatch.setattr(pose, "solve", fail)
    actor = Shape.load(path, device="cpu").prepare([1])
    posed = actor.evaluate(
        expression=[1], rotations=[[0, 0, 0], [0, 0, np.pi / 2]], translation=[0, 0, 1],
    )
    np.testing.assert_allclose(posed[0], [np.sqrt(2), 2 * np.sqrt(2), 1], atol=1e-6)
    neutral = actor.evaluate(expression=[1], translation=[0, 0, 1])
    np.testing.assert_array_equal(neutral[0], [3, 1, 1])


@pytest.mark.parametrize(("field", "value", "error"), [
    ("joint_parent_indices", [-1, 1], "joint parents"),
    ("deformation_rig/twist_driver_indices", [-1, -1, 2], "deformation joint indices"),
    ("triangles", [[0, 1, 4], [0, 2, 3]], "out-of-range vertex"),
    ("vertex_groups", np.zeros((1, 4)), "exactly one UDIM region"),
])
def test_bad_archive_cannot_enter_evaluation(tiny_archive, field, value, error):
    path, arrays = tiny_archive
    arrays[field] = value
    np.savez(path, **arrays)
    with pytest.raises(ValueError, match=error):
        Shape.load(path, device="numpy")


@pytest.mark.parametrize("variant", ["head", "body"])
def test_public_v4_shape(variant, tmp_path):
    if not (directory := os.getenv("ASTRALLY_TEST_GNM_MODELS")):
        pytest.skip("ASTRALLY_TEST_GNM_MODELS must point to the official v4 weights directory")
    shape = Shape.load(Path(directory) / f"gnm_{variant}.npz")
    model = shape.model
    rng = np.random.default_rng(101)
    identity = rng.normal(0, 0.25, model.identity_dim).astype(np.float32)
    expression = rng.normal(0, 0.3, (2, 1, model.expression_dim)).astype(np.float32)
    rotation = rng.normal(0, 0.15, (1, 2, model.num_joints, 3)).astype(np.float32)
    t = np.array([0.01, -0.02, 0.03], np.float32)
    expected = np.stack([
        model(identity, e, r, t) for e in expression[:, 0] for r in rotation[0]
    ]).reshape(2, 2, model.num_vertices, 3)
    prepared = shape.prepare(identity)
    np.testing.assert_allclose(prepared.evaluate(expression, rotation, t), expected, atol=1e-6)
    np.testing.assert_allclose(
        shape.evaluate(identity, translation=t), model(identity, None, None, t), atol=1e-6
    )
    np.testing.assert_allclose(shape.evaluate(
        np.broadcast_to(identity, (2, 1, model.identity_dim)), expression, rotation, t
    ), expected, atol=1e-6)
    with pytest.raises(ValueError, match="rotations"):
        prepared.evaluate(rotations=np.full((model.num_joints, 3), np.nan))
    params = tmp_path / "params.npz"
    np.savez(params, identity=identity, rotations=rotation[0, 0])
    mesh = shape.evaluate(**_parameters(params))
    output = tmp_path / "shape.npz"
    _export(output, mesh, model)
    with np.load(output, allow_pickle=False) as archive:
        np.testing.assert_array_equal(archive["vertices"], mesh)
        np.testing.assert_array_equal(archive["quads"], model.quads)
        np.testing.assert_array_equal(archive["quad_uvs_udim"], model.quad_uvs_udim)
    with pytest.raises(FileExistsError):
        _export(output, mesh, model)
    obj = tmp_path / "shape.obj"
    _export(obj, mesh, model)
    lines = obj.read_text().splitlines()
    assert len(lines) == model.num_vertices + 5 * len(model.quads)
    first_face = " ".join(
        f"{vertex + 1}/{corner + 1}" for corner, vertex in enumerate(model.quads[0])
    )
    assert lines[-len(model.quads)] == f"f {first_face}"
