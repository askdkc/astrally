"""Muse dialogue handoff, continuous score and sample-accurate preview."""

import shutil
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from astrally.direct import muse, muse_sound
from astrally.finish import render
from astrally.finish.storage import write
from astrally.finish.timeline import pcm
from astrally.finish.voice_preview import Preview
from astrally.movie.project import read_json, sha256

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/muse-video"


@pytest.fixture
def job(tmp_path):
    direction = tmp_path / "direction.json"
    timing = tmp_path / "timing.json"
    shutil.copyfile(EXAMPLE / "sound.json", direction)
    write(timing, dict(read_json(EXAMPLE / "timing.json"), size=[32, 18]))
    return SimpleNamespace(timing=timing, direction=direction, out=tmp_path / "plan")


def test_reuse_voice_and_withhold_offscreen(job):
    script = read_json(job.direction)
    script["references"].insert(0, dict(kind="Audio", asset="room.wav", role="room"))
    script["shots"]["wide"]["beats"][3].update(speaker="Nao", line="あっ")
    write(job.direction, script)
    muse.plan(job)
    wide, close = read_json(job.out / "shots.json")["shots"].values()
    assert [r["tag"] for r in wide["attachments"] if r["kind"] == "Audio"] == [
        "@Audio1",
        "@Audio2",
        "@Audio3",
    ]
    assert wide["prompt"].count("Nao says in the voice of @Audio2") == 2
    assert wide["prompt"].count("間に合う！") == 1
    assert "Ren says in the voice of @Audio3" in wide["prompt"]
    assert "No speech." in close["prompt"] and "ほらね" not in close["prompt"]
    assert "nao-solo.wav" not in str(close["attachments"])
    assert "[150, 185)" in close["brief"]["story_intent"]
    assert "ほらね" in close["brief"]["story_intent"]
    dialogue = Preview.model_validate(read_json(job.out / "dialogue.json"))
    assert [line.voice for line in dialogue.lines] == ["mio", "yamato", "mio", "mio"]
    assert not (job.out / "preview").exists()


def test_audio_copy_requires_one_reference_and_no_extension(job):
    script = read_json(job.direction)
    wide = script["shots"]["wide"]
    wide["copy_audio"] = "sync.wav"
    write(job.direction, script)
    with pytest.raises(ValueError, match="copy_audio"):
        muse.plan(job)
    wide["references"] = [dict(kind="Audio", asset="sync.wav", role="lip timing")]
    write(job.direction, script)
    muse.plan(job)
    shot = read_json(job.out / "shots.json")["shots"]["wide"]
    assert shot["prompt"].endswith("\nCopy the audio from @Audio1 as is.")
    assert "No music" not in shot["prompt"] and len(shot["attachments"]) == 3
    script["shots"]["close"].update(copy_audio="sync.wav", references=wide["references"])
    job.out = job.out.parent / "retry"
    write(job.direction, script)
    with pytest.raises(ValueError, match="copy_audio"):
        muse.plan(job)


@pytest.mark.parametrize("fault", ["cast", "whitespace", "overlap", "end", "score", "orphan"])
def test_reject_bad_cues(job, fault):
    script = read_json(job.direction)
    beats = script["shots"]["wide"]["beats"]
    if fault == "cast":
        del script["voices"]["Ren"]
    if fault == "whitespace":
        script["voices"][" Nao "] = script["voices"]["Ren"]
    if fault == "overlap":
        beats[1]["line_end"] = 63
    if fault == "end":
        beats[1]["line_end"] = 24
    if fault == "score":
        script["score"][-1]["end"] = 241
    if fault == "orphan":
        beats[0]["offscreen"] = True
    write(job.direction, script)
    with pytest.raises(ValueError):
        muse.plan(job)
    assert not job.out.exists()


def _speech(path, samples):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 48000, samples, "NONE", ""))
        out.writeframes(b"\x00\x10" * samples)


def _read(path):
    with wave.open(str(path), "rb") as src:
        assert src.getparams()[:3] == (2, 3, 48000)
        return pcm(src, src.getnframes())[:, 0]


