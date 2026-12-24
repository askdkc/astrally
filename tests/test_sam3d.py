"""Offline tests. Fixtures exercise the transport and metrics, never model accuracy."""

import argparse
import hashlib
import json

import numpy as np
import pytest
from PIL import Image

from astrally.body import sam3d
from astrally.body.body_benchmark import measure, render


def test_independent_scores():
    target = np.zeros((20, 30), bool)
    target[:, :10] = True
    result = np.roll(target, 5, axis=1)
    points = dict.fromkeys(sam3d.JOINTS, (5, 5))
    reference = dict(points, **{"left-wrist": (8, 9)})
    scores = measure(target, result, points, reference)
    assert scores["iou"] == pytest.approx(1 / 3)
    assert scores["precision"] == scores["recall"] == 0.5
    assert scores["mean_joint_error_px"] == pytest.approx(5 / 12)
    assert scores["pck_05"] == pytest.approx(11 / 12)
    assert measure(None, result, points, None) == {}
    for invalid in [None, target[:, 1:], ~np.zeros_like(target), np.zeros_like(target)]:
        with pytest.raises(ValueError):
            measure(invalid, result, points, reference)
    for bad in [{}, dict(reference, **{"left-wrist": (0, np.nan)})]:
        with pytest.raises(ValueError):
            measure(target, result, points, bad)


def test_camera():
    v = np.array([[0.0, 0, 0], [0, 2, 0], [2, 0, 0]])
    tri = np.array([[0, 1, 2]])
    _, mask = render(v, tri, np.array([-1.0, 0, 2]), 4, (20, 12))
    assert mask.shape == (12, 20)
    assert mask[6, 8] and not mask[5, 8] and not mask[6, 7] and not mask[9, 11]
    with pytest.raises(ValueError, match="camera"):
        render(v, tri, np.zeros(3), 4, (20, 12))


def test_unsafe_or_mismatched_weights(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="Missing"):
        sam3d.check_weights(tmp_path)
    (tmp_path / "assets").mkdir()
    for name in ("model.ckpt", "model_config.yaml", "assets/mhr_model.pt"):
        (tmp_path / name).write_bytes(b"test")
    with pytest.raises(ValueError, match="Unknown"):
        sam3d.check_weights(tmp_path)
    sha = hashlib.sha256(b"test").hexdigest()
    monkeypatch.setattr(sam3d, "MHR", sha)
    monkeypatch.setattr(
        sam3d, "CHECKPOINTS", {sha: ("vith", "30d74d258442c7c65512eafab474568dd706c430")}
    )
    assert sam3d.check_weights(tmp_path)["variant"] == "vith"
    (tmp_path / "model_config.yaml").write_bytes(b"other")
    with pytest.raises(ValueError, match="configuration"):
        sam3d.check_weights(tmp_path)


def test_stage_isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    pkg = home / "sam_3d_body"
    pkg.mkdir(parents=True)
    path = pkg / "sam3d_body.py"
    data = b"grid.cuda()"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="checkout"):
        sam3d.stage(home, tmp_path / "unknown", "cpu", "vith")
    digest = hashlib.sha256(b"sam_3d_body/sam3d_body.py\0" + hashlib.sha256(data).digest())
    monkeypatch.setattr(sam3d, "SOURCE", digest.hexdigest())
    for device in ("cpu", "cuda"):
        sam3d.stage(home, tmp_path / device, device, "vith")
        result = (tmp_path / device / path.relative_to(home)).read_bytes()
        assert (result == data) == (device == "cuda")
    assert path.read_bytes() == data


def test_command_outputs(tmp_path, monkeypatch, capsys):
    pytest.importorskip("trimesh")
    parser = argparse.ArgumentParser()
    sam3d.register(parser.add_subparsers())
    image = tmp_path / "frame.png"
    Image.new("RGBA", (128, 168)).save(image)
    out = tmp_path / "study"
    args = parser.parse_args(
        ["sam-3d-body", str(image), "--home", ".", "--weights", ".", "-o", str(out)]
    )
    args.json = True
    monkeypatch.setattr(sam3d, "check_weights", lambda folder: dict(variant="vith"))
    monkeypatch.setattr("astrally.face.workflow.preflight", lambda *args: {"test": True})

    def fake(home, weights, device, frame, raw, variant):
        assert frame.getpixel((0, 0)) == (255, 255, 255)
        np.savez(
            raw,
            pred_vertices=[[0, 0, 0], [0, 1, 0], [1, 0, 0]],
            faces=[[0, 1, 2]],
            pred_cam_t=[0, 0, 2],
            focal_length=50,
            pred_keypoints_2d=np.arange(140).reshape(70, 2),
            seconds=1.0,
            load_seconds=2.5,
            peak_rss_bytes=1234567,
            torch_version="fixture",
        )

    monkeypatch.setattr(sam3d, "infer", fake)
    assert sam3d.command(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == json.loads((out / "report.json").read_text())
    assert report["provenance"]["load_seconds"] == 2.5
    assert report["provenance"]["peak_rss_bytes"] == 1234567
    assert report["joints_px"]["right-wrist"] == [82, 83]
    assert report["joints_px"]["left-wrist"] == [124, 125]
    assert report["diagnostic_only"] and report["metrics"] == {}
    assert (out / "body.glb").read_bytes().startswith(b"glTF")
    assert sam3d.command(args) == 2
