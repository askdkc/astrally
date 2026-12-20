"""Material-space fracture, native parity, and reopened Eevee geometry."""

import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from astrally.movie.project import read_json
from astrally.surface import fiber_cli, fiber_live, fiber_panel, fiber_session, fibers
from astrally.surface.fiber_live import FULL, Fabric, Response, ThreadCuts

RECIPE = Path(__file__).resolve().parents[1] / "examples/fiber/tear.json"


@pytest.fixture
def job(tmp_path):
    source = tmp_path / "pattern"
    fiber_panel.init(source, "silk_satin")
    return fiber_panel.compile_panel(source, "macro")


@pytest.mark.parametrize("edge", ["u0", "u1", "v0", "v1"])
def test_rest_mass_and_pins(job, edge):
    job["panel"]["pinned_edge"] = edge
    mass = []
    for refine in (1, 3, 6):
        job["panel"]["simulation_refine"] = refine
        f = Fabric(job)
        mass.append(f.mass_kg)
        f.step(1 / 60)
        np.testing.assert_allclose(f.xyz, f.rest, atol=1e-15)
        assert not f.damage.any()
        for _ in range(10):
            f.step(1 / 60, acceleration=(0, 0, -0.02))
        np.testing.assert_array_equal(f.xyz[f.pins], f.rest[f.pins])
        assert np.max(np.abs(f.xyz - f.rest)) > 1e-6
    np.testing.assert_allclose(mass, mass[0], rtol=1e-12)


def test_abrasion_fatigue_overload_and_reset(job):
    f = Fabric(job)
    for _ in range(3):
        f.step(1 / 60, brush_uv=(0.5, 0.5), radius_uv=0.1, abrasion_per_s=4, axis="warp")
    assert 0 < f.damage.max() < FULL and not f.damage[f.nu :].any()
    prior = f.damage.copy()
    f.step(1 / 60, grip_uv=(0.5, 0.5), offset_m=(0, 0, 0.005))
    assert (f.damage == FULL).any()
    assert (f.damage >= prior).all()
    prior = f.damage.copy()
    for _ in range(5):
        f.step(1 / 60)
        assert (f.damage >= prior).all() and f.damage.max() == FULL
    f.reset()
    assert not f.damage.any() and not f.velocity.any()
    np.testing.assert_array_equal(f.xyz, f.rest)
    f.step(1 / 60, grip_uv=(0.5, 0.5), offset_m=(0.0002, 0, 0))
    assert 0 < f.damage.max() < FULL
    fields = f.cell_fields()
    assert fields["compression"].max() > 0 and fields["strain"].max() > 0


def test_no_hidden_springs_across_split(job):
    f = Fabric(job)
    f.step(1 / 60, brush_uv=(0.5, 0.5), radius_uv=2, axis="warp", cut=True)
    a, b = f.pairs[f._gains() > 0].T
    assert len(a) and (a % f.cols == b % f.cols).all()
    fields = f.cell_fields()
    assert fields["warp"].all() and not fields["weft"].any()
    for batch in fibers.textile(job):
        sizes, ids, idx, lift = ThreadCuts(batch, fields["warp"].shape).fragments(fields)
        if batch.role == "Weft":
            np.testing.assert_array_equal(ids, batch.ids)
            np.testing.assert_array_equal(idx, np.arange(batch.uv.shape[0] * batch.uv.shape[1]))
            np.testing.assert_array_equal(lift, batch.lift_m.ravel())
        else:
            assert not len(idx) and not len(sizes)


