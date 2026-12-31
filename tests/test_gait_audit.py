"""Technical gait checks on explicit pivots, fixed leg lengths and sign-off scope."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from astrally.rigs.gait_audit import audit

ROOT = Path(__file__).resolve().parents[1]


def evidence():
    p = {"pelvis": [[0, 0, .8] for _ in range(6)]}
    for side, x in (("left", .1), ("right", -.1)):
        p.update({f"{k}_{side}": [[x, y, z] for _ in range(6)] for k, y, z in (
            ("hip", 0, .8), ("knee", 0, .45), ("ankle", 0, .1), ("shoulder", 0, 1.2),
            ("heel", -.1, 0), ("ball", 0, 0), ("toe", .12, 0),
        )})
    return dict(version="astrally.gait-evidence/1", coordinates="world-m-z-up", fps=30,
                floor_z=0.0, kind="walk", travel="world", positions=p,
                bind_lengths={f"{s}_{part}": .35 for s in ("left", "right") for part in ("upper", "lower")},
                contacts={"left": ["heel", "heel", "ball", "ball", "toe", "toe"],
                          "right": [None, "heel", None, None, None, "ball"]})


def test_distinct_roll_contact_pivots_do_not_look_like_sliding():
    result = audit(evidence())
    assert result["status"] == "technical_pass"
    assert result["max_same_pivot_slide_m"] == 0
    assert result["double_support_frames"] == 2
    assert result["frames"] == 6 and result["artistic_approval"] is False


@pytest.mark.parametrize(("point", "row", "delta", "defect"), [
    ("heel_left", 1, [.03, 0, 0], "support_slide"),
    ("toe_left", 4, [0, 0, -.02], "sole_penetration"),
    ("knee_left", 2, [0, 0, .06], "bone_length:left_upper"),
    ("pelvis", 1, [.05, 0, 0], "pelvis_midpoint"),
])
def test_rejects_real_geometric_failures(point, row, delta, defect):
    d = evidence()
    d["positions"][point][row] = [p + q for p, q in zip(d["positions"][point][row], delta)]
    result = audit(d)
    assert result["status"] == "reject"
    assert defect in result["failures"]


def test_flight_is_not_ground_locked():
    d = evidence()
    d["kind"] = "run"
    d["contacts"]["left"][2] = None
    for track in d["positions"].values():
        track[2][-1] += .025
    good = audit(d)
    assert good["status"] == "technical_pass"
    assert good["flight_frames"] == 1 and good["min_flight_clearance_m"] == pytest.approx(.025)
    d["positions"]["toe_right"][2][-1] = 0
    assert "flight_contacts_floor" in audit(d)["failures"]


def call(*args):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, "-m", "astrally.cli", "direct", *args],
                          env=env, cwd=ROOT, text=True, capture_output=True, timeout=20)


@pytest.mark.usefixtures("standalone_install")
def test_gait_audit_only_accepts_the_saved_motion_revision(tmp_path):
    artifact = tmp_path / "rig.bvh"
    artifact.write_bytes(b"HIERARCHY\n")
    data = evidence()
    data["source_sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(data))
    result = call("gait-audit", str(path), "--source", str(artifact))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "technical_pass"
    artifact.write_bytes(b"HIERARCHY\nEdited\n")
    result = call("gait-audit", str(path), "--source", str(artifact))
    assert result.returncode == 1
    assert "does not identify" in result.stderr


@pytest.mark.usefixtures("standalone_install")
def test_rig_and_motion_routes_block_natural_language_questions_before_output(tmp_path):
    out = tmp_path / "not-created"
    question = "どうやって相手の右手首の下に左手の指が見えるのか？"
    native = call("reference-motion", str(out), "--profile", "weight-shift",
                  "--director-task", question, "--director-target", "A05 / bind v2")
    renderer = call("motion", "missing-recipe.json", str(out),
                    "--director-task", "ここを直して")
    for result in (native, renderer):
        assert result.returncode == 3, result.stderr
        assert json.loads(result.stdout)["question"]
    assert not out.exists()


@pytest.mark.usefixtures("standalone_install")
def test_motion_route_does_not_render_failed_gait_candidate(tmp_path):
    motion_path = tmp_path / "motion.json"
    motion_path.write_text("{}")
    evidence_path = tmp_path / "evidence.json"
    data = evidence()
    data["source_sha256"] = hashlib.sha256(motion_path.read_bytes()).hexdigest()
    data["positions"]["heel_left"][1][0] += .03
    evidence_path.write_text(json.dumps(data))
    dest = tmp_path / "not-created"
    verdict = call("motion", str(motion_path), str(dest), "--gait-evidence", str(evidence_path))
    assert verdict.returncode == 1, verdict.stderr
    assert "support_slide" in json.loads(verdict.stdout)["failures"]
    assert not dest.exists()


def test_insufficient_or_nonfinite_motion_evidence_is_not_a_pass():
    d = evidence()
    d["positions"]["knee_left"] = [[0, 0, float("nan")]] * 6
    with pytest.raises(ValueError, match="finite"):
        audit(d)


def test_treadmill_motion_is_never_world_contact_approval():
    d = evidence()
    d["travel"] = "in_place"
    d["positions"]["heel_left"][1][0] += .15
    verdict = audit(d)
    assert verdict["status"] == "diagnostic_only"
    assert verdict["support_slide_applicable"] is False
    assert verdict["max_same_pivot_slide_m"] == pytest.approx(.15)
