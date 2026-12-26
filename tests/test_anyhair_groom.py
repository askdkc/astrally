"""Static AnyHair -> groom -> existing XPBD -> portable Blender cache."""

import argparse
import json
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from astrally.movie.project import read_json, sha256
from astrally.surface import anyhair_abc, anyhair_groom, dynamics, groom_ir


def parse(*args):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers()
    groom_ir.register(commands)
    dynamics.register(commands)
    return parser.parse_args([str(x) for x in args])


@pytest.fixture
def source(tmp_path):
    # AnyHair 1.4.1 export_ue_groom_abc, 2 guides + 3 straight hairs (2 or 4 CVs).
    # Source centimetres: (100u,100v,30-12t), radius 0.005-0.004t, locks 42/7/7/42/42.
    root = (tmp_path / "anyhair").resolve()
    root.mkdir()
    abc = root / "hair.abc"
    shutil.copyfile(Path(__file__).parent / "fixtures/anyhair.abc", abc)
    obj = root / "scalp.obj"
    obj.write_text(
        "o AnyHairScalp\nv 0 0 30\nv 100 0 30\nv 0 100 30\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n"
    )
    artifacts = [
        dict(kind=k, path=str(p), format=f, sha256=sha256(p), bytes=p.stat().st_size)
        for p, k, f in [(abc, "groom", "ue-abc"), (obj, "scalp", "scalp-obj")]
    ]
    data = dict(
        schema="anyhair.manifest.v1",
        dry_run=False,
        anyhair="1.4.1",
        input_backend="standalone",
        input=dict(meters_per_unit=0.01),
        plan=dict(config=dict(groom=dict(roughness=0.28, radial_roughness=0.34))),
        artifacts=artifacts,
    )
    (root / "manifest.json").write_text(json.dumps(data))
    return parse("groom", "import-anyhair", root, tmp_path / "groom", "--points", 7)


def test_import_preserves_axes_radii_locks_and_root_maps(source):
    report = anyhair_groom.convert(source)
    assert report["visual_review"] == "pending"
    assert report["max_scalp_root_error_m"] < 1e-7
    _, p, _ = groom_ir.verified(source.out)
    np.testing.assert_array_equal(p.strand_ids, [2, 3, 4])
    np.testing.assert_array_equal(p.render_parent, [1, 0, 0])
    np.testing.assert_array_equal(p.styles, p.sim_guides)
    np.testing.assert_allclose(p.sim_guides[0, 0], [0.1, 0.3, -0.2, 0.00005])
    np.testing.assert_allclose(p.strands[0, :, 1], np.linspace(0.3, 0.18, 7))
    np.testing.assert_allclose(p.strands[0, :, 3], np.linspace(0.00005, 0.00001, 7))
    roots = np.fromfile(source.out / "roots.f32", "<f4").reshape(3, -1)
    np.testing.assert_allclose(roots[0, :3], [0.4, 0.1, 7])
    np.testing.assert_allclose(roots[0, -3:], [0, 0.5, 0.4])
    with pytest.raises(ValueError, match="new groom"):
        anyhair_groom.convert(source)


def test_corrupt_input_and_wrong_scale_are_not_published(source):
    manifest = source.source / "manifest.json"
    data = read_json(manifest)
    data["input"]["meters_per_unit"] = 1
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="root mismatch"):
        anyhair_groom.convert(source)
    abc = source.source / "hair.abc"
    abc.write_bytes(abc.read_bytes()[:-10])
    with pytest.raises(ValueError, match="mismatched"):
        anyhair_groom.convert(source)
    with pytest.raises(ValueError, match="truncated"):
        anyhair_abc.read(abc)
    assert not source.out.exists()


def test_reject_unmapped_locks_and_point_limits(source):
    guides, hair = anyhair_abc.read(source.source / "hair.abc")
    with pytest.raises(ValueError, match="budget"):
        anyhair_groom._packet(guides, hair, 129)
    orphan = replace(hair, groups=np.array([1, 42, 42]))
    with pytest.raises(ValueError, match="matching guide"):
        anyhair_groom._packet(guides, orphan, 7)


