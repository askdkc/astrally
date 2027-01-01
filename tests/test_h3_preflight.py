import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from astrally import lispect, liteca
from astrally.movie.project import sha256
from astrally.production import h3_preflight as h3
from astrally.scripts.cel_law import tool_path

pytestmark = pytest.mark.skipif(
    not lispect.native_policy(h3.PROGRAM)
    and (
        not shutil.which("z3", path=tool_path()) or not lispect.compiler(trusted_path=tool_path())
    ),
    reason="Lispect and Z3 required",
)


def recipe(tmp_path, filename="shot.json", **options):
    path = tmp_path / filename
    path.write_text(json.dumps({
        "version": "astrally.h3-shot/1", "prompt": "Autumn shade.", **options,
    }))
    return path


def test_positive_direction_and_retry(tmp_path):
    still = dict(subject="The bird", mode="still", action="facing out across the pond")
    direction = dict(
        subject="The figure", mode="direction", action="walks", heading="screen left",
        pace="a steady pace",
    )
    source = recipe(
        tmp_path, backend="comfyui", motion=[still], motion_negatives=["head turns"],
        negative_prompt="plastic skin",
    )
    result = h3.preflight(source)
    assert result["status"] == "ready"
    assert "The bird stays still throughout the shot" in result["prompt"]
    assert result["negative_prompt"] == "plastic skin"
    baseline = tmp_path / "previous.json"
    baseline.write_text(json.dumps(result))

    retry = recipe(
        tmp_path, backend="comfyui", motion=[direction], seed=456,
        observations=["runtime-anomaly", "unexpected-speed"],
    )
    result = h3.preflight(retry, baseline=baseline)
    assert "heading screen left at a steady pace" in result["prompt"]
    assert set(result["changed_inputs"]) == {"prompt", "settings"}
    assert {entry["code"] for entry in result["findings"] if entry["level"] == "block"} == {
        "multi-change-retry", "changed-runtime-retry",
    }
    invalid = recipe(tmp_path, motion=[{**direction, "destination": "the gate"}])
    with pytest.raises(ValueError, match="intentional arrival"):
        h3.preflight(invalid)
    conflict = recipe(tmp_path, motion=[still, {**direction, "subject": still["subject"]}])
    result = h3.preflight(conflict)
    assert result["status"] == "blocked"
    assert result["findings"][0]["code"] == "conflicting-motion"


def test_reference_order_and_review_pins(tmp_path):
    face = tmp_path / "face.png"
    opening = tmp_path / "opening.png"
    Image.new("RGB", (20, 16)).save(face)
    Image.new("RGB", (20, 16)).save(opening)
    face_ref = dict(path=face.name, role="face", subject="Lead", reviewed_sha256=sha256(face))
    first = dict(path=opening.name, role="first-frame", reviewed_sha256=sha256(opening))
    source = recipe(tmp_path, backend="comfyui", references=[first, face_ref])
    report = h3.preflight(source)
    assert report["status"] == "ready"
    assert report["references"][1]["label"] == "Picture 2"
    assert report["prompt"].startswith("Picture 1: opening composition.\nPicture 2: Lead, face")
    batch = tmp_path / "batch.json"
    item = json.loads(source.read_text())
    batch.write_text(json.dumps({"shots": [item, item, {**item, "references": [face_ref, first]}]}))
    grouped = h3.preflight(batch)
    assert grouped["shots"][:2] == [report, report]
    assert grouped["status"] == "blocked"
    assert grouped["shots"][2]["findings"][0]["code"] == "reference-order"

    Image.new("RGB", (20, 16), "red").save(face)
    assert h3.preflight(source)["findings"][0]["code"] == "reference-unreviewed"
    source = recipe(tmp_path, backend="comfyui", references=[dict(
        **{**face_ref, "reviewed_sha256": sha256(face)}, contaminated=True,
    )])
    assert h3.preflight(source)["findings"][0]["code"] == "reference-contaminated"


