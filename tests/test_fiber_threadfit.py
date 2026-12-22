"""Live ThreadFit coupling. Use the same pinned checkout as test_threadfit."""

import os
import runpy
import shutil
from pathlib import Path

import numpy as np
import pytest

from astrally.movie.project import read_json
from astrally.surface import fiber_cli, fiber_live, fiber_panel, fiber_session, fiber_threadfit
from astrally.surface.fiber_live import FULL, Fabric, Response

UPSTREAM = os.environ.get("ASTRALLY_TEST_THREADFIT_SOURCE")
ACTUAL = pytest.mark.skipif(not UPSTREAM, reason="requires pinned ThreadFit")
NATIVE = pytest.mark.skipif(
    not shutil.which(os.environ.get("LISPECT") or "lispect") or not shutil.which("z3"),
    reason="requires Lispect and Z3",
)
EXAMPLE = Path(__file__).resolve().parents[1] / "examples/fiber/impact.py"


@pytest.fixture
def impact(tmp_path):
    root = tmp_path / "impact"
    runpy.run_path(str(EXAMPLE))["generate"](root)
    return root


def fabric(root, backend="numpy"):
    job = fiber_panel.compile_panel(root / "cotton")
    return Fabric(job, Response(**read_json(root / "impact.json")["response"]), backend)


def contact(f, path, frames=40):
    f.contact = fiber_threadfit.Contact(f, path, Path(UPSTREAM), frames, 0.0003, 0.006)
    return f.contact


def change(impact, **kwargs):
    with np.load(impact / "impact.npz") as shot:
        data = dict(shot)
    data.update(kwargs)
    path = impact / "edit.npz"
    np.savez(path, **data)
    return path


def test_reject_bad_grid_time_or_direction(impact):
    f = fabric(impact)
    with np.load(impact / "impact.npz") as shot:
        tri = shot["outer_tri"].copy()
        tri[0] = tri[1]
        for key, value in (
            ("outer_xyz", shot["outer_xyz"] + 0.1),
            ("outer_tri", tri),
            ("escape_xyz", shot["escape_xyz"] * 0.5),
        ):
            with pytest.raises(ValueError):
                fiber_threadfit.read_binding(change(impact, **{key: value}), f, 40, 0.001, 0.01)
    with pytest.raises(ValueError, match="sample"):
        fiber_threadfit.read_binding(impact / "impact.npz", f, 39, 0.001, 0.01)
    with pytest.raises(ValueError, match="upstream"):
        fiber_session.launch(
            impact / "cotton",
            impact / "no_output",
            impact / "impact.json",
            "mid",
            "numpy",
            False,
            False,
            contact=impact / "impact.npz",
        )
    assert not (impact / "no_output").exists()


@ACTUAL
@NATIVE
def test_native_impact_without_brush_has_same_fractures_every_frame(impact):
    a, b = (fabric(impact, k) for k in ("numpy", "lispect"))
    for f in (a, b):
        contact(f, impact / "impact.npz")
    for step in range(40):
        for f in (a, b):
            f.step(1 / 60)
            assert f.contact.last["residual_m"] <= 2e-6
            assert f.contact.frame == step + 1
            fields = f.cell_fields()
            np.testing.assert_array_equal(
                f.contact.keep, ~(fields["warp"] | fields["weft"]).ravel()
            )
            np.testing.assert_array_equal(f.xyz[f.pins], f.rest[f.pins])
        np.testing.assert_allclose(a.xyz, b.xyz, atol=1e-11, rtol=0)
        np.testing.assert_array_equal(a.damage, b.damage)
        assert a.contact.last == b.contact.last
        if step == 19:
            assert a.contact.rebuilds == 1 and a.contact.last["moved"] > 0
            assert a.damage.max() < FULL
        if step == 20:
            assert a.contact.last["contact_breaks"] > 0 and a.contact.last["solves"] >= 2
            assert a.contact.rebuilds == 2
    assert a.damage.max() == FULL
    for f in (a, b):
        f.reset()
        f.step(1 / 60)
        assert f.contact.frame == 1 and f.contact.keep.all() and not f.damage.any()
        f.contact.close()


