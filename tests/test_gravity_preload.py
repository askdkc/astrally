"""A gravity-loaded groom starts at the authored shape and stays editable."""

import argparse

import numpy as np
import pytest

from astrally.surface import dynamics, groom_ir


def packet():
    x = np.linspace(0, 0.12, 16)
    xyz = np.zeros((3, 16, 3))
    xyz[:, :, 0] = x
    xyz[:, :, 1] = 0.02 * np.sin(x / 0.12 * np.pi)
    xyz[:, :, 2] = np.array([0.0, 0.02, 0.04])[:, None]
    return groom_ir.generate(groom_ir.normalize_profile({}), 3, 6, 20, xyz)


def options():
    return dict(
        count=12,
        fps=30,
        substeps=8,
        iterations=12,
        wind=(0, 0, 0),
        rest_strength=0.85,
        damping=0.15,
        sphere=(0, -0.3, 0, 0.05),
        guides_only=True,
        device="cpu",
    )


def poses(p, **kwargs):
    return np.stack([a[..., :3] for a in dynamics.frames(p, **kwargs)])


def test_preload_preserves_rest_edges_and_reduces_gravity_motion():
    p = packet()
    original = p.sim_guides.copy()
    kwargs = options()
    baseline = poses(p, **kwargs)
    report = {}
    result = poses(p, **kwargs, gravity_preload=True, report=report)
    shape = original[..., :3]

    def peak(a):
        return np.linalg.norm(a - shape, axis=-1).max(axis=(0, 2))

    assert peak(baseline).max() > 0.001
    assert peak(result).max() < peak(baseline).max()
    assert np.all(peak(result) <= peak(baseline) + 1e-7)
    np.testing.assert_array_equal(result[0], shape)
    np.testing.assert_array_equal(
        result[:, :, :2], np.broadcast_to(shape[:, :2], result[:, :, :2].shape)
    )
    np.testing.assert_array_equal(p.sim_guides, original)
    assert report["gravity_preload"]["max_rest_edge_relative_change"] < 1e-6
    assert report["gravity_preload"]["max_after_m"] < report["gravity_preload"]["max_before_m"]
    assert (
        report["gravity_preload"]["max_guide_length_drift_after"]
        <= max(0.01, report["gravity_preload"]["max_guide_length_drift_before"]) + 1e-5
    )
    windy = poses(p, **dict(kwargs, wind=(0, 0, 2)), gravity_preload=True)
    assert np.linalg.norm(windy[-1] - result[-1], axis=-1).max() > 0.0001


def test_zero_gravity_is_a_noop_and_strict_tolerance_is_enforced():
    p = packet()
    kwargs = options()
    base = poses(p, **dict(kwargs, gravity=(0, 0, 0)))
    np.testing.assert_array_equal(
        base, poses(p, **dict(kwargs, gravity=(0, 0, 0)), gravity_preload=True)
    )
    with pytest.raises(ValueError, match="preload tolerance"):
        poses(p, **kwargs, gravity_preload=True, preload_tolerance_m=1e-9)


def test_cli_exposes_explicit_authoring_choice_and_rejects_unchecked_output():
    parser = argparse.ArgumentParser()
    dynamics.register(parser.add_subparsers())
    args = parser.parse_args(
        ["motion", "simulate", "groom", "out", "--gravity-preload", "--preload-tolerance-mm", "2"]
    )
    assert args.gravity_preload and args.preload_tolerance_mm == 2


def test_cli_outputs_verified_cache_and_fails_before_publication(tmp_path):
    import json

    from astrally.movie.project import sha256

    p = packet()
    root = tmp_path / "groom"
    root.mkdir()
    source = root / "groom.astrgroom"
    groom_ir.write_packet(source, p)
    (root / "groom.json").write_text(
        json.dumps(
            dict(
                version="astrally.groom/1",
                packet=source.name,
                sha256=sha256(source),
                **groom_ir._stats(p),
            )
        )
    )
    parser = argparse.ArgumentParser()
    dynamics.register(parser.add_subparsers())

    def command(out, *extra):
        return parser.parse_args(
            [
                "motion",
                "simulate",
                str(root),
                str(out),
                "--frames",
                "12",
                "--device",
                "cpu",
                "--guides-only",
                "--gravity-preload",
                "--check-collisions",
                "--sphere",
                "0",
                "-0.3",
                "0",
                ".05",
                "--wind",
                "0",
                "0",
                "0",
                "--rest-strength",
                ".85",
                *extra,
            ]
        )

    out = tmp_path / "out"
    data = dynamics.run(command(out))
    assert data["gravity_preload"]["visual_review"] == "pending"
    assert data["strand_transfer"] == "preserve-segments"
    data["path"] = str(out / "guide-offsets.f32")
    offsets = groom_ir.guide_offsets(p, sha256(source), data)
    assert not offsets[0].any() and not offsets[:, :, :2].any()
    assert offsets[1:].any()
    bad = tmp_path / "bad"
    with pytest.raises(ValueError, match="preload tolerance"):
        dynamics.run(command(bad, "--preload-tolerance-mm", "0.000001"))
    assert not bad.exists()
    wrong = command(bad)
    wrong.check_collisions = False
    with pytest.raises(ValueError, match="requires"):
        dynamics.run(wrong)
    assert not bad.exists()


def test_metal_preloaded_motion_and_legacy_motion_use_same_contract():
    from astrally.scripts import compute

    if not compute.available():
        pytest.skip("requires Apple silicon Metal")
    p = packet()
    kwargs = options()
    kwargs["gravity_preload"] = True
    cpu_report, metal_report = {}, {}
    cpu = poses(p, **kwargs, report=cpu_report)
    native = poses(p, **dict(kwargs, device="metal"), report=metal_report)
    assert metal_report["device"] == "metal"
    # Independent optimizations may select different accepted iterations, but
    # the final motion must preserve anchors and reduce the same gravity drift.
    assert (
        metal_report["gravity_preload"]["max_after_m"]
        < metal_report["gravity_preload"]["max_before_m"]
    )
    np.testing.assert_array_equal(native[0], cpu[0])
    np.testing.assert_array_equal(native[:, :, :2], cpu[:, :, :2])
    assert metal_report["gravity_preload"]["max_rest_edge_relative_change"] < 1e-6
    np.testing.assert_allclose(
        poses(p, **dict(kwargs, gravity_preload=False, device="metal")),
        poses(p, **dict(kwargs, gravity_preload=False, device="cpu")),
        atol=1e-5,
        rtol=0,
    )
