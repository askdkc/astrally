import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(os.getenv("RUN_BLENDER") != "1", reason="Needs headless Blender")
def test_repair(tmp_path):
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [
            shutil.which("blender") or "/Applications/Blender.app/Contents/MacOS/Blender",
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            root / "src/astrally/master/data/gym-fitness-ladies/master.blend",
            "--python-exit-code",
            "1",
            "-P",
            root / "tests/fixtures/rig_repair.py",
            "--",
            tmp_path,
        ],
        check=True,
        timeout=120,
    )
    plan = tmp_path / "plan.json"
    cfg = json.loads(plan.read_text())

    def call(out, **kwargs):
        plan.write_text(json.dumps(dict(cfg, **kwargs)))
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "astrally.cli",
                "--json",
                "rig-repair",
                tmp_path / "source.blend",
                plan,
                tmp_path / out,
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )

    audit = call("audit", apply=False)
    assert audit.returncode == 0, audit.stderr
    assert json.loads(audit.stdout)["status"] == "audit"
    assert not (tmp_path / "audit/candidate.blend").exists()
    trial = call("sampled", substeps=4, max_step_mm=0.15)
    assert trial.returncode == 0, trial.stderr
    report = json.loads(trial.stdout)
    assert len(report["after"]) == 9
    assert report["before"]["1.5"]["contacts"]["0"]["xy_mm"][0] > 0.09
    assert report["after"]["3"]["contacts"]["0"]["travel_mm"][0] < 0.001
    assert report["protected_max_mm"] <= 0.001
    assert 0 < report["max_step_mm"] <= 0.15
    assert call("offgrid", substeps=2, protected=[1.25]).returncode != 0
    assert call("jump", substeps=4, max_step_mm=0.001).returncode != 0
    assert not (tmp_path / "jump/candidate.blend").exists()
    locked = {cfg["body"]: cfg["contacts"][0]["vertices"]}
    assert call("locked", protected_vertices=locked).returncode != 0
    assert not (tmp_path / "locked/candidate.blend").exists()
    assert call("audit").returncode != 0
    assert call("bad", sha256="0" * 64).returncode != 0
    assert call("large", max_mm=0.01).returncode != 0
    assert not (tmp_path / "large/candidate.blend").exists()
    assert call("stretch", max_edge_strain=0.00001).returncode != 0
    assert not (tmp_path / "stretch/candidate.blend").exists()
    rejected = json.loads((tmp_path / "stretch/report.json").read_text())
    assert rejected["status"] == "blocked" and "stretch" in rejected["reason"]
