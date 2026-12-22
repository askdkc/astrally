"""Regression coverage for independent casts, routing and per-actor acceptance."""

import ctypes as ct
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from astrally.direct import contact
from astrally.surface import groom_ir, hair_cloth, hybrid

requires_lispect = pytest.mark.skipif(
    not shutil.which("z3")
    or not (
        shutil.which(os.environ.get("LISPECT", "lispect"))
        or (Path(sys.prefix) / "bin/lispect").exists()
    ),
    reason="requires Lispect and Z3",
)
metal = pytest.mark.skipif(os.getenv("RUN_METAL_CONTACT") != "1", reason="requires Apple Metal")


def actors(guides=4, points=6):
    profile = groom_ir.normalize_profile(
        dict(guide_points=points, length_mm=130.0, diameter_mm=0.25, curl=0.25)
    )
    packet = groom_ir.generate(profile, styles=2, simulations=guides, strands=guides * 2)
    panel = hair_cloth.cloth_data(hair_cloth.demo_panel(packet))
    a = hybrid.Actor("hair", packet, panel, (0, 0, -3.5))
    b = hybrid.Actor("cloth", packet, panel, (0, 0, 0), (0, 0, 3.5), 0.8)
    return [a, b]


def test_cast_rejects_bad_inputs_before_dispatch():
    a, b = actors()
    for bad in (
        [],
        [a, a],
        [replace(b, hair_accel=(0, 0, np.nan))],
        [replace(b, panel=replace(b.panel, triangles=np.array([[0, -1, 2]])))],
    ):
        with pytest.raises(ValueError):
            hybrid.solve_cast(bad)
    with pytest.raises(ValueError, match="budget"):
        hybrid.Clock(frames=61)
    with pytest.raises(ValueError, match="max_error_um"):
        hybrid.solve_cast([a], backend="metal", max_error_um=1)


@requires_lispect
def test_lispect_dispatch_and_audit():
    assert contact.prefer_metal(32, 944, 20, 775744, 3, True)
    assert not contact.prefer_metal(32, 944, 20, 775744, 3, False)
    assert not contact.prefer_metal(8, 944, 20, 775744, 3, True)
    assert not contact.prefer_metal(32, 72, 20, 3080, 3, True)
    assert not contact.prefer_metal(64, 1024, 65, 775744, 3, True)
    assert contact.accept_metal(0.0, 0.0)
    assert not contact.accept_metal(float("nan"), 5)
    audit = contact._cast_library()[1].lispect_call_valid_particle
    audit.argtypes = [ct.c_int64] * 5 + [ct.POINTER(ct.c_int64)]
    result = ct.c_int64()
    for value, pin, moved, ok in [
        (1.0, 1, 0, 1),
        (-1.0, 0, 1, 1),
        (1.0, 1, 1, 0),
        (np.nan, 0, 0, 0),
        (np.inf, 1, 0, 0),
        (-np.inf, 0, 1, 0),
    ]:
        word = int(np.float64(value).view(np.int64))
        for axis in range(3):
            xyz = [0, 0, 0]
            xyz[axis] = word
            assert audit(*xyz, pin, moved, ct.byref(result)) == 0 and result.value == ok


@requires_lispect
def test_reference_limit_replaces_only_failed_actor_including_stats():
    ref = [(np.zeros((2, 1, 3)), np.zeros((2, 1, 3)), np.zeros(4)) for _ in range(2)]
    candidates = [tuple(arr.copy() for arr in row) for row in ref]
    candidates[0][0][0, 0, 1] = 4.9e-6
    candidates[1][1][-1, 0, 2] = -5.1e-6
    checked = hybrid._compare(["a", "b"], candidates, ref, 5)
    assert checked["a"]["selected"] == "metal" and candidates[0] is not ref[0]
    assert checked["b"]["selected"] == "cpu" and candidates[1] is ref[1]


@requires_lispect
def test_native_batch_preserves_order_and_matches_existing_cpp():
    a, b = actors()
    c = replace(actors(3, 8)[0], name="other")
    cast = [a, c, b]
    clock = hybrid.Clock()
    rows, reports = hybrid.solve_cast(cast, clock)
    assert list(rows) == ["hair", "other", "cloth"]
    assert [r["actors"] for r in reports] == [2, 1]
    for actor in cast:
        h, c, _ = rows[actor.name]
        ref = list(
            hair_cloth.simulate(
                actor.packet,
                actor.panel,
                hair_accel=actor.hair_accel,
                cloth_accel=actor.cloth_accel,
                hair_inverse_mass=actor.hair_inverse_mass,
                frames=11,
                substeps=2,
                iterations=3,
                guides_only=True,
                step_factory=contact.native_step,
            )
        )
        for i, (g, v, _) in enumerate(ref[1:]):
            np.testing.assert_allclose(h[i], g.reshape(-1, 3), rtol=0, atol=1e-12)
            np.testing.assert_allclose(c[i], v, rtol=0, atol=1e-12)


