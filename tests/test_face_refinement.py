"""Reference fitting and saved-artifact checks."""

import os
import shutil

import numpy as np
import pytest

from astrally.face.gate import inventory, prove
from astrally.face.refinement import validate_views
from astrally.face.uniform import locks, tailored_layers


def test_reference_roles_are_disjoint():
    refs = {
        key: dict(sha256=key, role="fit")
        for key in ("front", "left", "left34", "right", "right34", "back34")
    }
    with pytest.raises(ValueError):
        validate_views(refs)
    refs.update({key: dict(sha256=key, role="review") for key in ("close", "speaking")})
    validate_views(refs)
    refs["speaking"]["sha256"] = "front"
    with pytest.raises(ValueError):
        validate_views(refs)


def test_tailored_assembly():
    from astrally.face.gate import DATA

    with np.load(DATA / "female.npz") as mesh:
        parts = tailored_layers(dict(female=mesh["xyz"]))
    for name in (
        "neck",
        "shirt",
        "vest",
        "stand",
        "collar_l",
        "collar_r",
        "welt",
        "placket",
        "tab_l",
        "tab_r",
        "button_3",
        "stud_l",
        "stud_r",
        "underfold",
    ):
        cloud = parts[name]
        assert np.isfinite(cloud).all()
        assert cloud.shape[1] == 25 and len(cloud) > 100
        assert np.all(np.linalg.norm(cloud[:, 3:12], axis=1) > 0)
    assert parts["collar_l"][:, 0].min() > 0 > parts["collar_r"][:, 0].max()
    assert parts["welt"][:, 0].min() > 0
    with np.load(DATA / "bob.npz") as mesh:
        hair = locks(mesh["xyz"] * 0.1)
        assert np.isfinite(hair).all() and np.ptp(hair[:, 0]) > 0.08


@pytest.mark.skipif(not shutil.which("lispect"), reason="requires Lispect")
def test_proof_rejects_missing_screen_contribution_and_profile_regression():
    assets = inventory()
    components = {
        k: dict(points=4, pixels=50, opaque=2)
        for k in ("bob", "female", "locks", "shirt", "vest", "collar_l", "collar_r")
    }
    comparisons = {
        k: (12000, 10000) for k in ("front", "left", "right", "left34", "right34", "back34")
    }
    assert prove(True, assets, components, comparisons=comparisons)["result"]["ok"]
    with pytest.raises(ValueError, match="rejected"):
        prove(True, assets, components, comparisons=comparisons | {"left": (12000, 13000)})
    components["collar_l"]["pixels"] = 0
    with pytest.raises(ValueError, match="rejected"):
        prove(True, assets, components, comparisons=comparisons)


@pytest.mark.skipif(not os.getenv("ASTRALLY_TEST_ACTOR_METAL"), reason="requires Metal access")
def test_metal_compositor_adjoint():
    from astrally.face.gaussians import Raster
    from astrally.face.metal import MetalViews
    from astrally.face.multiview import View

    rng = np.random.default_rng(40)
    model = rng.normal(size=(96, 25)).astype("f") * 0.01
    model[:, :2] *= 9
    model[:, 2] += 1
    model[:, 13:16] += 0.45
    target = rng.random((64, 80, 4), dtype=np.float32)
    v = View(
        "check",
        target,
        np.array([[160, 0, 39], [0, 160, 31], [0, 0, 1]]),
        np.eye(3),
        np.zeros(3),
        "",
    )
    cpu = Raster()
    gpu = MetalViews(cpu)
    a, _, gradient, _ = cpu.render(model, v, True)
    b, metal = gpu.render(model, v, True)
    assert np.max(abs(a - b)) < 0.0001
    assert np.linalg.norm(gradient - metal) / np.linalg.norm(gradient) < 0.0001


def test_upper_lid_activation_is_3d_and_does_not_change_neutral():
    from astrally.face.refinement import lids

    cloud, controls = lids(20018)
    assert cloud.shape == (884, 25)
    rest = cloud.copy()
    for key, lid in controls.items():
        a, b = lid["range"]
        side = cloud[a - 20018 : b - 20018]
        assert len(side) == len(lid["travel"])
        assert (side[:, 0] > 0).all() if key == "eyeBlinkLeft" else (side[:, 0] < 0).all()
        closed = side.copy()
        closed[:, 1] -= lid["travel"]
        closed[:, 2] += lid["depth"]
        assert (closed[:, 2] > side[:, 2]).all()
        assert np.min(closed[:, 1]) < 0.020
    assert np.array_equal(cloud, rest)
