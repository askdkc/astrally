import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from astrally import tooncrafter as tc


@pytest.mark.usefixtures("standalone_install")
def test_cli_missing_install(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASTRALLY_TOONCRAFTER_HOME", str(tmp_path))
    from astrally.cli import main

    monkeypatch.setattr(sys, "argv", ["astrally", "--json", "tooncrafter", "status"])
    assert main() == 2
    assert "Missing" in json.loads(capsys.readouterr().err)["error"]


def test_status_pins(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRALLY_TOONCRAFTER_HOME", str(tmp_path))
    for name in (
        ".venv/bin/python",
        "scripts/evaluation/inference.py",
        "configs/inference_512_v1.0.yaml",
        tc.CHECKPOINT,
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    with pytest.raises(ValueError, match="unmodified"):
        tc.status()
    digest = hashlib.sha256()
    for name in ("configs/inference_512_v1.0.yaml", "scripts/evaluation/inference.py"):
        digest.update(name.encode() + b"\0" + hashlib.sha256(b"").digest())
    monkeypatch.setattr(tc, "SOURCE_SHA256", digest.hexdigest())
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        tc.status()
    checkpoint = tmp_path / tc.CHECKPOINT
    checkpoint.rename(checkpoint.with_suffix(".ckpt.part"))
    with pytest.raises(ValueError, match="Incomplete ToonCrafter download"):
        tc.status()


def test_interpolate_cli(tmp_path, monkeypatch, capsys):
    start, end, out = (tmp_path / name for name in ("a.png", "b.png", "movie.mp4"))
    for path, color in ((start, "red"), (end, "blue")):
        Image.new("RGB", (16, 10), color).save(path)
    prompt = 'ball rolls "right" & bounces'
    monkeypatch.setenv("ASTRALLY_TOONCRAFTER_HOME", str(tmp_path))
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(tc, "_check_install", lambda home: None)

    def worker(argv, **kwargs):
        assert argv[0] == python and "-I" in argv and prompt not in argv
        assert kwargs["cwd"] == tmp_path
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        job = json.loads(kwargs["input"])
        assert job["prompt"] == prompt and job["steps"] == 5
        assert job["start"] == str(start) and job["end"] == str(end)
        assert not out.exists()
        Path(job["out"]).write_bytes(b"video")
        return subprocess.CompletedProcess(argv, 0, '{"frames":16}', "")

    monkeypatch.setattr(tc.subprocess, "run", worker)
    parser = argparse.ArgumentParser()
    tc.register(parser.add_subparsers())
    args = parser.parse_args(
        [
            "tooncrafter",
            "interpolate",
            str(start),
            str(end),
            "--prompt",
            prompt,
            "--steps",
            "5",
            "-o",
            str(out),
        ]
    )
    args.json = True
    assert args.func(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["frames"] == 16 and result["visual_review"] == "pending"
    assert out.read_bytes() == b"video"
    with pytest.raises(ValueError, match="new .mp4"):
        tc.interpolate(start, end, out, prompt=prompt)


def test_interpolation_failure_preserves_inputs(tmp_path, monkeypatch):
    image = tmp_path / "test.png"
    Image.new("RGB", (32, 20)).save(image)
    original = image.read_bytes()
    out = tmp_path / "take.mp4"

    def fail(job):
        Path(job["out"]).write_bytes(b"partial")
        raise ValueError("decoder failed")

    monkeypatch.setattr(tc, "_run", fail)
    with pytest.raises(ValueError, match="decoder failed"):
        tc.interpolate(image, image, out, prompt="bounce")
    assert image.read_bytes() == original
    assert list(tmp_path.iterdir()) == [image]
    for options in ({"steps": 0}, {"seed": -1}, {"fps": 61}, {"device": "unknown"}):
        with pytest.raises(ValueError, match="Expected|Choose"):
            tc.interpolate(image, image, out, prompt="bounce", **options)


@pytest.mark.usefixtures("standalone_install")
def test_mcp_paths(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    def interpolate(start, end, out, **kwargs):
        assert start == tmp_path / "start.png" and end == tmp_path / "end.png"
        assert out == tmp_path / "new.mp4"
        return {"frames": 16}

    monkeypatch.setattr(tc, "interpolate", interpolate)
    (tmp_path / "start.png").touch()
    (tmp_path / "end.png").touch()
    server = create_server(tmp_path)

    async def exercise():
        args = dict(start="start.png", end="end.png", out="new.mp4", prompt="slow zoom")
        result = await server.call_tool("astrally_tooncrafter", args)
        assert json.loads(result[0].text) == {"out": "new.mp4", "frames": 16}
        from mcp.server.fastmcp.exceptions import ToolError

        for key in ("start", "end", "out"):
            with pytest.raises(ToolError, match="relative"):
                await server.call_tool("astrally_tooncrafter", {**args, key: "../escape"})

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("RUN_TOONCRAFTER") != "1", reason="requires local pinned weights")
def test_local_interpolation(tmp_path):
    import cv2

    for name, x in (("start", 135), ("end", 377)):
        image = Image.new("RGB", (512, 320), "#fef3da")
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 226, 512, 320), fill="#7bbab1")
        draw.ellipse((x - 57, 112, x + 57, 226), fill="#e34428", outline="#492334", width=4)
        draw.ellipse((x - 33, 131, x - 15, 149), fill="#ffdd9c")
        image.save(tmp_path / f"{name}.png")
    output = tmp_path / "test.mp4"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "tooncrafter",
            "interpolate",
            tmp_path / "start.png",
            tmp_path / "end.png",
            "-o",
            output,
            "--prompt",
            "A single red ball rolls smoothly to the right. Fixed camera.",
            "--steps",
            "5",
            "--device",
            "mps",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["sha256"] == tc.WEIGHTS_SHA256 and report["device"] == "mps"
    capture = cv2.VideoCapture(str(output))
    try:
        assert capture.get(cv2.CAP_PROP_FPS) == 8
        frames = []
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            assert frame.shape == (320, 512, 3)
            frames.append(frame)
    finally:
        capture.release()
    assert len(frames) == 16
    assert len({frame.tobytes() for frame in frames}) == 16
    for frame, name in ((frames[0], "start"), (frames[-1], "end")):
        reference = cv2.imread(str(tmp_path / f"{name}.png"))
        assert cv2.absdiff(frame, reference).mean() < 30
