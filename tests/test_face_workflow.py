"""Synthetic protocol probes. Only disposable signers hold private keys here."""

import math
import os
import shutil
from types import SimpleNamespace

import pytest
from PIL import Image
from production_fixture import authorize, fixture

from astrally.face import workflow, workflow_evidence, workflow_proof
from astrally.face.workflow_evidence import Evidence, measure
from astrally.face.workflow_policy import (
    GROUPS,
    LIMITS,
    MAPS,
    METRICS,
    OBSERVATIONS,
    PHASES,
    SIGNALS,
    VIEWS,
    FacePolicy,
    images,
    samples,
)
from astrally.movie.assets import write_json
from astrally.movie.project import read_json, sha256
from astrally.production import gate_evidence, gates

lispect = pytest.mark.skipif(not shutil.which("lispect"), reason="Lispect required")
POLICY = dict(
    version="astrally.face-creation/1",
    humanoit="portrait",
    max_errors=dict.fromkeys(sorted(LIMITS), 300_000),
)
CLOCK = SimpleNamespace(frames=3, fps=24)


def geometry():
    points = {str(i): [i - 4, i % 3 - 1, (i * i) % 7 - 3] for i in range(8)}
    cameras = {}
    for label, angles in VIEWS.items():
        yaw, pitch = map(math.radians, angles)
        refs = {}
        for name, (x, y, z) in points.items():
            u = x * math.cos(yaw) + y * math.sin(yaw)
            v = y * math.cos(yaw) - x * math.sin(yaw)
            scale = 100 / (100 + v * math.cos(pitch) - z * math.sin(pitch))
            refs[name] = [16 + u * scale, 16 - scale * (v * math.sin(pitch) + z * math.cos(pitch))]
        cameras[label] = dict(focal_px=100, distance_mm=100, reference_px=refs)
    return dict(
        cameras=cameras,
        landmarks_mm=points,
        origin_mm=[0, 0, 0],
        vertices={key: int(key) for key in points},
    )


def phase(root, n):
    labels = samples(n, CLOCK.frames)
    source = root / "model.blend"
    source.write_bytes(b"fixture")
    files = {"source": source.name}
    doc = dict(
        phase=PHASES[n - 1],
        source_sha256=sha256(source),
        files=files,
        measurements={},
        observations={k: f"Observation on {k}" for k in OBSERVATIONS[n].split()},
    )
    if n == 1:
        doc["geometry"] = geometry()
        files["preflight"] = "preflight.json"
        write_json(root / "preflight.json", {"fixture": True})
    if n == 3:
        doc["skin_material"] = "Skin"
    if n == 6:
        doc["controls"] = {k: k for k in labels}
    if n == 8:
        files["clip"] = "performance.mp4"
        (root / files["clip"]).write_bytes(b"fixture")
    if n == 10:
        files["gpu_trace"] = "gpu.json"
        write_json(
            root / "gpu.json",
            dict(
                device="Apple test",
                source_sha256=sha256(source),
                frames=[
                    dict(
                        start_ns=i * 10**7,
                        end_ns=(i + 1) * 10**7,
                        resident_bytes=2**20,
                        transferred_bytes=2**20,
                    )
                    for i in range(CLOCK.frames)
                ],
            ),
        )
    for i, key in enumerate(labels):
        row = dict.fromkeys(METRICS[n].split(), 0)
        row.update(dict.fromkeys(SIGNALS.get(n, "").split(), len(labels) - i))
        if n == 10:
            row.update(frame_us=10000, peak_mib=1, bandwidth_mib_s=100)
        doc["measurements"][key] = row
    captures = images(n, labels)
    if n == 3:
        captures += [f"map.{k}" for k in MAPS]
    for i, key in enumerate(captures):
        image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        image.paste((i + 1, n * 10, 100, 255), (2, 2, 30, 30))
        files[key] = f"{n}-{key}.png"
        image.save(root / files[key])
    return doc


def inspect(root, n, doc, cycles=None):
    paths = {k: root / name for k, name in doc["files"].items()}
    return measure(
        n, Evidence.model_validate(doc), paths, CLOCK, FacePolicy(**POLICY), cycles, set()
    )


