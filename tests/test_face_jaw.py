"""Synthetic, independently specified lower-face boundaries. No studio inputs."""

import json
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.production import face_edges as edges
from astrally.production import face_parts, face_replay
from tools.check_face_glb import resolve


def _reference():
    # A 227-wide rectangle with two ears. Specify the expected line directly.
    parts = {name: np.zeros((528, 320), bool) for name in edges.PARTS}
    parts["face"][380:501, 19:246] = True
    parts["el"][414:441, 9:19] = True
    parts["er"][414:441, 246:256] = True
    parts["head"] = parts["face"] | parts["el"] | parts["er"]
    parts["jaw"][414:500, [19, 245]] = True
    parts["jaw"][500, 19:246] = True
    return parts


def test_jaw_ceiling_and_ear_seams(tmp_path, monkeypatch):
    ref = _reference()
    jaw = ref["jaw"]
    assert jaw.sum() == 399 and jaw[:447].sum() == 66
    labels = ["other", "face", "el", "er"]
    samples = np.zeros((*jaw.shape, 8), np.uint8)
    for i, name in enumerate(labels[1:], 1):
        samples[ref[name]] = i
    ids = {key: f"{0x41010080 + i:08x}" for i, key in enumerate(labels)}
    rgba = np.ones((*jaw.shape, 4), np.float32)
    crypto = np.zeros((*jaw.shape, 16), np.float32)
    crypto[..., 0].view(np.uint32)[:] = samples[..., 0].astype(np.uint32) + 0x41010080
    crypto[..., 1] = 1
    monkeypatch.setattr(face_replay, "read_passes", lambda *_: (ids, rgba, crypto))

    def measure(lines, y, start=None):
        view = dict(camera=dict(y=y))
        if start is not None:
            view["jaw_start_y"] = start
        reg = dict(lines=lines, objects={k: k for k in labels}, views=dict(front=view))
        bits, _ = face_replay._pass(tmp_path, "front", tmp_path, "", reg, "test")
        audit = resolve(samples, labels, y, jaw_start_y=start)
        np.testing.assert_array_equal(bits, edges.pack(audit))
        return edges.compare(jaw, audit["jaw"], line=True, scale=2.5)

    old = measure("geometry", 451.5)
    assert old["precision"] == 1 and old["recall"] == 333 / 399
    assert old["f1"] == pytest.approx(666 / 732) and not old["passed"]
    # Moving only the cut still misses internal seams.
    assert not measure("geometry", 414)["passed"]
    for origin in (380, 451.5, 500):
        new = measure("geometry-face-border/1", origin, 414)
        assert new["ref"] == new["cg"] == 399 and new["f1"] == 1
    assert edges.TARGET == 0.95 and edges.RADIUS == 2
    for delta, passed in [(5, True), (6, False)]:
        shifted = np.roll(jaw, delta, axis=0)
        assert edges.compare(jaw, shifted, line=True, scale=2.5)["passed"] is passed