def test_liteca_checks_the_plan_before_inference(tmp_path, monkeypatch):
    source = recipe(tmp_path, audio_only=True)
    out = tmp_path / "preview.mp4"

    def inference(job):
        pytest.fail("The worker started for an unsupported audio output")

    monkeypatch.setattr(liteca, "_run", inference)
    with pytest.raises(ValueError, match="preflight blocked"):
        liteca.generate(out, model="minimax_h3", shot=source)
    assert not out.exists()

    source = recipe(tmp_path, seed=45, motion=[
        dict(subject="The fish", mode="still", action="sheltering under a stone"),
    ])
    monkeypatch.setattr(liteca, "_missing", lambda model: [])

    def preview(job):
        assert job["seed"] == 45 and "The fish stays still" in job["prompt"]
        Path(job["out"]).write_bytes(b"preview")
        return {"device": "cpu"}

    monkeypatch.setattr(liteca, "_run", preview)
    report = liteca.generate(out, model="minimax_h3", shot=source)
    assert out.read_bytes() == b"preview"
    assert report["preflight"]["visual_review"] == "pending"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg")
@pytest.mark.parametrize(
    ("size", "source_fps", "proxy_fps"),
    [("1024x576", 24, 8), ("320x512", 6, 6)],
)
def test_motion_proxy_preserves_clock_and_display_aspect(tmp_path, size, source_fps, proxy_fps):
    original = tmp_path / "original.mp4"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            f"testsrc2=size={size}:rate={source_fps}:duration=1.5",
            "-c:v", "libx264", str(original),
        ],
        check=True,
    )
    reference = dict(
        path=original.name, role="motion", subject="Lead", reviewed_sha256=sha256(original),
    )
    source = recipe(tmp_path, backend="comfyui", limited_vram=True, references=[reference])
    assert h3.preflight(source)["motion_proxy"]["fps"] == 8
    source = recipe(
        tmp_path, backend="comfyui", limited_vram=True, critical_motion=True,
        references=[reference],
    )
    assert "motion_proxy" not in h3.preflight(source)
    out = tmp_path / "proxy.mp4"
    report = h3.motion_proxy(original, out)
    assert report["height"] == 480 and report["fps"] == f"{proxy_fps}/1"
    assert report["source_frames"] == source_fps * 1.5
    assert report["frames"] == proxy_fps * 1.5
    assert report["duration_seconds"] == report["source_duration_seconds"] == 1.5
    assert sha256(original) == reference["reviewed_sha256"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg")
@pytest.mark.usefixtures("standalone_install")
def test_native_h3_motion_reference_without_external_tools(tmp_path, monkeypatch):
    if not lispect.native_policy(h3.PROGRAM):
        pytest.skip("requires bundled native Lispect")
    video = tmp_path / "motion.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=160x96:rate=24000/1001:duration=1", "-c:v", "libx264", str(video),
        ],
        check=True,
    )
    expected = json.loads(subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=width,height,avg_frame_rate", "-of", "json", str(video),
        ],
        text=True,
    ))["streams"][0]
    tools = tmp_path / "no-tools"
    tools.mkdir()
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setattr(h3, "tool_path", lambda: str(tools))
    assert h3._motion_metadata(video) == expected
    reference = dict(path=video.name, role="motion", subject="Lead", reviewed_sha256=sha256(video))
    shot = recipe(tmp_path, backend="comfyui", limited_vram=True, references=[reference])
    report = h3.preflight(shot)
    assert report["motion_proxy"]["fps"] == 8

    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    server = create_server(tmp_path)
    rows = asyncio.run(server.call_tool("astrally_liteca_h3_preflight", {"source": shot.name}))
    assert json.loads(rows[0].text) == report


@pytest.mark.usefixtures("standalone_install")
def test_cli_preflight_returns_blocked_status(tmp_path, monkeypatch, capsys):
    import sys

    from astrally.cli import main

    source = recipe(tmp_path, audio_only=True)
    monkeypatch.setattr(sys, "argv", ["astrally", "--json", "liteca", "preflight", str(source)])
    assert main() == 1
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


@pytest.mark.usefixtures("standalone_install")
def test_mcp_preflight_checks_project_paths(tmp_path):
    pytest.importorskip("mcp")
    from mcp.server.fastmcp.exceptions import ToolError

    from astrally.mcp import create_server

    source = recipe(tmp_path, audio_only=True)
    server = create_server(tmp_path)

    async def exercise():
        records = await server.call_tool("astrally_liteca_h3_preflight", {"source": source.name})
        assert json.loads(records[0].text)["findings"][0]["code"] == "audio-only"
        with pytest.raises(ToolError, match="relative"):
            await server.call_tool("astrally_liteca_h3_preflight", {"source": "../shot.json"})

    asyncio.run(exercise())