@pytest.mark.parametrize("n", range(1, 11))
def test_missing_sample_blocks_every_phase(tmp_path, n):
    doc = phase(tmp_path, n)
    doc["measurements"].popitem()
    with pytest.raises(ValueError, match="missing or unexpected"):
        inspect(tmp_path, n, doc)


def test_reject_flags_and_invalid_values(tmp_path):
    doc = phase(tmp_path, 2)
    row = next(iter(doc["measurements"].values()))
    for bad in (False, -1, 1.5, "0", 2**64):
        row["lid_gap_um"] = bad
        with pytest.raises(ValueError):
            Evidence.model_validate(doc)
    row["lid_gap_um"] = 0
    with pytest.raises(ValueError, match="extra_forbidden"):
        Evidence.model_validate(dict(doc, passed=True))
    with pytest.raises(ValueError):
        FacePolicy(**dict(POLICY, max_errors={"ssim": 0}))


@lispect
def test_shared_projection_unique_images_and_worst_view(tmp_path):
    doc = phase(tmp_path, 1)
    checks, _ = inspect(tmp_path, 1, doc)
    assert checks["silhouette_loss_ppm"][0] == 0
    doc["geometry"]["cameras"]["y90_p15"]["reference_px"]["0"][0] += 2
    checks, worst = inspect(tmp_path, 1, doc)
    assert worst["reprojection_ppm"] == "y90_p15"
    with pytest.raises(ValueError, match="reprojection_ppm"):
        workflow_proof.prove(1, 0, 50, 3, checks)
    doc["files"]["y90_p15"] = doc["files"]["y30_p15"]
    with pytest.raises(ValueError, match="Repeated"):
        inspect(tmp_path, 1, doc)


@lispect
def test_one_bad_frame_and_static_channels(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow_evidence, "_media", lambda *a, **kw: dict(flags=[]))
    doc = phase(tmp_path, 8)
    doc["measurements"]["1"]["teeth_penetrations"] = 1
    checks, worst = inspect(tmp_path, 8, doc)
    assert worst["teeth_penetrations"] == "1"
    with pytest.raises(ValueError, match="teeth_penetrations"):
        workflow_proof.prove(8, 7, 3, 3, checks)
    for row in doc["measurements"].values():
        row["viseme"] = 0
    with pytest.raises(ValueError, match="viseme"):
        inspect(tmp_path, 8, doc)


def test_gpu_measurements_come_from_trace(tmp_path):
    doc = phase(tmp_path, 10)
    doc["measurements"]["2"]["frame_us"] = 1
    with pytest.raises(ValueError, match="trace at frame 2"):
        inspect(tmp_path, 10, doc)


@lispect
def test_lispect_denies_skips_and_missing_signers(monkeypatch):
    with pytest.raises(ValueError, match="Lispect rejected"):
        workflow_proof.prove(5, 3, 3, 3, dict.fromkeys(METRICS[5].split(), (1, 1)))
    monkeypatch.setattr(workflow_proof, "roles", lambda n: ["technical"])
    with pytest.raises(ValueError, match="Lispect rejected"):
        workflow_proof.prove(3, 2, 8, 3, dict.fromkeys(METRICS[3].split(), (0, 1)))


