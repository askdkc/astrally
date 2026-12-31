"""Check the packaged gait references, coordinate conventions and JAPANIMATION handoff."""

import hashlib
import json
import subprocess
import sys

import pytest

from astrally.direct.gait_reference import CLIPS, stage
from astrally.docs.japanimation import REFERENCES, from_source, plan, search
from astrally.docs.production import production_root
from astrally.rigs.gait_audit import audit_source


@pytest.mark.parametrize("clip", CLIPS)
def test_two_complete_strides(tmp_path, clip):
    dest = tmp_path / clip
    result = stage(dest, clip, 2)
    path = dest / "motion.bvh"
    sheet = json.loads((dest / "reference.json").read_text())
    assert "Gait Motion contributors" in (dest / "gait-LICENSE").read_text()
    assert sheet["bvh_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert sheet["status"] == "synthetic_reference" and not sheet["artistic_approval"]
    with pytest.raises(ValueError, match="does not identify"):
        audit_source(dest / "reference.json", path)
    hierarchy, motion = path.read_text().split("\nMOTION\n")
    count, clock, *rows = motion.splitlines()
    frames = sheet["frames"]
    stride = result["stride_frames"]
    assert hierarchy.count("JOINT ") == 28 and "ROOT hips" in hierarchy
    assert len(rows) == len(frames) == 2 * stride == result["frame_count"]
    assert count == f"Frames: {len(frames)}" and float(clock.split()[-1]) == 1 / 60
    advance = 2 * result["step_cm"]
    supports = set()
    total_force = [0.0] * 3
    for i, (frame, row) in enumerate(zip(frames, rows, strict=True)):
        assert frame["time_s"] == i / 60 and frame["stride_frame"] == i % stride
        x, y, z, *angles = row.split()
        assert len(angles) == 87
        if i >= stride:
            prev_x, prev_y, prev_z, *prev_angles = rows[i - stride].split()
            assert (x, y, angles) == (prev_x, prev_y, prev_angles)
            assert float(z) - float(prev_z) == pytest.approx(advance)
            for key in ("pelvis_m", "segment_com_m", "reference_com_m", "cop_m"):
                if frame[key] is not None:
                    a, b, c = frames[i - stride][key]
                    assert frame[key] == pytest.approx([a, b + advance / 100, c])

        supports.add(sum(frame[side]["contact"] for side in ("left", "right")))
        for side in ("left", "right"):
            foot = frame[side]
            for axis, value in enumerate(foot["grf_n"]):
                total_force[axis] += value
            assert (foot["cop_m"] is None) == (foot["grf_n"][2] == 0)
            if not foot["contact"]:
                assert foot["grf_n"] == [0, 0, 0]
            assert foot["grf_n"] == frames[i % stride][side]["grf_n"]
            anchors = ("heel_m", "ball_m", "toe_m")
            assert foot["contact"] == (min(foot[k][2] for k in anchors) < 1e-8)
            if i:
                for key in anchors:
                    prev = frames[i - 1][side][key]
                    if abs(prev[2]) < 1e-8 and abs(foot[key][2]) < 1e-8:
                        assert foot[key] == pytest.approx(prev, abs=1e-8)
    assert supports == ({1, 2} if clip.endswith("_walk") else {0, 1})
    assert total_force == pytest.approx([0, 0, len(frames) * result["mass_kg"] * 9.80665], abs=1e-5)


def test_contact_load_and_com_have_distinct_timing(tmp_path):
    def frames(clip):
        dest = tmp_path / clip
        stage(dest, clip)
        return json.loads((dest / "reference.json").read_text())["frames"]

    walk = frames("F01_walk")
    assert walk[3]["left"]["grf_n"][1] < 0 < walk[3]["right"]["grf_n"][1]
    run = frames("F01_run")
    assert run[0]["left"]["contact"] and run[0]["cop_m"] is None
    assert run[3]["left"]["grf_n"][2] > 53.5 * 9.80665
    assert run[4]["reference_com_m"][2] < run[2]["reference_com_m"][2]


@pytest.mark.usefixtures("standalone_install")
def test_cli_never_overwrites_a_previous_take(tmp_path):
    dest = tmp_path / "walk"
    cmd = [sys.executable, "-m", "astrally.cli", "direct", "gait-reference", str(dest)]
    assert json.loads(subprocess.check_output([*cmd, "--clip", "P10_walk"]))["stride_frames"] == 59
    original = (dest / "motion.bvh").read_bytes()
    assert subprocess.run([*cmd, "--clip", "P10_run"], capture_output=True).returncode == 1
    assert (dest / "motion.bvh").read_bytes() == original
    for cycles in (0, 33):
        with pytest.raises(ValueError, match="strides"):
            stage(tmp_path / "invalid", "P10_walk", cycles)
    assert not (tmp_path / "invalid").exists()


def test_motion_recreation_plans_trace_the_article_and_exporter():
    folder = production_root() / REFERENCES
    for query in ("motion recreation", "3D animation movement", "床反力", "モーション再現"):
        assert "gait" in search(folder, query)["scenes"]
    article = from_source(folder, "nabe_ai_dev_pt")
    assert article["sources"]["s71"]["url"].endswith("/2135025955135721672")
    for scene in ("gait", "walk", "run", "world-first", "motion"):
        assert article["scenes"][scene]["match"] == "gait-lab"
        sheet = plan(folder, [scene])
        assert sheet["sources"]["s72"]["url"] == "https://github.com/na-bey/gait-motion-lab"
    assert "gait-lab" not in plan(folder, ["talk"])["techniques"]
