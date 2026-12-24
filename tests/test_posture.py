"""Checks for paired stance measurements, texture seams and independent review."""

import numpy as np
import pytest
from PIL import Image, PngImagePlugin

from astrally.body.posture import transfer_texture
from astrally.body.posture_metrics import posture
from astrally.body.studio import cli
from astrally.movie.project import sha256


def standing():
    points = np.zeros((70, 3))
    for index, height, depth in [(3, 150, 3), (5, 130, 0), (9, 90, 0), (11, 50, 1.5), (13, 10, 0)]:
        points[index : index + 2] = [[10, height, depth], [-10, height, depth]]
    return points


def test_posture_is_heading_independent():
    j = standing()
    theta = np.deg2rad(42)
    s, c = np.sin(theta), np.cos(theta)
    rot = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    result = posture(np.stack([j, j @ rot.T]))
    np.testing.assert_allclose(result["ear_cm"], 3)
    np.testing.assert_allclose(result["yaw_deg"], [0, 42], atol=1e-6)
    np.testing.assert_allclose(result["knee_deg"], 2 * np.degrees(np.arctan(1.5 / 40)))
    assert (result["forward_bend"] > 0).all()


def save_pose(file, points):
    metrics = posture(points[None])
    np.savez(file, pred_keypoints_3d=points * [0.01, -0.01, -0.01], soles_cm=np.zeros(4), **metrics)


def test_invalid_posture_is_blocked(tmp_path):
    f = tmp_path / "pose.npz"
    j = standing()
    save_pose(f, j)
    assert not cli.inspect_pose(f)[1]
    j[3:5, 2] += 9
    j[11:13, 2] *= -1
    save_pose(f, j)
    assert len(cli.inspect_pose(f)[1]) == 2
    fake = posture(standing()[None])
    np.savez(f, pred_keypoints_3d=j * [0.01, -0.01, -0.01], soles_cm=np.zeros(4), **fake)
    with pytest.raises(ValueError, match="measurements"):
        cli.inspect_pose(f)


def test_uv_seam_retained(tmp_path):
    tm = pytest.importorskip("trimesh")
    xyz = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], float)
    original = tm.Trimesh(xyz, [[0, 1, 2], [2, 1, 3]], process=False)
    changed = original.copy()
    changed.vertices[2, 2] = 0.25
    mat = tm.visual.material.PBRMaterial(baseColorTexture=Image.new("RGB", (4, 4), "blue"))
    uv = tm.visual.TextureVisuals(uv=[[0, 0], [1, 0], [0, 1]] * 2, material=mat)
    src = tmp_path / "original.glb"
    split = tm.Trimesh(
        original.triangles.reshape(-1, 3), np.arange(6).reshape(2, 3), visual=uv, process=False
    )
    split.export(src)
    transfer_texture(src, original, changed, tmp_path / "out.glb")
    with pytest.raises(ValueError, match="face order"):
        transfer_texture(src, changed, original, tmp_path / "no.glb")


def test_study_requires_exact_independent_review(tmp_path, monkeypatch):
    monkeypatch.setattr("astrally.body.studio.captures.capture", lambda *a, **kw: None)
    for n, name in enumerate(cli.FILES):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        if name.endswith(".png"):
            frame = Image.new("L", (512 if name.startswith("body/") else 1024, 1024), 245)
            frame.paste(n, (10, 10, 100, 100))
            frame.save(path)
        else:
            path.write_bytes(b"fixture")
    save_pose(tmp_path / "pose.npz", standing())
    cli.write(tmp_path / "posture.json", dict(pose_sha256=sha256(tmp_path / "pose.npz")))
    proof = {"result": {"ok": True}}
    cli.write(tmp_path / "preflight.json", dict(connected=True, preflight=proof, fit_proof=proof))

    def pin():
        cli.write(
            tmp_path / "study.json",
            dict(
                version="astrally.character-study/1",
                maker="maker",
                files={n: sha256(tmp_path / n) for n in cli.FILES},
            ),
        )
        return sha256(tmp_path / "study.json")

    digest = pin()
    assert not cli.assess(tmp_path)["ready_for_director"]
    row = dict(
        study_sha256=digest,
        reviewer="maker",
        parts={
            part: dict(status="pass", angles=list(cli.ANGLES), observation=f"Inspected {part}")
            for part in cli.PARTS
        },
    )
    assert not cli.assess(tmp_path, row)["ready_for_director"]
    row["reviewer"] = "independent"
    assert not cli.assess(tmp_path, row)["ready_for_director"]
    from test_face_edges import evidence
    evidence(tmp_path, tmp_path / "look.glb", sha256(tmp_path / "front.png"))
    report = cli.assess(tmp_path, row)
    assert not report["ready_for_director"]
    assert report["blockers"] == ["face-to-face: legacy face evidence lacks verified render passes"]
    monkeypatch.setattr("astrally.production.face_edges.review_blockers", lambda *a, **kw: [])
    report = cli.assess(tmp_path, row)
    assert report["ready_for_director"] and report["director_approval"] == "pending"
    row["parts"]["hair"]["angles"].pop()
    assert not cli.assess(tmp_path, row)["ready_for_director"]
    row["study_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="another revision"):
        cli.assess(tmp_path, row)
    info = PngImagePlugin.PngInfo()
    info.add_text("note", "different bytes, identical image")
    with Image.open(tmp_path / "head/000.png") as im:
        im.save(tmp_path / "head/045.png", pnginfo=info)
    with pytest.raises(ValueError, match="Evidence changed"):
        cli.assess(tmp_path)
    pin()
    with pytest.raises(ValueError, match="duplicate"):
        cli.assess(tmp_path)