def _box_registration(root):
    """Exercise both renderers on boxes, with the front specified in _reference."""
    trimesh = pytest.importorskip("trimesh")
    scene = trimesh.Scene()
    material = trimesh.visual.material.PBRMaterial(
        baseColorTexture=Image.new("RGB", (4, 4), "white"), metallicFactor=0, doubleSided=True
    )
    objects = {}

    def box(name, label, size, center):
        mesh = trimesh.creation.box(extents=np.array(size) / 1000)
        mesh.apply_translation(np.array(center) / 1000)
        mesh.visual = trimesh.visual.TextureVisuals(uv=np.zeros((8, 2)), material=material)
        scene.add_geometry(mesh, node_name=name)
        objects[name] = label

    box("face", "face", [227, 121, 60], [0, 11.5, 0])
    box("el", "el", [10, 27, 20], [-118.5, 24.5, 0])
    box("er", "er", [10, 27, 20], [118.5, 24.5, 0])
    names = ["Sclera.R", "Sclera.L", "Iris.R", "Iris.L", "Brow.R", "Brow.L", "Mouth"]
    labels = dict(face_parts.study_features(names), nose="nose", hair="hair")
    for i, (name, label) in enumerate(labels.items()):
        box(name, label, [4, 4, 4], [i * 8 - 32, 88, 0])

    def sampler(doc):
        doc["samplers"] = [{}]
        doc["textures"][0]["sampler"] = 0

    source = root / "boxes.glb"
    source.write_bytes(
        trimesh.exchange.gltf.export_glb(scene, include_normals=True, tree_postprocessor=sampler)
    )
    mask = root / "reference.png"
    Image.fromarray(edges.pack(_reference())).save(mask)
    views = {}
    for i, d in enumerate(edges.ANGLES):
        panel = root / f"{d}.png"
        Image.new("RGBA", (320, 528), (i, 0, 0, 255)).save(panel)
        views[d] = dict(
            panel=dict(file=panel.name, sha256=sha256(panel)),
            crop=[0, 0, 320, 528],
            reference_parts=dict(
                file=mask.name,
                sha256=sha256(mask),
                image_sha256=sha256(panel),
                definition=face_parts.STUDY_DEFINITION,
            ),
            camera=dict(
                yaw=i * 45, pitch=0, roll=0, x=132.5, y=452, pixels_per_mm=1, samples_per_pixel=2.5
            ),
            jaw_start_y=414,
            reviewed=False,
            origin="generated_draft",
            hidden={},
        )
    reg = dict(
        version="astrally.face-registration/1",
        actor="boxes",
        projection="study",
        source=dict(file=source.name, sha256=sha256(source)),
        artwork_sha256=sha256(root / "front.png"),
        frame=1,
        center=[0, 0, 0],
        basis=np.eye(3).tolist(),
        objects=objects,
        part_definition=face_parts.STUDY_DEFINITION,
        lines="geometry-face-border/1",
        views=views,
    )
    path = root / "registration.json"
    path.write_text(json.dumps(reg))
    return path


@pytest.mark.blender
@pytest.mark.parametrize("legacy", [True, False])
def test_box_replay_metal_and_cycles(tmp_path, monkeypatch, legacy):
    from astrally.production import face_native
    from tools.benchmark_face_glb import run
    from tools.check_face_glb import audit

    if "ASTRALLY_FACE_GLB" not in os.environ:
        pytest.skip("Set ASTRALLY_FACE_GLB to the rebuilt Metal executable")
    binary = Path(os.environ["ASTRALLY_FACE_GLB"]).resolve()
    reg = _box_registration(tmp_path)
    if legacy:
        data = read_json(reg)
        data["lines"] = "geometry"
        for view in data["views"].values():
            del view["jaw_start_y"]
        reg.write_text(json.dumps(data))
    monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(reg))
    out = tmp_path / "metal"
    monkeypatch.setenv("PATH", str(binary.parent) + os.pathsep + os.environ["PATH"])
    capture = run(binary.name, out, [reg], "--capture")
    assert capture["engine_sha256"] == sha256(binary)
    run(binary, out, [reg], "--verify")
    audit(reg, out / "0", tmp_path / "review.html")
    metal = read_json(out / "0/record.json")
    manifest = face_replay.capture(reg)
    cpu = edges.evaluate(manifest)
    assert face_native.batch([manifest])["reports"] == [cpu]
    for report in (metal, cpu):
        assert report["diagnostic_only"] and not report["passed"]
        assert set(report["views"]) == set(edges.ANGLES)
        jaw = report["views"]["front"]["jaw"]
        assert jaw["ref"] == 399
        if legacy:
            assert jaw["f1"] == pytest.approx(666 / 732) and not jaw["passed"]
        else:
            assert jaw["cg"] == 399 and jaw["f1"] == 1
        # Front is intentionally a bad reference for a profile.
        assert not report["views"]["left"]["jaw"]["passed"]
    if legacy:
        return
    for d in edges.ANGLES:
        lines = np.fromfile(out / "0" / f"{d}.lines", "<u2").reshape(528, 320)
        direct = edges.unpack(lines)["jaw"]
        with Image.open(tmp_path / "replay" / f"{d}-lines.png") as im:
            cycles = edges.unpack(np.asarray(im))["jaw"]
        assert edges.compare(direct, cycles, line=True, scale=2.5)["f1"] == 1
        if d == "front":
            np.testing.assert_array_equal(direct, _reference()["jaw"])
            np.testing.assert_array_equal(cycles, direct)

    data = read_json(reg)
    data["views"]["right"]["jaw_start_y"] += 1
    invalid = tmp_path / "wrong-start.json"
    invalid.write_text(json.dumps(data))
    monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(invalid))
    with pytest.raises(RuntimeError, match="Reference jaw"):
        run(binary, tmp_path / "invalid", [invalid], "--capture")