@metal
def test_metal_batch_separates_geometry_forces_and_contact_scratch():
    a, b = actors()
    shift = np.array([0.375, -0.125, 0.25])
    guides = b.packet.sim_guides.astype(float)
    guides[..., :3] += shift
    b = replace(
        b,
        packet=replace(b.packet, sim_guides=guides),
        panel=replace(b.panel, vertices=b.panel.vertices + shift),
    )
    rows, reports = hybrid.solve_cast([a, b], backend="metal")
    assert len(reports) == 1 and reports[0]["submissions"] == 1
    assert reports[0]["checked_particles"] == 2880
    for actor in (a, b):
        single, _ = hybrid.solve_cast([actor], backend="metal")
        for x, y in zip(rows[actor.name], single[actor.name], strict=True):
            np.testing.assert_array_equal(x, y)


@metal
def test_concurrent_checked_cast_and_no_silent_fallback(monkeypatch):
    a, b = actors()
    c = replace(actors(3, 8)[0], name="cpu")
    monkeypatch.setattr(contact, "prefer_metal", lambda n, *_: n == 2)
    cpu, _ = hybrid.solve_cast([a, b, c], backend="cpu")
    actual, reports = hybrid.solve_cast([a, b, c], max_error_um=0)
    assert [r["backend"] for r in reports] == ["metal", "cpu"]
    for name, row in cpu.items():
        for x, y in zip(actual[name], row, strict=True):
            np.testing.assert_array_equal(x, y)

    def unavailable(*args, **kwargs):
        raise RuntimeError("No accessible Metal device")

    monkeypatch.setattr(hybrid.coupled_metal, "run_batch", unavailable)
    _, reports = hybrid.solve_cast([a, b])
    assert reports[0]["backend"] == "cpu" and "reason" in reports[0]
    with pytest.raises(RuntimeError, match="No accessible"):
        hybrid.solve_cast([a, b], backend="metal")


@metal
def test_saved_mixed_cast_against_serialized_cpu(tmp_path):
    import argparse
    import json

    from astrally.movie.project import read_json, sha256
    from tools.benchmark_hybrid import make_cast

    records = []
    for dense, count in ((False, 8), (True, 32)):
        cast = make_cast(count, dense)
        folder = tmp_path / ("dense" if dense else "light")
        folder.mkdir()
        source = folder / "groom.astrgroom"
        groom_ir.write_packet(source, cast[0].packet)
        hair_cloth.write_json(
            folder / "groom.json",
            dict(
                version="astrally.groom/1",
                packet=source.name,
                sha256=sha256(source),
                **groom_ir._stats(cast[0].packet),
            ),
        )
        panel = cast[0].panel
        hair_cloth.write_json(
            folder / "cloth.json",
            dict(
                version="astrally.contact-cloth/1",
                vertices_m=panel.vertices.tolist(),
                triangles=panel.triangles.tolist(),
                pins=panel.pinned.tolist(),
                thickness_m=panel.thickness,
                inverse_mass=0.55,
            ),
        )
        records.extend(
            dict(
                name=a.name,
                groom=folder.name,
                cloth=f"{folder.name}/cloth.json",
                hair_accel=a.hair_accel,
            )
            for a in cast
        )
    source = tmp_path / "cast.json"
    source.write_text(json.dumps(dict(version="astrally.contact-cast/1", actors=records)))
    outputs = []
    for backend, budget in (("cpu", None), ("auto", 5)):
        out = tmp_path / backend
        hybrid.run(
            argparse.Namespace(manifest=source, out=out, backend=backend, max_error_um=budget)
        )
        manifest = read_json(out / "cast.json")
        rows = {}
        for item in manifest["actors"]:
            directory = out / item["directory"]
            assert sha256(directory / "result.json") == item["result_sha256"]
            rows[item["name"]] = directory
        outputs.append(rows)
    assert [r["backend"] for r in manifest["batches"]] == ["cpu", "metal"]
    assert len(outputs[0]) == len(outputs[1]) == 40
    peaks = np.zeros(2)
    for name in outputs[0]:
        for frame in range(11):
            h, k = [
                groom_ir.read_packet(rows[name] / f"hair-{frame:03}.astrgroom")
                .sim_guides[..., :3]
                .astype(float)
                for rows in outputs
            ]
            c, e = [
                np.array(read_json(rows[name] / f"cloth-{frame:03}.json")["vertices_m"])
                for rows in outputs
            ]
            peaks = np.maximum(
                peaks, [np.linalg.norm(h - k, axis=-1).max(), np.linalg.norm(c - e, axis=-1).max()]
            )
    assert max(peaks) <= 5e-6


