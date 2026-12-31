"""Connection and asset failures must occur before MLX or rasterization."""

import asyncio
import os
import shutil
from types import SimpleNamespace

import pytest

from astrally.face import gate
from astrally.production.host_policy import gateway_required


def test_client_ping_must_precede_inventory(monkeypatch):
    called = []

    async def broken():
        called.append("ping")
        raise ConnectionError("offline")

    monkeypatch.setattr(gate, "inventory", lambda: called.append("inventory"))
    with pytest.raises(ConnectionError):
        asyncio.run(gate.preflight(SimpleNamespace(client_params=object(), send_ping=broken)))
    assert called == ["ping"]
    with pytest.raises(ValueError, match="Initialize"):
        asyncio.run(gate.preflight(SimpleNamespace(client_params=None, send_ping=broken)))
    assert called == ["ping"]


def test_pinned_geometry_is_required(monkeypatch, tmp_path):
    import numpy as np

    original = gate.DATA
    copy = tmp_path / "astrally" / "face" / "data"
    copy.mkdir(parents=True)
    for source, *_ in gate.MESHES.values():
        dest = copy.parents[1] / source
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original.parents[1] / source, dest)
    with np.load(original / "bob.npz") as values:
        xyz = values["xyz"].copy()
        xyz[0, 0] += 0.001
        np.savez(copy / "bob.npz", xyz=xyz, tri=values["tri"], sha256=values["sha256"])
    monkeypatch.setattr(gate, "DATA", copy)
    with pytest.raises(ValueError, match="derived geometry"):
        gate.inventory()


@pytest.mark.skipif(not shutil.which("lispect"), reason="Lispect not installed")
def test_reject_omitted_mesh_and_disconnected_session():
    assets = gate.inventory()
    assert not assets["heads"] and "gym-fitness-ladies" in assets["masters"]
    assert assets["templates"]["bob"]["object"] == "Bob Haircut"
    assert gate.prove(True, assets)["result"]["ok"]
    with pytest.raises(ValueError, match="rejected"):
        gate.prove(False, assets)
    for missing in ("bob", "female"):
        facts = {
            key: dict(points=1000, opaque=900, pixels=0 if key == missing else 50)
            for key in gate.MESHES
        }
        with pytest.raises(ValueError, match="rejected"):
            gate.prove(True, assets, facts)
    with pytest.raises(ValueError, match="rejected"):
        gate.prove(True, assets, {})


def test_humanoit_absent_fails_before_prediction(tmp_path, monkeypatch):
    from astrally.face.fitting import prepare_humanoit

    monkeypatch.delenv("ASTRALLY_HUMANOIT_HOME", raising=False)
    with pytest.raises(ValueError, match="ASTRALLY_HUMANOIT_HOME"):
        prepare_humanoit("female-bob")


@pytest.mark.skipif(
    not os.getenv("ASTRALLY_HUMANOIT_HOME"), reason="Humanoit checkout not supplied"
)
def test_upstream_fit():
    from astrally.face.fitting import prepare_humanoit

    facts, arrays = prepare_humanoit("female-bob")
    assert facts["placement"]["up"] == "z"
    assert 40 <= facts["placement"]["fit"]["scale"] <= 220
    assert arrays["female"].shape == (4636, 3) and arrays["bob"].shape == (15296, 3)
    assert min(facts["active"]) > 0


def test_cli_missing_humanoit_stops_before_out(tmp_path):
    import json
    import subprocess
    import sys

    pytest.importorskip("mcp")
    if not shutil.which("lispect"):
        pytest.skip("Lispect not installed")
    src = tmp_path / "source.png"
    src.write_bytes(b"no image decoding permitted before fitting")
    out = tmp_path / "never-created"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "face-actor",
            str(src),
            "--models",
            str(tmp_path),
            "--profile",
            "female-bob",
            "--humanoit",
            str(tmp_path / "missing-humanoit"),
            "-o",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2 and not out.exists()
    if gateway_required():
        assert "Lispect gateway" in result.stderr
    else:
        assert "missing-humanoit" in json.loads(result.stderr)["error"]


@pytest.mark.skipif(not shutil.which("lispect"), reason="requires Lispect")
def test_bundled_actor_roundtrip(tmp_path):
    import json
    import subprocess
    import sys

    from astrally.face.sample import CHECKPOINT, SAMPLE
    from astrally.movie.project import sha256

    pytest.importorskip("mcp")
    pytest.importorskip("cv2")
    out = tmp_path / "fresh" / "template"
    command = [
        sys.executable,
        "-m",
        "astrally.cli",
        "--json",
        "face-actor",
        "--sample",
        SAMPLE,
        "-o",
        str(out),
    ]
    if gateway_required():
        result = subprocess.run(command, capture_output=True, text=True, timeout=45)
        assert result.returncode == 2 and not out.exists()
        assert "Lispect gateway" in result.stderr
        return
    result = subprocess.run(command, capture_output=True, text=True, timeout=45, check=True)
    report = json.loads(result.stdout)
    assert report["sample"] in gate.inventory()["samples"]
    assert sha256(out / "gaussians.npy") == CHECKPOINT
    assert len(report["rig_channels"]) == 51 and report["audio_sha256"] is None
    assert json.loads((out / "rig.json").read_text())["speech"] is None
    assert len(json.loads((out / "cameras.json").read_text())) == 10
    gate.verify_live(out)
    assert subprocess.run(command, capture_output=True, timeout=30).returncode == 2
    gate.verify_live(out)