@pytest.fixture
def motion(source, tmp_path):
    anyhair_groom.convert(source)
    track = tmp_path / "track.json"
    track.write_text(
        json.dumps(dict(translation_m=[[0, 0, 0], [0.003, 0, 0]] + [[0.006, 0, 0]] * 10))
    )
    return parse(
        "motion",
        "simulate",
        source.out,
        tmp_path / "motion",
        "--device",
        "cpu",
        "--frames",
        12,
        "--wind",
        0,
        0,
        0,
        "--gravity",
        0,
        0,
        0,
        "--guides-only",
        "--head-translation",
        track,
        "--rest-strength",
        0.85,
        "--damping",
        0.15,
        "--check-collisions",
        "--sphere",
        0,
        0,
        0,
        0.05,
    )


def test_inertial_lag_and_decay_with_stationary_roots(motion):
    data = dynamics.run(motion)
    report, packet, _ = groom_ir.verified(motion.groom)
    data["path"] = str(motion.out / "guide-offsets.f32")
    offsets = groom_ir.guide_offsets(packet, report["sha256"], data)
    assert data["strand_transfer"] == "preserve-segments"
    assert not offsets[:, :, :2].any()
    assert offsets[1, 0, -1, 0] < 0
    assert offsets[3, 0, -1, 0] != offsets[2, 0, -1, 0]
    assert abs(offsets[-1, 0, -1, 0]) < abs(offsets[1, 0, -1, 0])
    assert all(row["strand_clearance"]["gap_m"] > 0 for row in data["frames"])
    assert max(row["max_guide_length_drift"] for row in data["frames"]) < 0.001


def test_length_transfer_preserves_short_hair_and_caps_long_hair(source):
    anyhair_groom.convert(source)
    _, packet, _ = groom_ir.verified(source.out)
    strands = packet.strands.copy()
    for row, scale in zip(strands, [0.1, 3, 1], strict=True):
        row[:, 1] = row[0, 1] + (row[:, 1] - row[0, 1]) * scale
    packet = replace(packet, strands=strands)
    offsets = np.zeros_like(packet.sim_guides[:, :, :3])
    offsets[:, 2:, 0] = np.linspace(0.01, 0.05, 5)
    moved = groom_ir.follow_segments(packet, slice(None), offsets)
    np.testing.assert_array_equal(moved[:, :2], strands[:, :2, :3])
    np.testing.assert_allclose(
        np.linalg.norm(np.diff(moved, axis=1), axis=2),
        np.linalg.norm(np.diff(strands[:, :, :3], axis=1), axis=2),
        atol=1e-7,
    )
    assert 0 < moved[1, -1, 0] - strands[1, -1, 0] <= 0.05


def test_child_segment_penetrates_despite_clear_endpoints_and_guides(motion):
    motion.sphere = [0.4, 0.25, -0.1, 0.004]
    with pytest.raises(ValueError, match="strand_clearance"):
        dynamics.run(motion)
    first = read_json(motion.out / "collision-failure.json")["frames"][0]
    assert first["guide_clearance"]["gap_m"] > 0
    assert first["strand_clearance"]["curve_id"] == 2
    assert first["strand_clearance"]["segment"] == 2
    assert first["strand_clearance"]["gap_m"] < -0.004
    assert not (motion.out / "motion.json").exists()
    assert not (motion.out / "guide-offsets.f32").exists()


def test_invalid_head_track_or_collision_options(motion):
    motion.head_translation.write_text('{"translation_m":[[0,0,0]]}')
    with pytest.raises(ValueError, match="per frame"):
        dynamics.run(motion)
    motion.sphere = None
    with pytest.raises(ValueError, match="requires --sphere"):
        dynamics.run(motion)
    assert not motion.out.exists()


@pytest.mark.blender
def test_reopen_animated_anyhair(motion, tmp_path):
    dynamics.run(motion)
    result = groom_ir.blender(
        parse("groom", "blender", motion.groom, tmp_path / "scene", "--motion", motion.out)
    )
    check = result["motion"]
    assert check["strands"] == 3
    assert len(check["inspected"]) == 12
    assert max(row["head_transform_error"] for row in check["inspected"]) < 1e-7
    assert not any(row["max_root_axis_error_m"] for row in check["inspected"])
