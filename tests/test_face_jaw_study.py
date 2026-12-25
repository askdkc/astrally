"""Local replay is opt-in because the registered artwork is not distributed."""

import json
import os
from pathlib import Path

import numpy as np
import pytest

from astrally.movie.project import sha256


@pytest.fixture
def study():
    pytest.importorskip("scipy")
    pytest.importorskip("trimesh")
    from tools import rebuild_face_jaw

    return rebuild_face_jaw


def test_wrong_revision_stops_before_writing(study, tmp_path):
    (tmp_path / "registration.json").write_text("{}")
    out = tmp_path / "candidate"
    with pytest.raises(ValueError, match="original registration"):
        study.rebuild(tmp_path, out, "unused")
    assert not out.exists()


def test_local_field_keeps_upper_head_and_oral_plane(study):
    protected = np.array([[55, 40, 65], [0, 14, 124], [30, -18, 100]], dtype=float)
    cheek = [-52, -17, 85]
    chin = [0, -66, 100]
    points = np.vstack([protected, cheek, chin])
    result = study.sculpt(points)
    np.testing.assert_array_equal(result[:3], protected)
    assert result[3, 2] > cheek[2]
    assert result[4, 1] < chin[1]


@pytest.mark.blender
def test_reproduce_pinned_jaw(study, tmp_path):
    if not os.environ.get("ASTRALLY_FORM05_B"):
        pytest.skip("Set ASTRALLY_FORM05_B to the pinned form05/B folder")
    src = Path(os.environ["ASTRALLY_FORM05_B"]).resolve()
    out = tmp_path / "study"
    study.rebuild(src, out, os.environ.get("BLENDER_EXE", "blender"))
    expected = "3ad5e67c9f990628cb49529b3f0cf74e4b5a135f6e53a5be3ef9189ada528334"
    assert sha256(out / "B/look.glb") == expected
    assert (out / "B-edit.blend").is_file()
    registration = json.loads((src / "registration.json").read_text())
    registration.pop("source")
    for folder in (out / "B", out / "cycles"):
        record = json.loads((folder / "registration.json").read_text())
        asset = record.pop("source")
        assert record == registration
        assert asset["sha256"] == sha256(folder / asset["file"])