@pytest.mark.parametrize("material", ["cotton", "denim", "silk_satin", "knit"])
def test_fibers_are_split_without_reconnecting(tmp_path, material):
    src = tmp_path / material
    fiber_panel.init(src, material)
    job = fiber_panel.compile_panel(src, "macro")
    f = Fabric(job)
    f.step(1 / 60, brush_uv=(0.5, 0.5), radius_uv=0.2, cut=True)
    fields = f.cell_fields()
    for batch in fibers.textile(job):
        cuts = ThreadCuts(batch, fields["warp"].shape)
        sizes, ids, idx, lift = cuts.fragments(fields)
        assert len(sizes) == len(ids)
        assert (sizes >= 2).all() and sizes.sum() == len(idx) == len(lift)
        assert np.isin(ids, batch.ids).all()
        if batch.role in ("Warp", "Weft", "Loops"):
            assert len(ids) > len(batch.ids)
        starts = np.r_[0, sizes.cumsum()[:-1]]
        assert (np.delete(np.diff(idx), starts[1:] - 1) == 1).all()
        np.testing.assert_array_equal(idx[starts] // batch.uv.shape[1], ids)


def test_long_stitch_cannot_jump_cut():
    a = np.ones((1, 2))
    batch = fibers.Batch("Stitch 1", np.array([[[0, 0.5], [1, 0.5]]]), a, a, a, np.array([0]))
    fields = dict(warp=np.zeros((1, 8), bool), weft=np.zeros((1, 8), bool))
    fields["warp"][0, 1] = True
    assert not len(ThreadCuts(batch, (1, 8)).fragments(fields)[2])


def test_custom_response_and_bad_inputs(job):
    session = fiber_session.Session.model_validate(dict(response={"iterations": 3}))
    assert session.response.iterations == 3
    for data in [
        dict(response={"tension": 2}),
        dict(response={"bogus": 1}),
        dict(grip=[dict(frame=1, offset_m=[0, 0, 0])]),
        dict(brushes=[dict(start=1, end=2, uv=[0, 0], radius_uv=0.1)]),
    ]:
        with pytest.raises(ValueError):
            fiber_session.Session.model_validate(data)
    f = Fabric(job, Response(iterations=3))
    for args in [
        dict(grip_uv=(0, 1)),
        dict(brush_uv=(-1, 0)),
        dict(acceleration=(0, 0, np.nan)),
        dict(cut=True),
        dict(radius_uv=0),
    ]:
        with pytest.raises(ValueError):
            f.step(1 / 60, **args)
        np.testing.assert_array_equal(f.xyz, f.rest)
        assert not f.damage.any()


@pytest.mark.skipif(
    not shutil.which(os.getenv("LISPECT") or "lispect") or not shutil.which("z3"),
    reason="needs Lispect and Z3",
)
def test_native_matches_every_frame_and_damage_boundary(job):
    session = fiber_session.Session.model_validate(read_json(RECIPE))
    a, b = Fabric(job), Fabric(job, backend="lispect")
    for inputs in fiber_live.controls(session.model_dump()):
        for f in a, b:
            f.step(1 / session.fps, **inputs)
        np.testing.assert_allclose(a.xyz, b.xyz, atol=1e-11, rtol=0)
        np.testing.assert_array_equal(a.damage, b.damage)
    assert (a.damage == FULL).any()
    for f in a, b:
        f.damage[:] = np.resize([0, 1, FULL - 1, FULL], f.count)
        f._damage(
            np.resize([1, 0, 0.000001, 0], f.count) * f.limit, 1 / 60, np.zeros(f.count, np.int64)
        )
        np.testing.assert_array_equal(f.damage[:4], [FULL, 1, FULL, FULL])


@pytest.mark.blender
def test_live_capture_reopens_and_refuses_tampering(tmp_path, job):
    path = tmp_path / "capture"
    src = tmp_path / "pattern"
    result = fiber_session.launch(src, path, RECIPE, "macro", "numpy", False, False)
    assert result["reopened"] and result["opened_cells"] > 0
    assert result["max_attachment_error_m"] < 3e-6
    assert fiber_cli.verify(path, result["receipt_sha256"], src)["verified_files"] == 5
    (path / "session.json").write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        fiber_cli.verify(path)


def test_rim_preserves_seams_and_faces():
    for seed in range(40):
        broken = np.random.default_rng(seed).random((12, 18)) < 0.28
        uv = fiber_live.rim_uv(broken)
        orig = fibers.uv_grid((13, 19), 1)
        np.testing.assert_array_equal(uv[[0, -1]], orig[[0, -1]])
        np.testing.assert_array_equal(uv[:, [0, -1]], orig[:, [0, -1]])
        a, b, c, d = uv[:-1, :-1], uv[:-1, 1:], uv[1:, 1:], uv[1:, :-1]
        for first, second in ((b - a, c - a), (c - a, d - a)):
            area = first[..., 0] * second[..., 1] - first[..., 1] * second[..., 0]
            assert (area[~broken] > 0).all()
