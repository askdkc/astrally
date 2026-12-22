import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = os.environ.get("ASTRALLY_TEST_THREADFIT_SOURCE")
pytestmark = pytest.mark.skipif(not SOURCE, reason="needs pinned local ThreadFit git checkout")


def run_cli(source, target):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "threadfit-contact",
            str(source),
            "--upstream",
            SOURCE,
            "-o",
            str(target),
        ],
        cwd=PROJECT,
        env={**os.environ, "PYTHONPATH": str(PROJECT / "src")},
        capture_output=True,
        text=True,
    )


def shot(path, *, locked=False):
    # Authored finite patches, not downloaded geometry. The inner layer is at z=0.
    inner = np.array([[-1.0, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]])
    outer = inner * 0.25
    outer[:, 2] = -0.005
    clear = outer.copy()
    clear[:, 2] = 0.02
    np.savez(
        path,
        frame_ids=[24, 25],
        inner_xyz=[inner, inner],
        outer_xyz=[outer, clear],
        inner_tri=[[0, 1, 2], [0, 2, 3]],
        outer_tri=[[0, 1, 2], [0, 2, 3]],
        escape_xyz=np.tile([0, 0, 1.0], (2, 4, 1)),
        mobility=np.full(4, not locked) * 1.0,
    )


def test_corrects_contact_without_modifying_clear_frame(tmp_path):
    source, target = (tmp_path / x for x in ("before.npz", "after.npz"))
    shot(source)
    result = run_cli(source, target)
    assert result.returncode == 0, result.stderr + result.stdout
    with np.load(target) as out, np.load(source) as src:
        np.testing.assert_array_equal(out["frame_ids"], [24, 25])
        np.testing.assert_array_equal(out["outer_xyz"][0, :, :2], src["outer_xyz"][0, :, :2])
        np.testing.assert_allclose(out["outer_xyz"][0, :, 2], 0.003, atol=2e-6)
        np.testing.assert_allclose(out["outer_xyz"][1], src["outer_xyz"][1], atol=1e-8)
    unchanged = target.read_bytes()
    assert run_cli(source, target).returncode != 0
    assert target.read_bytes() == unchanged


def test_locked_penetration_does_not_emit_bake(tmp_path):
    source, target = (tmp_path / x for x in ("before.npz", "after.npz"))
    shot(source, locked=True)
    result = run_cli(source, target)
    assert result.returncode != 0
    assert "unresolved" in result.stdout
    assert not target.exists()