@lispect
def test_signed_production_replays_all_ten_phases(tmp_path, monkeypatch):
    import numpy as np

    from astrally.face.gate import DATA
    from astrally.production import model_guard

    # Isolate the real production and face receipt machinery from unrelated boards,
    # scene launches, diagnostics and the local Humanoit installation.
    root = tmp_path
    keys = fixture(root, monkeypatch, method="3d", frames=3)
    project = read_json(root / "production.json")
    project["cast"] = {
        "lead": dict(body="Body", rig="Rig", hands=False, hair_dynamics=False, face=POLICY)
    }
    write_json(root / "production.json", project)
    trust = gates.TRUST_DIRECTORY / "stripes.json"
    write_json(trust, dict(read_json(trust), intent_sha256=gates.contract(root)[1]))
    monkeypatch.setattr(workflow, "preflight", lambda *a: dict(fixture=True))
    monkeypatch.setattr(workflow_evidence, "_media", lambda *a, **kw: dict(flags=[]))
    monkeypatch.setattr(gate_evidence, "inspect_scene", lambda *a, **kw: {})
    original = gate_evidence.validate
    with np.load(DATA / "female.npz", allow_pickle=False) as mesh:
        surface = model_guard.measure(mesh["xyz"].astype(float)[mesh["tri"]])

    def validate(root, plan, trust, stage, evidence, files):
        if stage == 2:
            return original(root, plan, trust, stage, evidence, files)
        proof = dict(frames=3, articulated=["lead"], contacts=["lead"], dynamic_hair=[])
        if 6 <= stage <= 10:
            proof["model_geometry"] = {"Body": dict(surface, frames=3 if stage >= 9 else 1)}
        return proof

    monkeypatch.setattr(gate_evidence, "validate", validate)
    folder = root / "faces/lead"
    folder.mkdir(parents=True)
    for n in range(1, 11):
        write_json(folder / f"{n:02}.json", phase(root, n))
    for stage in range(3, 11):
        write_json(
            root / f"gates/{stage:02}.json",
            dict(files={"source": "model.blend"}, observations={}, art_approved=True),
        )
    for stage in range(1, 6):
        authorize(root, stage, keys)
    with pytest.raises(ValueError, match="01.receipt"):
        gates.check(root, 6, prepare=True)
    for stage, phases in GROUPS.items():
        for n in phases:
            draft = workflow.review(root, "lead", n, prepare=True)
            assert not draft["certified"] and draft["payload"]["lispect"]["obligations"] == 2
            signatures = {
                role: keys[role].sign(msg.encode()).hex() for role, msg in draft["messages"].items()
            }
            if n == 3:
                with pytest.raises(ValueError, match="director signature"):
                    workflow.review(root, "lead", 3, signatures=dict(signatures, director="00"))
                with pytest.raises(ValueError, match="03.receipt"):
                    workflow.review(root, "lead", 4, prepare=True)
            assert not workflow.review(root, "lead", n, signatures=signatures)["certified"]
        assert authorize(root, stage, keys)["proof"]["faces"]["lead"]["phase"] == phases[-1]
    assert gates.check(root, 10)["proof"]["faces"]["lead"]["phase"] == 10
    changed = read_json(folder / "05.json")
    changed["observations"]["brows"] = "changed"
    write_json(folder / "05.json", changed)
    with pytest.raises(ValueError, match="Stale face receipt"):
        gates.check(root, 10)
    del project["cast"]["lead"]["face"]
    write_json(root / "production.json", project)
    with pytest.raises(ValueError, match="intent"):
        gates.check(root, 1)


@pytest.mark.skipif(not os.getenv("ASTRALLY_HUMANOIT_HOME"), reason="Humanoit required")
def test_real_face_preflight(tmp_path):
    pytest.importorskip("mcp")
    result = workflow.preflight(tmp_path, "portrait")
    assert result["connected"] and result["fit_proof"]["result"]["ok"]
    assert result["humanoit"]["vertices"] == 4636


@lispect
def test_one_bad_light_rejects_metal(tmp_path):
    reference = phase(tmp_path, 3)
    cycles = {name: tmp_path / path for name, path in reference["files"].items()}
    metal = phase(tmp_path, 4)
    pixels = Image.open(tmp_path / metal["files"]["back"])
    pixels.paste((255, 255, 255, 255), (2, 2, 30, 30))
    pixels.save(tmp_path / metal["files"]["back"])
    checks, worst = inspect(tmp_path, 4, metal, cycles)
    assert worst["cycles_rgb_mae_ppm"] == "back"
    with pytest.raises(ValueError, match="cycles_rgb_mae_ppm"):
        workflow_proof.prove(4, 3, 8, 3, checks)


@lispect
def test_gpu_uses_unrounded_clock(tmp_path):
    doc = phase(tmp_path, 10)
    path = tmp_path / "gpu.json"
    trace = read_json(path)
    last = trace["frames"][-1]
    last["end_ns"] = last["start_ns"] + 41_666_666
    write_json(path, trace)
    doc["measurements"]["2"].update(frame_us=41_667, bandwidth_mib_s=24)
    checks, _ = inspect(tmp_path, 10, doc)
    assert checks["frame_ns"] == (41_666_666, 41_666_666)
    assert workflow_proof.prove(10, 9, 3, 3, checks)["status"] == "proved"
    last["end_ns"] += 1
    write_json(path, trace)
    with pytest.raises(ValueError, match="deadline"):
        inspect(tmp_path, 10, doc)
