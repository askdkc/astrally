"""Evidence integrity, occlusion, fault injection and import compatibility."""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest
from PIL import Image

from astrally.hand import ANGLES, DIGITS, LABELS, names
from astrally.hand.cli import register, review
from astrally.hand.geometry import containment, joint_rotation, topology, validate_profile
from astrally.hand.projection import draw_visible, raster, surface_lines, visibility
from astrally.hand.proof import verify
from astrally.movie.project import read_json, sha256

LISPECT = os.getenv("LISPECT") or shutil.which("lispect")


def parse(*argv):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers())
    return parser.parse_args(["hand", *map(str, argv)])


@pytest.mark.parametrize(
    "mode", ["anatomy", "pose", "collision", "occlusion", "multiview", "lineart", "review"]
)
def test_preflight(tmp_path, mode):
    src = tmp_path / "rig.blend"
    src.touch()
    out = tmp_path / "bad"
    with pytest.raises(ValueError, match="ascending"):
        review(parse(mode, src, out, "--frames", 4, 3))
    assert not out.exists()


def test_stale_handoff(tmp_path):
    (tmp_path / "character.blend").touch()
    (tmp_path / "receipt.json").write_text(
        json.dumps(dict(version="astrally.humanoit-handoff/1", blend_sha256="stale"))
    )
    with pytest.raises(ValueError, match="receipt"):
        review(parse("review", tmp_path, tmp_path / "bad"))


def test_closed_and_open_surfaces():
    v = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    bones = {"index_01_r": dict(head=[0.1, 0.1, 0.1], tail=[0.1, 0.1, 1.1], deform=True)}

    def check(faces):
        return containment(v, faces, bones, lambda _: 0.003, topology(v, faces))

    result = check(f)
    assert result["bone_containment_review"] == "flagged"
    assert result["samples"][0]["location"] == "inside"
    assert result["samples"][-1]["location"] == "outside"
    for bad in (f[1:], np.vstack((f[:-1], f[-1, ::-1])), np.vstack((f, f[0]))):
        assert check(bad)["bone_containment_review"] == "pending"
    bones["index_01_r"]["deform"] = False
    assert check(f)["bone_containment_review"] == "pending"


def test_calibrated_axis():
    t = math.radians(20)
    q = np.array([math.cos(t), math.sin(t), 0, 0], dtype=np.float32)
    rule = dict(axis=[1, 0, 0], min=0, max=40, off_axis_max=0)
    assert joint_rotation(q, None)["status"] == "uncalibrated"
    assert joint_rotation(-q, rule)["status"] == "within_profile"
    row = joint_rotation(q, dict(rule, axis=[0, 0, 1]))
    assert row["off_axis_deg"] == pytest.approx(40)
    assert row["status"] == "flagged"
    for bad in ([0, 0, 0], [0, 0, float("inf")], [1, 2]):
        with pytest.raises(ValueError):
            validate_profile({"b": dict(rule, axis=bad)}, {"b"})


def test_occlusion_and_surface_ownership():
    # A screen just 0.3 mm closer must still completely cover the index.
    v = np.array([[0.0, 0, 0.45], [12, 0, 0.45], [0, 12, 0.45]])
    f = np.array([[0, 1, 2], [3, 4, 5]])
    owners = np.full((12, 12), -1)
    z, ids, masks = raster(np.vstack((v, v - [0, 0, 0.0003])), f, [3, 7], 12, owners, [0, -1])
    results = visibility(ids, masks, [*LABELS, "screen"])
    assert results["index"]["fraction"] == 0
    assert results["index"]["blocked_by"] == {"screen": results["index"]["projected"]}
    assert results["thumb"]["fraction"] is None
    marks = dict(
        topology_sha256="same",
        lines=[dict(kind="nail", side="r", points=[[0, [0.6, 0.2, 0.2]], [0, [0.2, 0.6, 0.2]]])],
    )
    lines = surface_lines(marks, v, f[:1], "same", dict(side="r"))
    with pytest.raises(ValueError, match="topology"):
        surface_lines(marks, v, f[:1], "changed", dict(side="r"))
    ink = Image.new("L", z.shape, 255)
    draw_visible(ink, z, owners, lines, lambda p: p, 6)
    assert np.array(ink).min() == 255
    owners[:, :4] = 0
    draw_visible(ink, z, owners, lines, lambda p: p, 6)
    assert np.array(ink)[:, :4].min() == 0 and np.array(ink)[:, 4:].min() == 255


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="Needs Lispect and Z3")
def test_lispect_rejects_false_clearance_and_missing_blockers(tmp_path):
    bones = {n: dict(status="uncalibrated") for n in names("r")}
    bones["index_02_r"]["status"] = "flagged"
    report = dict(
        side="r",
        bones=bones,
        production_approved=False,
        axis_alerts=["index_02_r"],
        joint_axis_review="flagged",
        length_alerts=[],
        gap_alerts=[],
        bone_length_review="passed",
        joint_connection_review="passed",
        bone_containment_review="pending",
        views={
            str(a): dict(
                depth_pixels=10,
                id_pixels=10,
                joints_xy_depth=[[0, 0, 1]] * 21,
                visibility={
                    d: dict(projected=8, visible=1, blocked_by={"other": 7}) for d in DIGITS
                },
            )
            for a in ANGLES
        },
    )
    assert verify(report, 64, tmp_path, LISPECT)["theorems"] == 9
    with pytest.raises(ValueError, match="counterexample"):
        verify(dict(report, joint_axis_review="passed"), 64, tmp_path, LISPECT)
    report["views"]["315"]["visibility"]["index"]["blocked_by"] = {}
    with pytest.raises(ValueError, match="counterexample"):
        verify(report, 64, tmp_path, LISPECT)