def test_preview_clock_and_overrun(job, monkeypatch):
    write(job.timing, dict(read_json(job.timing), fps="30000/1001"))
    size = 1200
    monkeypatch.setattr(muse_sound, "_say", lambda voice, text, path: _speech(path, size))
    job.preview_sound = True
    muse.plan(job)
    preview = job.out / "preview"
    report = read_json(preview / "report.json")
    assert all(sha256(job.out / k) == v for k, v in report["inputs"].items())
    assert all(sha256(preview / k) == v for k, v in report["outputs"].items())
    assert report["audio"]["samples"] == 384384
    assert np.flatnonzero(_read(preview / "dialogue-preview.wav"))[0] == 38438
    assert report["dry_activity"]["sample_ranges"]["line-24"] == [38438, 39638]
    # Frame 123 maps to round(123 * 48000 * 1001 / 30000), with a zero at attack.
    assert np.flatnonzero(_read(preview / "fx-preview.wav"))[0] == 196997 + 1
    assert all(s["preview_only"] for s in read_json(job.out / "preview-edit.json")["audio"])
    assert not read_json(job.out / "edit.json").get("audio")
    size = 80000
    job.out = job.out.parent / "overrun"
    with pytest.raises(ValueError, match="exceeds dialogue slot"):
        muse.plan(job)
    assert not job.out.exists()


def test_score_only_and_external_stem(job):
    _speech(job.direction.parent / "room.wav", 2000)
    script = read_json(EXAMPLE / "direction.json")
    script["audio"] = [dict(stem="room", path="room.wav", start=0, end=1)]
    script["score"] = [dict(start=0, end=240, instrument="pad", midi=48, gain=0.1)]
    write(job.direction, script)
    job.preview_sound = True
    muse.plan(job)
    path = read_json(job.out / "edit.json")["audio"][0]["path"]
    assert path == read_json(job.out / "preview-edit.json")["audio"][0]["path"]
    assert read_json(job.out / "preview/report.json")["engine"] is None
    music = _read(job.out / "preview/music-preview.wav")
    note = muse_sound.Note(**script["score"][0])
    reference = muse_sound._synthesize(note, 480000, 0, 480000)
    assert np.allclose(music, reference * 0.1, atol=6e-6)


def test_pinned_chibi_take_and_real_proxy(job):
    for package in ("OpenEXR", "cv2", "opentimelineio"):
        pytest.importorskip(package)
    muse.plan(job)
    take = job.voice_take = job.out.parent / "take"
    take.mkdir()
    lines = []
    for line in read_json(job.out / "dialogue.json")["lines"]:
        path = take / (line["id"] + "-scratch.wav")
        _speech(path, (line["end"] - line["start"]) * 2000)
        lines.append(dict(id=line["id"], sha256=sha256(path)))
    write(
        take / "voice-preview.json",
        dict(status="ready", lines=lines, input_sha256=sha256(job.out / "dialogue.json")),
    )
    job.out = job.out.parent / "sound"
    muse.plan(job)
    recipe = job.out / "preview-edit.json"
    with pytest.raises(ValueError, match="only be used"):
        render.run(recipe, job.out.parent / "full")
    for name in ("wide", "close"):
        folder = job.out / "plates" / name
        folder.mkdir(parents=True)
        for n in range(120):
            Image.new("RGB", (32, 18), (n + 1, 100, 40)).save(folder / f"frame-{n:06d}.png")
    out = job.out.parent / "proxy"
    assert render.run(recipe, out, proxy=True)["frames"] == 240
    assert sha256(out / "mix.wav") == sha256(job.out / "preview/mix.wav")
    music = _read(out / "music-preview.wav")
    assert np.any(music[239900:240000]) and np.any(music[240000:240100])
    assert not np.any(music[270000:360000])
    assert np.flatnonzero(_read(out / "fx-preview.wav"))[0] == 246001
    job.out = job.out.parent / "stale"
    _speech(path, 1000)
    with pytest.raises(ValueError, match="Changed voice take"):
        muse.plan(job)
    script = read_json(job.direction)
    script["shots"]["wide"]["beats"][1]["line"] = "別の台詞"
    write(job.direction, script)
    with pytest.raises(ValueError, match="matching"):
        muse.plan(job)
    assert not job.out.exists()
