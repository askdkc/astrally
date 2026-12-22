"""Topology checks run everywhere. Device comparisons require Apple Metal."""

import os
from dataclasses import replace

import numpy as np
import pytest

from astrally.direct.coupled_metal import _schedule
from astrally.movie.project import sha256
from astrally.surface import groom_ir, hair_cloth

metal = pytest.mark.skipif(os.getenv("RUN_METAL_CONTACT") != "1", reason="Metal contact opt-in")


def fixture(guides=4, points=6):
    profile = groom_ir.normalize_profile(
        dict(guide_points=points, length_mm=130.0, diameter_mm=0.25, curl=0.25)
    )
    packet = groom_ir.generate(profile, styles=2, simulations=guides, strands=2 * guides)
    return packet, hair_cloth.cloth_data(hair_cloth.demo_panel(packet))


def test_disjoint_colours_and_no_cross_body_indices():
    a, b = np.array([0, 2]), np.array([1, 3])
    group = (a, b, np.ones(2), 0.01)
    links, ends = _schedule(([group], [group, group]), 4, np.ones(8), 0.1)
    np.testing.assert_array_equal(ends, [0, 4, 6])
    np.testing.assert_array_equal(links[:, :2], [[0, 1], [2, 3], [4, 5], [6, 7], [4, 5], [6, 7]])
    np.testing.assert_allclose(links[:, 2], 3)
    for bad in (np.array([1, 2]), np.array([-1, 3]), np.array([1, 4])):
        with pytest.raises(ValueError, match="unsafe"):
            _schedule(([(a, bad, None, 0.01)], []), 4, np.ones(8), 0.1)


@pytest.mark.parametrize(
    "options",
    [
        dict(precise=True),
        dict(friction=0.1),
        dict(backstop=object()),
        dict(attachments=object()),
        dict(projector=object()),
    ],
)
def test_unsupported_options_do_not_fall_back(options):
    with pytest.raises(ValueError, match="Lispect Metal"):
        next(hair_cloth.simulate(*fixture(), lispect_metal=True, **options))


@metal
@pytest.mark.parametrize("mode", hair_cloth.MODES)
def test_metal_matches_batched_solver_and_keeps_fixed_stations(mode):
    from astrally.surface.hair_cloth_gpu import Projector

    packet, panel = fixture()
    opts = dict(
        frames=11, substeps=2, iterations=3, mode=mode, guides_only=True, hair_accel=(0, 0, -3.5)
    )
    report = {}
    rows = list(hair_cloth.simulate(packet, panel, lispect_metal=True, report=report, **opts))
    assert report["ticks"] == 20 and report["checked_particles"] == 1440
    assert report["submissions"] == 1 and report["device"]
    with Projector() as gpu:
        ref = list(hair_cloth.simulate(packet, panel, projector=gpu, **opts))
    repeated = list(hair_cloth.simulate(packet, panel, lispect_metal=True, **opts))
    for (h, c, s), (hr, cr, _), (h2, c2, s2) in zip(rows, ref, repeated, strict=True):
        np.testing.assert_array_equal(h[:, :2], packet.sim_guides[:, :2, :3])
        np.testing.assert_array_equal(c[panel.pinned], panel.vertices[panel.pinned])
        np.testing.assert_array_equal(h, h2)
        np.testing.assert_array_equal(c, c2)
        assert s == s2
        assert np.linalg.norm(h - hr, axis=-1).max() < 2e-6
        assert np.linalg.norm(c - cr, axis=-1).max() < 2e-6
        if mode != "two-way":
            np.testing.assert_array_equal(c, panel.vertices)
    assert any(r[2]["contacts"] for r in rows) == (mode != "off")
    assert any(r[2]["cloth_correction_m"] > 0 for r in rows) == (mode == "two-way")