@requires_lispect
@pytest.mark.parametrize("offset", [0.0, 1500.0])
def test_indexed_reference_matches_dense_on_moving_permuted_faces(offset):
    # Exercise the final partial block, changing triangle order and the
    # unbounded-coordinate fallback, with forces on both bodies.
    source = actors(7, 8)[1]
    rng = np.random.default_rng(671)
    cast = []
    for i in range(9):
        panel = source.panel
        guides = source.packet.sim_guides.copy()
        guides[..., 0] += offset
        panel = replace(
            panel,
            triangles=rng.permutation(panel.triangles),
            vertices=panel.vertices + [offset, 0.0, 0.0],
        )
        cast.append(
            replace(
                source,
                name=str(i),
                packet=replace(source.packet, sim_guides=guides),
                panel=panel,
                hair_accel=(0.4, -0.1, -2.7 - i * 0.05),
                cloth_accel=(-0.1, 0.0, 1.3),
            )
        )
    full, _ = hybrid.solve_cast(cast, backend="cpu")
    sparse, _ = hybrid.solve_cast(cast, max_error_um=5)
    calls = old = 0
    for name, (h, c, s) in sparse.items():
        a, b, t = full[name]
        np.testing.assert_array_equal(a, h)
        np.testing.assert_array_equal(b, c)
        np.testing.assert_array_equal(s[:, 1:], t[:, 1:])
        calls += s[:, 0].sum()
        old += t[:, 0].sum()
    assert calls > 0
    if offset:
        assert calls == old
    else:
        assert calls < old


@requires_lispect
def test_checked_session_reuses_only_unchanged_inputs(monkeypatch):
    a, b = actors()
    session = hybrid.CheckedSession()
    first, _ = session.solve([a, b])
    good = first[a.name][0].copy()
    first[a.name][0][:] = 123

    def fail(*args, **kwargs):
        raise AssertionError("unchanged actors were recomputed")

    with monkeypatch.context() as m:
        m.setattr(hybrid, "solve_cast", fail)
        second, info = session.solve([b, a])
        assert list(second) == [b.name, a.name]
        np.testing.assert_array_equal(second[a.name][0], good)
        assert not info["solved"]
    broken = replace(b, hair_accel=(0, 0, np.nan))
    with pytest.raises(ValueError):
        session.solve([a, broken])
    assert session.solve([a, b])[1]["solved"] == []
    other = replace(b, packet=replace(b.packet, sim_guides=b.packet.sim_guides.copy()))
    other.packet.sim_guides[0, -1, 0] += 1e-6
    assert session.solve([a, other])[1]["solved"] == [b.name]
    assert len(session.solve([a, other], max_error_um=0)[1]["solved"]) == 2
    assert len(session.solve([a, other], hybrid.Clock(fps=60), max_error_um=0)[1]["solved"]) == 2


@requires_lispect
def test_rounded_packet_can_exceed_in_memory_limit():
    # Two adjacent binary32 numbers around 64 m differ by more than 5 µm.
    ref = [(np.array([[[64.0 + 3.0e-6, 0.0, 0.0]]]), np.zeros((1, 1, 3)), np.zeros(4))]
    trial = [(np.array([[[64.0 + 4.0e-6, 0.0, 0.0]]]), np.zeros((1, 1, 3)), np.zeros(4))]
    check = hybrid._compare(["far"], trial, ref, 5)["far"]
    assert check["hair_max_m"] < 5e-6 < check["stored_hair_max_m"]
    assert check["selected"] == "cpu" and trial[0] is ref[0]


@metal
def test_indexed_cast_preserves_coordinates_and_impulses():
    from tools.benchmark_hybrid import make_cast

    cast = make_cast(8, False) + make_cast(32, True)
    ref, full = hybrid.solve_cast(cast, max_error_um=5, full_reference=True)
    actual, fast = hybrid.solve_cast(cast, max_error_um=5)
    for key in ("cpu_face_tests", "metal_face_tests"):
        assert 0 < fast[1][key] < full[1][key]
    for name, (h, c, s) in actual.items():
        a, b, t = ref[name]
        np.testing.assert_array_equal(a, h)
        np.testing.assert_array_equal(b, c)
        np.testing.assert_array_equal(s[:, 1:], t[:, 1:])
