"""Exercise UniMate's unimate-samples/1 boundary without loading a model or bpy."""

import json
import struct
import subprocess
import sys

import numpy as np
import pytest

from astrally.movie.project import read_json, sha256
from astrally.unimate import check

FRAME = "a" * 40
JOINTS = ["root", "front", "left", "right"]


def canonical(path, order, digest=FRAME):
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 4}],
        "meshes": [{"name": "body"}],
        "skins": [{"joints": [1, 2, 3, 4]}],
        "nodes": [
            {
                "mesh": 0,
                "skin": 0,
                "extras": {"canonical_joint_order": order, "canonical_frame_digest": digest},
            },
            *({"name": name} for name in JOINTS),
        ],
    }
    if digest is None:
        extras = doc["nodes"][0]["extras"]
        del extras["canonical_frame_digest"]
        extras["canonical_cond_digest"] = FRAME
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 32 + len(raw), len(raw), b"JSON")
    path.write_bytes(header + raw + struct.pack("<I4sI", 4, b"BIN\0", 0))


@pytest.fixture
def batch(tmp_path):
    rig = tmp_path / "robot.glb"
    canonical(rig, json.dumps(JOINTS))
    data = {
        "format": "unimate-samples/1",
        "motions_dir": "motions",
        "assets": {"robot": {"joint_names": JOINTS, "frame_digest": FRAME}},
        "runs": [{"seed": 17, "cfg_scale": 3, "mode": "inbetween", "checkpoint": "model.pt"}],
        "samples": {},
    }
    (tmp_path / "motions").mkdir()
    for kind, frames in [("sample", 60), ("ground_truth", 43)]:
        filename = kind + ".npy"
        data["samples"][filename] = {
            "kind": kind,
            "asset": "robot",
            "frame_digest": FRAME,
            "run": 0,
            "prompt": "An object turns left.",
        }
        np.save(tmp_path / "motions" / filename, np.ones((frames, 4, 12), dtype="f4"))
    (tmp_path / "manifest.json").write_text(json.dumps(data))
    return tmp_path, rig


@pytest.mark.usefixtures("standalone_install")
def test_check_cli_and_changed_rig(batch):
    root, rig = batch
    args = [sys.executable, "-m", "astrally.cli", "--json", "unimate-check", root, rig]
    before = {p: sha256(p) for p in root.rglob("*") if p.is_file()}
    report = json.loads(subprocess.check_output(args, text=True))
    assert before == {p: sha256(p) for p in root.rglob("*") if p.is_file()}
    assert report["visual_review"] == "pending"
    assert report["canonical_glb_sha256"] == before[rig]
    assert report["motions"]["sample.npy"]["frames"] == 60
    assert report["motions"]["sample.npy"]["run"]["seed"] == 17
    assert report["motions"]["ground_truth.npy"]["frames"] == 43
    canonical(rig, JOINTS[::-1])
    bad = subprocess.run(args, capture_output=True, text=True)
    assert bad.returncode == 2 and not bad.stdout
    assert "joint order" in json.loads(bad.stderr)["error"]
    canonical(rig, JOINTS, "b" * 40)
    with pytest.raises(ValueError, match="frame digest"):
        check(root, rig)
    canonical(rig, JOINTS, None)
    with pytest.raises(ValueError, match="canonical_frame_digest is missing"):
        check(root, rig)


@pytest.mark.parametrize("issue", ["stale", "missing", "path", "link", "empty", "run", "asset"])
def test_reject_inconsistent_batch(batch, issue):
    root, rig = batch
    source = root / "manifest.json"
    data = read_json(source)
    samples = data["samples"]
    sample = samples["sample.npy"]
    if issue == "stale":
        sample["frame_digest"] = "c" * 40
    elif issue == "missing":
        del data["assets"]["robot"]["frame_digest"]
    elif issue == "path":
        samples["../other.npy"] = samples.pop("sample.npy")
    elif issue == "link":
        (root / "motions/sample.npy").unlink()
        (root / "motions/sample.npy").symlink_to("ground_truth.npy")
    elif issue == "empty":
        del samples["sample.npy"]
    elif issue == "run":
        sample["run"] = -1
    elif issue == "asset":
        sample["asset"] = "other"
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        check(root, rig)


@pytest.mark.parametrize(
    "motion",
    [np.zeros((60, 3, 12)), np.zeros((0, 4, 12)), np.full((2, 4, 12), np.nan), np.array([{}])],
)
def test_reject_invalid_motion_even_after_valid_sample(batch, motion):
    root, rig = batch
    np.save(root / "motions/ground_truth.npy", motion)
    with pytest.raises(ValueError):
        check(root, rig)