@metal
def test_reverse_impact_and_export(tmp_path):
    packet, panel = fixture()
    path = tmp_path / "rest.astrgroom"
    groom_ir.write_packet(path, packet)
    out = tmp_path / "take"
    hair_cloth.save_run(
        packet,
        sha256(path),
        hair_cloth.demo_panel(packet),
        out,
        frames=11,
        substeps=6,
        iterations=8,
        hair_accel=(0, 0, 0),
        cloth_accel=(0, 0, 3.5),
        lispect_metal=True,
    )
    info = hair_cloth.verify(out)
    assert info["lispect_metal"]["ticks"] == 60
    assert info["frames"][-1]["hair_max_travel_m"] > 0.003
    assert any(row["hair_correction_m"] > 0 for row in info["frames"])


@metal
def test_reject_initial_overlap_at_root():
    packet, panel = fixture()
    root = packet.sim_guides[0, 0, :3]
    shifted = panel.vertices + root - panel.vertices[panel.triangles[0]].mean(axis=0)
    with pytest.raises(RuntimeError, match="pinned hair"):
        next(
            hair_cloth.simulate(
                packet, replace(panel, vertices=shifted), frames=2, lispect_metal=True
            )
        )


@metal
def test_dense_contacts_and_substep_convergence():
    from astrally.direct.contact import native_step

    packet, panel = fixture(32, 12)
    opts = dict(frames=11, substeps=6, iterations=8, hair_accel=(0, 0, -3.5), guides_only=True)
    gpu = list(
        hair_cloth.simulate(packet, panel, lispect_metal=True, contact_order="sequential", **opts)
    )
    cpu = list(hair_cloth.simulate(packet, panel, step_factory=native_step, **opts))
    assert sum(s["contacts"] for _, _, s in gpu) > 1000
    for (h, c, _), (hr, cr, _) in zip(gpu, cpu, strict=True):
        assert np.linalg.norm(h - hr, axis=-1).max() < 5e-6
        assert np.linalg.norm(c - cr, axis=-1).max() < 5e-6


@metal
def test_dense_batches_match_existing_metal():
    from astrally.surface.hair_cloth_gpu import Projector

    packet, panel = fixture(32, 12)
    opts = dict(frames=11, substeps=6, iterations=8, hair_accel=(0, 0, -3.5), guides_only=True)
    gpu = list(hair_cloth.simulate(packet, panel, lispect_metal=True, **opts))
    with Projector() as projector:
        ref = list(hair_cloth.simulate(packet, panel, projector=projector, **opts))
    for (h, c, _), (hr, cr, _) in zip(gpu, ref, strict=True):
        assert np.linalg.norm(h - hr, axis=-1).max() < 1e-4
        assert np.linalg.norm(c - cr, axis=-1).max() < 1e-4


@metal
def test_actual_lispect_displacement_audit(tmp_path):
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    from astrally.direct import coupled_metal
    from astrally.lispect import runtime_dir

    compiler = (
        os.getenv("LISPECT")
        or shutil.which(str(Path(sys.prefix) / "bin" / "lispect"))
        or shutil.which("lispect")
    )
    env = os.environ.copy()
    if header := runtime_dir(compiler):
        env["LISPECT_RUNTIME_DIR"] = str(header)
    kernel = Path(coupled_metal.__file__).with_name("coupled_check.lisp")
    binary = tmp_path / "inspect"
    subprocess.run([compiler, "build", "--verified", kernel, "-o", binary], env=env, check=True)
    trace = np.array(
        [
            [0, -0.0, 0, 1],
            [0, 0, -1e-12, 1],
            [0.01, 0.02, 0.03, 0],
            [np.inf, 0, 0, 0],
            [0, -np.inf, 0, 1],
            [0, 0, np.nan, 0],
        ],
        np.float32,
    )
    data = tmp_path / "trace.bin"
    trace.tofile(data)
    raw = subprocess.check_output([binary, str(len(trace)), data])
    np.testing.assert_array_equal(np.frombuffer(raw, dtype=np.int32), [0, 1, 0, 2, 2, 2])
