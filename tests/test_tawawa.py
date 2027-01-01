"""Test the Tawawa guide and the fixed solver boundary."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from astrally.docs.scene import scene_skills


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", *args],
        capture_output=True,
        text=True,
        timeout=45,
    )


def test_tawawa_guide_follows_named_shots():
    report = scene_skills(
        {
            "a": "Use Tawawa_Engine",
            "b": "Use Ｔａｗａｗａ",
            "c": "Use an IK rig",
            "d": "tawawamotion",
        }
    )
    assert report["tawawa"]["shots"] == ["a", "b"]
    guide = cli("docs", "prompts", "tawawa")
    assert guide.returncode == 0, guide.stderr
    assert guide.stdout.strip() == report["tawawa"]["guide"]
    assert guide.stdout.strip() in cli("docs", "scene", "--task", "Use Tawawa").stdout


@pytest.mark.usefixtures("standalone_install")
def test_tawawa_requires_adult_confirmation(tmp_path):
    output = tmp_path / "take"
    result = cli("tawawa-bake", str(tmp_path), str(output))
    assert result.returncode == 2
    assert "--adult" in result.stderr
    assert not output.exists()


@pytest.mark.usefixtures("standalone_install")
def test_tawawa_pinned_solver_and_lispect(tmp_path):
    checkout = os.environ.get("ASTRALLY_TEST_TAWAWA")
    if not checkout:
        pytest.skip("Set ASTRALLY_TEST_TAWAWA to a pinned checkout for the real bake")
    output = tmp_path / "take"
    result = cli("--json", "tawawa-bake", checkout, str(output), "--adult", "--frames", "60")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report == json.loads((output / "reference.json").read_text())
    assert report["frames"] == 60
    assert report["exact_reopens"] == 21
    assert report["lispect"]["status"] == "proved"
    assert (output / "displacements.f64le").stat().st_size == 60 * 246 * 3 * 8
    assert (output / "checks.lisp").is_file()

    altered = tmp_path / "altered"
    asset = altered / "assets/model-data.js"
    asset.parent.mkdir(parents=True)
    asset.write_bytes((Path(checkout) / "assets/model-data.js").read_bytes() + b"\n")
    rejected = tmp_path / "rejected"
    result = cli("tawawa-bake", str(altered), str(rejected), "--adult")
    assert result.returncode == 2
    assert "Tawawa input differs" in result.stderr
    assert not rejected.exists()