@ACTUAL
def test_opening_removes_contact_and_complete_cut_is_empty(impact):
    f = fabric(impact)
    with np.load(impact / "impact.npz") as s:
        path = change(
            impact,
            frame_ids=[87],
            inner_xyz=s["inner_xyz"][20:21],
            outer_xyz=s["outer_xyz"][:1],
            escape_xyz=s["escape_xyz"][:1],
        )
    c = contact(f, path)
    f.step(1 / 60, brush_uv=(0.5, 0.5), radius_uv=0.18, cut=True)
    assert 0 < c.last["active_triangles"] < len(c.cells) * 2
    assert c.last["moved"] == 0 and c.frame == 87
    np.testing.assert_allclose(f.xyz, f.rest, atol=1e-14)
    f.step(1 / 60, brush_uv=(0.5, 0.5), radius_uv=2, cut=True)
    assert c.last["active_triangles"] == 0 and c.handle is None
    f.step(1 / 60)
    assert c.frame == 87 and not c.keep.any()
    c.close()


@ACTUAL
def test_failed_projection_does_not_commit_damage_or_advance_time(impact):
    f = fabric(impact)
    c = contact(f, change(impact, mobility=np.zeros(f.pins.size)))
    for _ in range(40):
        before = (f.xyz.copy(), f.damage.copy(), f.velocity.copy(), f.steps, c.frame)
        try:
            f.step(1 / 60, brush_uv=(0.1, 0.1), radius_uv=0.2, abrasion_per_s=0.3)
        except ValueError as exc:
            assert "unresolved" in str(exc)
            np.testing.assert_array_equal(f.xyz, before[0])
            np.testing.assert_array_equal(f.damage, before[1])
            np.testing.assert_array_equal(f.velocity, before[2])
            assert (f.steps, c.frame) == before[3:]
            assert c.handle is None
            return
    pytest.fail("locked penetration incorrectly accepted")


@ACTUAL
@NATIVE
def test_retry_does_not_double_charge_ambient_wear(impact):
    f = fabric(impact, "lispect")
    c = contact(f, impact / "impact.npz")
    for _ in range(20):
        f.step(1 / 60)
    k = 0
    assert f.damage[k] == 0
    f.step(1 / 60, brush_uv=f.edge_uv[k], radius_uv=0.001, abrasion_per_s=1.5)
    assert c.last["solves"] >= 2
    assert f.damage[k] == 25000
    c.close()


@ACTUAL
@pytest.mark.blender
def test_reopen_live_threadfit_and_check_source(impact):
    out = impact / "take"
    result = fiber_session.launch(
        impact / "cotton",
        out,
        impact / "impact.json",
        "macro",
        "numpy",
        False,
        False,
        contact=impact / "impact.npz",
        upstream=Path(UPSTREAM),
        gap=0.0003,
        search=0.006,
    )
    assert result["threadfit"]["contact_breaks"] > 0
    assert result["threadfit"]["worst_residual_m"] <= 2e-6
    assert fiber_cli.verify(out, result["receipt_sha256"], impact / "cotton")["verified_files"] == 6
    (out / "contact.npz").write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        fiber_cli.verify(out)


def test_severed_components_do_not_stretch_yarn_over_missing_faces(impact):
    from astrally.surface import fibers

    f = fabric(impact)
    assert not f.split_cells().any()
    u, _ = f._split(f.damage)
    u[:-1, 6] = FULL
    assert not f.split_cells().any()
    u[-1, 6] = FULL
    split = f.split_cells()
    assert split[:, 6].all() and split.sum() == f.rows - 1
    fields = f.cell_fields()
    fields["split"] = split
    for batch in fibers.textile(fiber_panel.compile_panel(impact / "cotton", "macro")):
        cuts = fiber_live.ThreadCuts(batch, split.shape)
        sizes, _, indices, _ = cuts.fragments(fields)
        spans = indices[np.delete(np.arange(len(indices)), sizes.cumsum() - 1)]
        seg = spans - spans // batch.uv.shape[1]
        assert not np.isin(cuts.segments[split.ravel()[cuts.cells]], seg).any()


@ACTUAL
def test_manual_contact_offset_is_absolute_and_resettable(impact):
    f = fabric(impact)
    c = contact(f, impact / "impact.npz")
    f.step(1 / 60, inner_offset_m=(0, 0, 0.001))
    assert c.last["moved"] > 0
    f.step(1 / 60, inner_offset_m=(0, 0, 0.001))
    np.testing.assert_allclose(c.inner[:, 2], c.shot["inner_xyz"][1, :, 2] + 0.001)
    f.reset()
    np.testing.assert_array_equal(c.inner, c.shot["inner_xyz"][0])
    c.close()
