"""Exercise Mirli's loopback protocol and the movie PCM contract without a model."""

import io
import json
import shutil
import sys
import wave
from http.client import HTTPResponse
from pathlib import Path

import pytest

from astrally import cli, music
from astrally.mcp import check_files, guide_lookup
from astrally.movie.audio import validate_wav
from astrally.movie.project import read_json, sha256

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/harbor.music.json"
MODEL = dict(
    id="audiocpp-ace-step",
    name="ACE-Step",
    category="music",
    task="gen",
    provider="local",
    metered=False,
    status="installed",
    max_duration_s=60,
    supports={"lyrics": True, "seed": True},
    license={"name": "MIT"},
    vram_estimate_mb=4000,
)


def server(monkeypatch, audio=b"", model=MODEL):
    calls = []

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 17494)

        def request(self, method, path, body, headers):
            calls.append((method, path, body, headers))
            self.path = path

        def getresponse(self):
            responses = {
                "/api/health": json.dumps(
                    dict(status="ok", version="0.10.0", device="metal")
                ).encode(),
                "/api/models": json.dumps(
                    [model, dict(MODEL, provider="endpoint", id="remote")]
                ).encode(),
                "/api/render": audio,
            }
            data = responses[self.path]
            mime = "audio/wav" if self.path == "/api/render" else "application/json"
            self.raw = (
                f"HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\nContent-Type: {mime}\r\n"
                "X-Soundbox-Sound-Id: sound1\r\nX-Soundbox-Job-Id: job1\r\n\r\n"
            ).encode() + data
            response = HTTPResponse(self)
            response.begin()
            return response

        def makefile(self, mode):
            return io.BytesIO(self.raw)

        def close(self):
            pass

    monkeypatch.setattr(music, "HTTPConnection", Connection)
    return calls


@pytest.mark.usefixtures("standalone_install")
def test_offline_plan(monkeypatch, capsys):
    calls = server(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["astrally", "--json", "music", "plan", str(EXAMPLE)])
    assert cli.main() == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["samples"] == 384000
    assert plan["request"]["duration_s"] == 16
    assert "lyrics" not in plan["request"]
    checked = check_files(ROOT, ["examples/harbor.music.json"])
    assert checked["valid"] and checked["results"][0]["samples"] == plan["samples"]
    assert "astrally music render" in guide_lookup(ROOT, "music", "")
    assert not calls


@pytest.mark.parametrize(
    "changes",
    [
        {"frames": 1, "fps": 29},
        {"frames": 7200},
        {"fade_out_frames": 192},
        {"seed": -1},
        {"prompt": " "},
        {"lyrics": "a" * 4001},
        {"endpoint": "https://example.com"},
        {"fps": True},
    ],
)
def test_bad_cue(changes):
    with pytest.raises(ValueError):
        music.Cue.model_validate({**read_json(EXAMPLE), **changes})


@pytest.mark.parametrize(
    "change",
    [
        {"status": "not_installed"},
        {"provider": "endpoint"},
        {"metered": True},
        {"category": "sfx"},
        {"max_duration_s": 15},
        {"supports": {"seed": True}},
    ],
)
def test_reject_before_generation(change, monkeypatch, tmp_path):
    calls = server(monkeypatch, model={**MODEL, **change})
    cue = music.Cue.model_validate(dict(read_json(EXAMPLE), lyrics="Verse"))
    out = tmp_path / "take"
    monkeypatch.setattr(shutil, "which", lambda name: name)
    with pytest.raises(ValueError):
        music.render(cue, out)
    assert not out.exists() and [c[0] for c in calls] == ["GET", "GET"]


def pcm24(seconds, value=1000000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((2, 3, 44100, 0, "NONE", ""))
        wav.writeframes(value.to_bytes(3, "little") * (44100 * 2 * seconds))
    return buf.getvalue()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="music preparation requires ffmpeg")
@pytest.mark.usefixtures("standalone_install")
def test_render(monkeypatch, tmp_path, capsys):
    audio = pcm24(10)
    calls = server(monkeypatch, audio)
    monkeypatch.setenv("MIRLI_API_TOKEN", "test-token")
    cue = tmp_path / "cue.json"
    cue.write_text(json.dumps(dict(read_json(EXAMPLE), lyrics="夜の港")))
    out = tmp_path / "take"
    monkeypatch.setattr(
        sys, "argv", ["astrally", "--json", "music", "render", str(cue), "-o", str(out)]
    )
    assert cli.main() == 0
    report = read_json(out / "take.json")
    assert report == json.loads(capsys.readouterr().out)
    assert "test-token" not in str(report)
    assert report["review"] == "pending" and report["sound_id"] == "sound1"
    assert report["job_id"] == "job1" and report["license"] == {"name": "MIT"}
    assert (out / "source.wav").read_bytes() == audio
    assert report["music"]["sha256"] == sha256(out / "music.wav")
    validate_wav(out / "music.wav", rate=48000, samples=384000)
    with wave.open(str(out / "music.wav"), "rb") as wav:
        assert wav.readframes(1) == bytes(4)
        wav.setpos(2000)
        assert wav.readframes(1) != bytes(4)
        wav.setpos(383999)
        assert wav.readframes(1) == bytes(4)
    method, path, body, headers = calls[-1]
    assert (method, path) == ("POST", "/api/render")
    assert json.loads(body)["lyrics"] == "夜の港"
    assert "fade_out_frames" not in json.loads(body)
    assert headers["Authorization"] == "Bearer test-token"
    assert cli.main() == 2
    assert "fresh take" in capsys.readouterr().err and len(calls) == 3


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="music preparation requires ffmpeg")
@pytest.mark.parametrize(
    "audio", [b"invalid", pcm24(1), pcm24(10, 0)], ids=["bad", "short", "silent"]
)
def test_unusable_render(monkeypatch, tmp_path, audio):
    server(monkeypatch, audio)
    out = tmp_path / "failed"
    with pytest.raises(ValueError):
        music.render(music.Cue.model_validate(read_json(EXAMPLE)), out)
    assert (out / "source.wav").read_bytes() == audio
    assert not (out / "music.wav").exists() and not (out / "take.json").exists()
    failure = read_json(out / "failure.json")
    assert failure["sound_id"] == "sound1" and failure["error"]
    assert failure["source_sha256"] == sha256(out / "source.wav")
