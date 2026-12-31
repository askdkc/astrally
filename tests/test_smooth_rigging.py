"""Exercise the production handoff and the separately installed measurement tool."""

import json
import subprocess
import sys

import pytest

from astrally.creation import Creation, plan
from astrally.docs.production import production_root
from astrally.docs.scene import scene_skills
from astrally.smooth_rigging import REVISION, SKILL


def test_rig_review_coexists_with_motion_and_is_scoped():
    recipe = Creation(
        version="astrally.creation/1",
        parts={
            "actor": {"kind": "character", "performance": "unimate"},
            "wing": {"kind": "rig"},
            "box": {"kind": "prop"},
        },
    )
    parts = plan(recipe)["parts"]
    assert parts["actor"]["performance"]["source"] == "UniMate"
    assert parts["actor"]["rig_review"] == parts["wing"]["rig_review"]
    assert parts["wing"]["rig_review"]["status"] == "pending"
    assert "rig_review" not in parts["box"]
    result = scene_skills({"a": "関節の潰れ", "b": SKILL, "c": "sky"})
    assert result["rigging"]["shots"] == ["a", "b"]
    guide = result["rigging"]["smooth_rigging"]
    assert REVISION in guide and "rig-motion-check" in guide


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", "rig-motion-check", *args],
        text=True,
        capture_output=True,
        timeout=20,
    )


@pytest.mark.usefixtures("standalone_install")
def test_missing_or_modified_script_is_never_run(tmp_path):
    tool = tmp_path / "scripts/measure_motion.py"
    assert run("trace.json", "--skill", tmp_path).returncode == 2
    tool.parent.mkdir()
    tool.write_text("raise SystemExit(0)")
    result = run("trace.json", "--skill", tmp_path)
    assert result.returncode == 2 and REVISION in result.stderr


@pytest.mark.usefixtures("standalone_install")
def test_moving_support_and_quaternion_sign(tmp_path):
    skill = production_root() / "local-engine" / SKILL
    if not skill.exists():
        pytest.skip("External Conceptual Smooth Rigging checkout unavailable")
    trace = tmp_path / "trace.json"
    rows = [
        {
            "frame": i,
            "supports": {"deck": {"p": [0, i, 0]}},
            "contacts": {"toe": {"support": "deck", "p": [offset, i, 0]}},
            "rotations": {"ankle": [(-1) ** i, 0, 0, 0]},
        }
        for i, offset in enumerate([0, 0.004, 0])
    ]
    trace.write_text(json.dumps({"fps": 60, "samples": rows}))
    output = tmp_path / "report.json"
    result = run(trace, "--skill", skill, "-o", output)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text())
    (point,) = report["contacts"]
    assert point["net_drift_m"] == 0
    assert point["slip_m"] == pytest.approx(0.008)
    assert report["rotations"][0]["step_deg"]["max"] == 0
    assert run(trace, "--skill", skill, "-o", output).returncode != 0
    assert json.loads(output.read_text()) == report
