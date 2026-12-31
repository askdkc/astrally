import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from astrally.motion import natupy
from astrally.motion.sway import bake

SOURCE = Path(__file__).resolve().parents[1] / "examples/motion/thorax.json"


def test_profiles():
    for volume in natupy.VOLUMES_ML:
        for condition in natupy.CONDITIONS:
            model = natupy.SwayModel(volume, condition, adult=True)
            moved = model.step(1 / 60, natupy.AT_REST)
            assert len(moved) == 19
            assert max(abs(x) for v in moved.values() for x in v) < 1e-9


@pytest.mark.usefixtures("standalone_install")
def test_cli(tmp_path, monkeypatch, capsys):
    from astrally.cli import main

    out = tmp_path / "result.json"
    args = [
        "astrally",
        "--json",
        "motion",
        "natupy",
        str(SOURCE),
        "--volume",
        "400",
        "--condition",
        "sports",
        "-o",
        str(out),
    ]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit):
        main()
    assert not out.exists()
    args.append("--adult")
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    data = json.loads(out.read_bytes())
    assert report["source_sha256"] == hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    assert report["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert report["frames"] == len(data["displacements_m"]) == 4
    for side in ("L", "R"):
        assert len(data["rest_m"][side]) == 19
        assert any(data["displacements_m"][-1][side]["N3"])
    assert main() == 2


def test_loop(tmp_path):
    source, out = tmp_path / "loop.json", tmp_path / "out.json"
    data = json.loads(SOURCE.read_bytes())
    data["loop"] = True
    source.write_text(json.dumps(data))
    bake(source, out, volume=400, adult=True, softness=1.2, damping=0.8)
    frames = data["frames"]
    drives = natupy.drive_from_poses(
        [f["position"] for f in frames], [f["rotation"] for f in frames], 30, loop=True
    )
    model = natupy.SwayModel(400, "none", adult=True, side="R", softness=1.2, damping=0.8)
    for _ in range(4):
        expected = [
            model.step(1 / 30, d, f.get("arm", 0)) for d, f in zip(drives, frames, strict=True)
        ]
    result = json.loads(out.read_bytes())
    assert [f["R"] for f in result["displacements_m"]] == json.loads(json.dumps(expected))


@pytest.mark.parametrize(
    "change",
    [
        {"adult": False},
        {"volume": 401},
        {"damping": 0},
        {"softness": 3},
    ],
)
def test_invalid_settings(change, tmp_path):
    out = tmp_path / "bad.json"
    with pytest.raises(ValueError):
        bake(SOURCE, out, **({"adult": True, "volume": 400} | change))
    assert not out.exists()


def test_reflected_rotation(tmp_path):
    source = tmp_path / "bad.json"
    data = json.loads(SOURCE.read_bytes())
    data["frames"][1]["rotation"][0][0] = -1
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="right-handed"):
        bake(source, tmp_path / "out.json", volume=400, adult=True)


@pytest.mark.usefixtures("standalone_install")
def test_mcp(tmp_path):
    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    (tmp_path / SOURCE.name).write_bytes(SOURCE.read_bytes())
    server = create_server(tmp_path)
    args = dict(source=SOURCE.name, out="motion.json", volume=400, adult=True)
    response = asyncio.run(server.call_tool("astrally_motion_natupy", args))
    report = json.loads(response[0].text)
    assert report["out"] == "motion.json"
    assert report["sha256"] == hashlib.sha256((tmp_path / "motion.json").read_bytes()).hexdigest()
