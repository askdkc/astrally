"""Check Lispect run statistics against the previous mask-by-mask implementation."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from astrally.direct import temporal_parts as parts

IDS = {"body": 1, "eye": 2, "hair": 3}
REFERENCE = parts._numpy_parts


@pytest.fixture
def native(monkeypatch):
    if not all(shutil.which(tool) for tool in (os.getenv("LISPECT") or "lispect", "z3", "clang")):
        pytest.skip("Needs Lispect, Z3 and Clang")
    assert parts._kernel() is not None
    monkeypatch.setattr(parts, "_numpy_parts", lambda *a: pytest.fail("Unexpected fallback"))
    return parts.part_stats


def test_transfers_and_hidden_pixels(native):
    obj = np.array([[1, 1, 2, 0, 0]], np.uint32)
    rgba = np.zeros((1, 5, 4), np.uint8)
    assert native(IDS, obj, rgba, None, None) == {1: (0.5, True), 2: (2, True)}
    old = rgba.copy()
    old[0, -1, 2] = 255
    assert native(IDS, obj, rgba, obj, old) == {1: (0.5, False), 2: (2, False)}
    prior = np.array([[1, 2, 2, 3, 0]], np.uint32)
    assert native(IDS, obj, rgba, prior, old) == {1: (0.5, True), 2: (2, True)}
    for channel in range(4):
        old = rgba.copy()
        old[0, 2, channel] = 1
        assert native(IDS, obj, rgba, obj, old) == {1: (0.5, False), 2: (2, True)}


def test_runs_random_edges_and_single_pixel_changes(native):
    rng = np.random.default_rng(81)
    for w in (1, 15, 16, 17, 31, 32, 33, 129, 16384):
        rgba = rng.integers(256, size=(7, w, 4), dtype=np.uint8)
        for run in (1, 16, 17, w):
            obj = rng.integers(4, size=(7, 1 + w // run), dtype=np.uint32)
            obj = obj.repeat(run, axis=1)[:, :w].copy()
            obj[-1] = 1
            old = rgba.copy()
            old[-1, -1, 3] ^= 1
            shifted = np.roll(obj, 1, axis=1)
            shifted[-1, -1] = 3
            for previous in [(None, None), (obj, old), (shifted, rgba), (obj, rgba)]:
                args = (IDS, obj, rgba, *previous)
                assert native(*args) == REFERENCE(*args)


def test_large_moments(native):
    obj = np.ones((257, 8193), np.uint32)
    rgba = np.zeros((*obj.shape, 4), np.uint8)
    assert native(IDS, obj, rgba, obj, rgba) == {1: (complex(4096, 128), False)}


def test_portable_inputs_and_missing_compiler(monkeypatch):
    obj = np.array([[0, 2, 1, 3]], np.uint32)
    rgba = np.zeros((1, 4, 4), np.uint8)
    monkeypatch.setattr(parts, "_kernel", lambda: pytest.fail("Unsupported layout"))
    for labels, pixels in [
        (obj.astype(np.uint16), rgba),
        (obj, rgba[..., :3]),
        (obj[:, ::-1], rgba[:, ::-1]),
        (obj, rgba.astype(np.float32)),
    ]:
        args = (IDS, labels, pixels, labels, pixels)
        assert parts.part_stats(*args) == REFERENCE(*args)
    monkeypatch.setattr(parts, "_kernel", lambda: None)
    args = (IDS, obj, rgba, obj, rgba)
    assert parts.part_stats(*args) == REFERENCE(*args)


def test_out_of_range_labels():
    obj = np.array([[1, 2**32 - 1, 1]], np.uint32)
    rgba = np.zeros((1, 3, 4), np.uint8)
    prior = np.ones_like(obj)
    for current, prev in [(obj, None), (obj, prior), (prior, obj)]:
        assert parts.part_stats(IDS, current, rgba, prev, rgba) == {1: (1, True)}


def test_cold_short_take_stays_portable():
    parts._kernel.cache_clear()
    assert parts.scanner(64 * 48 * 2 * 120) is REFERENCE
    assert parts.scanner(1920 * 1080 * 64 * 3) is parts.part_stats
    assert not parts._kernel.cache_info().currsize


def test_proof_rejects_lost_owner_mutation(native, tmp_path):
    exe = os.getenv("LISPECT") or "lispect"
    source = Path(parts.__file__).with_suffix(".lisp")
    result = subprocess.check_output([exe, "--json", "verify", source], timeout=60)
    report = json.loads(result)
    assert report["ok"] and report["theorems"] == report["obligations"] == 3
    mutant = tmp_path / "lost.lisp"
    mutant.write_text(source.read_text().replace("(/= owner prior)", "false"))
    failure = subprocess.run([exe, "verify", mutant], capture_output=True, text=True, timeout=60)
    assert failure.returncode and "counterexample" in failure.stderr