def check_buffers(folder, report):
    assert not report["production_approved"]
    assert all(
        report[k + "_review"] == "pending"
        for k in ("anatomy", "grip", "lineart", "artwork", "occlusion")
    )
    assert set(report["views"]) == set(map(str, ANGLES))
    for angle, view in report["views"].items():
        path = folder / angle.zfill(3)
        ids, z, masks = (np.load(path / f"{n}.npy") for n in ("id", "depth_m", "digit_masks"))
        assert np.array_equal(ids != 255, np.isfinite(z))
        assert view["visibility"] == visibility(ids, masks, report["labels"])
        assert len(view["joints_xy_depth"]) == 21
        assert len(ElementTree.parse(path / "skeleton.svg").findall("{*}polyline")) == 5
        for name in ("line", "depth"):
            with Image.open(path / f"{name}.png") as image:
                assert image.size == (len(z) // 2,) * 2
                image.verify()


@pytest.mark.blender
def test_candidate_faults(tmp_path):
    candidate = os.getenv("ASTRALLY_HAND_CANDIDATE")
    if not candidate:
        pytest.skip("Optional pinned candidate mesh")
    source = Path(candidate).resolve()
    digest = "ee101d7fa628b86f636218fa10689eb04fefa1fe32058111880397e899dc7b59"
    assert sha256(source) == digest
    fixture = Path(__file__).parent / "fixtures" / "hand_faults.py"
    blender = shutil.which("blender") or "/Applications/Blender.app/Contents/MacOS/Blender"
    rig = tmp_path / "fixture" / "faults.blend"
    subprocess.run(
        [
            blender,
            "-b",
            "--factory-startup",
            "-Y",
            source,
            "--python-exit-code",
            "1",
            "-P",
            fixture,
            "--",
            rig.parent,
        ],
        check=True,
        timeout=60,
    )
    original = sha256(rig)

    def run(case, frame, *options, size=320, side="r", blend=rig):
        out = tmp_path / case
        cmd = [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "hand",
            "review",
            str(blend),
            str(out),
            "--body",
            "Anatomy",
            "--side",
            side,
            "--size",
            str(size),
            "--frame",
            str(frame),
            *options,
        ]
        if LISPECT:
            cmd.extend(["--lispect", LISPECT])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr
        summary = json.loads(result.stdout)
        record = out / summary["reviews"][0]["report"]
        report = read_json(record)
        if LISPECT:
            assert report["proof"]["status"] == "proved"
        check_buffers(record.parent, report)
        return report

    right = run("right", 193, "--naming", "candidate", size=640, blend=source)
    left = run("left", 193, "--naming", "candidate", size=640, side="l", blend=source)
    for hand, maximum, count in ((right, 2.958, 4), (left, 2.621, 6)):
        assert hand["bone_containment_review"] == "flagged"
        assert len(hand["samples"]) == 75 and not hand["self_pairs"]
        outside = [s["distance_mm"] for s in hand["samples"] if s["location"] == "outside"]
        assert len(outside) == count and max(outside) == pytest.approx(maximum, abs=0.002)
    # The production shape keys are active in the source. Verify their occlusion
    # separately from the reconstruction, at a camera distance clear of the body.
    authored = run(
        "authored",
        193,
        "--naming",
        "candidate",
        "--scene",
        "--base",
        "--distance",
        "2",
        blend=source,
    )
    assert not any(v["near_clip_candidates"] for v in authored["views"].values())
    assert authored["views"]["0"]["visibility"]["pinky"]["fraction"] == pytest.approx(
        0.02511, abs=0.001
    )
    raw = run("rawhand", 1)
    full = run("body", 1, "--scene")
    assert raw["views"]["0"]["visibility"]["pinky"]["fraction"] == pytest.approx(0.9779, abs=0.001)
    assert full["views"]["0"]["visibility"]["pinky"]["fraction"] == pytest.approx(0.2438, abs=0.001)
    curl = run("curl", 2, "--smooth", "--reference-frame", "1", size=400)
    assert not curl["self_pairs"]
    assert curl["bones"]["index_02_r"]["change_deg"] == pytest.approx(40, abs=0.01)
    assert run("cross", 3, size=240)["self_parts"]["index/middle"] > 0
    assert "index_02_r" in run("stretch", 4, size=240)["length_alerts"]
    screen = run("cover", 1, "--prop", "Screen", size=240)
    assert all(v["fraction"] == 0 for v in screen["views"]["0"]["visibility"].values())
    assert run("prop", 1, "--prop", "TestCylinder")["prop_pairs"]["TestCylinder"]
    # Keep the camera and reference fixed while checking every intervening pose.
    seq = tmp_path / "sequence"
    options = ["--lispect", LISPECT] if LISPECT else []
    result = review(
        parse(
            "lineart",
            rig,
            seq,
            "--frames",
            1,
            4,
            "--side",
            "r",
            "--size",
            128,
            "--body",
            "Anatomy",
            "--lock-camera",
            "--reference-frame",
            1,
            *options,
        )
    )
    saved = [read_json(seq / row["report"]) for row in result["reviews"]]
    assert [r["frame"] for r in saved] == [1, 2, 3, 4]
    for angle, first in saved[0]["views"].items():
        assert all(
            r["views"][angle]["origin"] == first["origin"]
            and r["views"][angle]["world_to_camera_rows"] == first["world_to_camera_rows"]
            for r in saved
        )
    assert sha256(rig) == original and sha256(source) == digest
