import os
import shutil
import subprocess
from pathlib import Path

import pytest

from astrally.motion.rig import apply_rig, samples, verify
from astrally.motion.sway import bake


@pytest.fixture
def track(tmp_path):
    source = Path(__file__).resolve().parents[1] / "examples/motion/thorax.json"
    path = tmp_path / "track.json"
    bake(source, path, volume=400, adult=True, condition="sports")
    return path


def test_samples(track, tmp_path):
    offsets, fps = samples(track, True)
    assert fps == 30 and offsets.shape == (4, 2, 3)
    with pytest.raises(ValueError, match="adult"):
        samples(track, False)
    original = tmp_path / "master.blend"
    original.touch()
    with pytest.raises(ValueError, match="sibling"):
        apply_rig(track, original, original, adult=True)
    track.write_text("[]")
    with pytest.raises(ValueError, match="Expected"):
        samples(track, True)


@pytest.mark.skipif(not shutil.which("lispect") or not shutil.which("z3"), reason="Lispect/Z3")
def test_proof():
    report = dict(start=5, end=8, keys=24, max_error_m=1e-8)
    assert verify(report, 4)["status"] == "proved"
    for field, value in [("keys", 23), ("end", 7), ("max_error_m", 1.1e-6)]:
        with pytest.raises(ValueError):
            verify({**report, field: value}, 4)


@pytest.mark.skipif(os.getenv("RUN_BLENDER") != "1", reason="requires Blender")
def test_blender(track, tmp_path):
    from astrally.blender_bridge.runner import blender_worker, resolve_blender

    fixture = Path(__file__).with_name("natupy_blender_fixture.py")
    original = tmp_path / "input.blend"
    out = tmp_path / "out.blend"
    cmd = [
        resolve_blender(),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
    ]
    subprocess.run([*cmd, *blender_worker(fixture, str(tmp_path))], check=True)
    report = apply_rig(track, original, out, adult=True)
    assert report["keys"] == 24 and report["lispect"]["status"] == "proved"
    subprocess.run([*cmd, str(out), *blender_worker(fixture, "--check", str(tmp_path))], check=True)
    assert (tmp_path / "checked").exists()
    with pytest.raises(ValueError, match="already animated"):
        apply_rig(track, out, tmp_path / "again.blend", adult=True)
    assert not (tmp_path / "again.blend").exists()
