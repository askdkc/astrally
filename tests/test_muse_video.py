"""Check video study, directing handoff and real edit interoperability."""

import json
import shutil
import subprocess
import wave
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from astrally.direct import muse
from astrally.direct.events import Plan, Timeline
from astrally.finish import render
from astrally.finish.storage import write
from astrally.movie.project import read_json, sha256
from astrally.production.director_packet import compile_packet

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/muse-video"


@pytest.fixture
def job(tmp_path):
    for name in ("direction.json", "timing.json"):
        shutil.copyfile(EXAMPLE / name, tmp_path / name)
    return SimpleNamespace(
        timing=tmp_path / "timing.json",
        direction=tmp_path / "direction.json",
        out=tmp_path / "plan",
    )


def test_handoff_and_isolated_retry(job):
    assert muse.plan(job)["frames"] == 240
    report = read_json(job.out / "shots.json")
    wide, close = report["shots"].values()
    assert [r["tag"] for r in wide["attachments"]] == ["@Image1", "@Audio1", "@Image2", "@Video1"]
    assert close["previous_video"] == "wide"
    assert "@Video1" not in close["prompt"] and "previous video" in close["prompt"]
    assert "No speech." in close["prompt"] and "119–120" not in close["prompt"]
    assert "119–120" in close["brief"]["story_intent"]
    assert close["brief"]["beats"][1]["interval"] == ["41/8", "19/2"]
    packet = compile_packet(read_json(job.out / "close.brief.json"))
    assert packet["human_final_approval"] == "pending"
    assert all(h["scope"] == "read_only" for h in packet["handoffs"])
    with pytest.raises(FileExistsError):
        muse.plan(job)
    direction = read_json(job.direction)
    direction["shots"]["close"]["beats"][1].update(speaker="Mika", line="今だ！")
    write(job.direction, direction)
    job.out = job.out.parent / "retry"
    muse.plan(job)
    retry = read_json(job.out / "shots.json")["shots"]
    assert retry["wide"] == wide
    assert "Mika says “今だ！”" in retry["close"]["prompt"]
    assert "No speech" not in retry["close"]["prompt"]


def test_candid_example_keeps_camera_response_and_room_sound_on_one_clock(job):
    job.timing = EXAMPLE / "candid/timing.json"
    job.direction = EXAMPLE / "candid/direction.json"
    assert muse.plan(job)["frames"] == 240
    report = read_json(job.out / "shots.json")
    assert report["human_final_approval"] == "pending"
    shot = report["shots"]["bell"]
    assert [ref["asset"] for ref in shot["attachments"]] == [
        "mechanic.png",
        "handlebar.png",
        "rim.png",
    ]
    sister, brother = read_json(job.out / "sound.json")["lines"]
    assert sister["offscreen"] and sister["text"] not in shot["prompt"]
    assert not brother["offscreen"] and shot["prompt"].count(brother["text"]) == 1
    cues = read_json(job.out / "events.json")["cues"]
    assert [cue["tick"] for cue in cues if cue["kind"] == "contact"] == [72, 204]
    assert [cue["tick"] for cue in cues if cue["kind"] == "sound"] == [0, 36, 72, 108, 204]
    assert [cue["tick"] for cue in cues if "tilt" in cue["note"]] == [84]


def test_fractional_clock(job):
    write(job.timing, dict(read_json(job.timing), fps="24000/1001"))
    muse.plan(job)
    timeline = Timeline(Plan.model_validate(read_json(job.out / "events.json")))
    (contact,) = (e for e in timeline.events if e["kind"] == "contact")
    assert contact["frame"] == 123
    assert contact["seconds"] == str(Fraction(123 * 1001, 24000))
    assert read_json(job.out / "shots.json")["shots"]["close"]["muse_request_notes"]


@pytest.mark.parametrize("fault", ["gap", "beat", "line", "join", "protect", "missing", "first"])
def test_invalid_sequence_does_not_publish(job, fault):
    timing, direction = read_json(job.timing), read_json(job.direction)
    close = direction["shots"]["close"]
    if fault == "gap":
        timing["shots"][1]["start"] += 1
    if fault == "beat":
        close["beats"][-1]["frame"] = 120
    if fault == "line":
        close["beats"][1]["line"] = "Stop!"
    if fault == "join":
        del close["join_check"]
    if fault == "protect":
        close["change"] = direction["protect"]
    if fault == "missing":
        del direction["shots"]["wide"]
    if fault == "first":
        direction["shots"]["wide"]["continue_previous"] = True
    write(job.timing, timing)
    write(job.direction, direction)
    with pytest.raises(ValueError):
        muse.plan(job)
    assert not job.out.exists()


def test_real_finish_cut_and_audio(job):
    for package in ("OpenEXR", "cv2", "opentimelineio"):
        pytest.importorskip(package)
    write(job.timing, dict(read_json(job.timing), size=[32, 18]))
    muse.plan(job)
    for i, name in enumerate(("wide", "close")):
        plates = job.out / "plates" / name
        plates.mkdir(parents=True)
        for n in range(120):
            Image.new("RGB", (32, 18), (n + 1, 100 + i, 40)).save(plates / f"frame-{n:06d}.png")
    for name, n in (("room", 480000), ("thump", 24000)):
        with wave.open(str(job.out / (name + ".wav")), "wb") as dst:
            dst.setparams((1, 2, 48000, n, "NONE", ""))
            dst.writeframes((b"\x00\x40" if name == "thump" else bytes(2)) + bytes(2 * (n - 1)))
    out = job.out.parent / "render"
    result = render.run(job.out / "edit.json", out)
    assert result["frames"] == 240 and not result["unexpected"]
    rows = json.loads((out / "frames.json").read_text())
    assert rows[119]["sources"] == {"wide": 119} and rows[120]["sources"] == {"close": 0}
    with wave.open(str(out / "mix.wav")) as mix:
        assert mix.getnframes() == 480000
        mix.setpos(123 * 2000 - 1)
        assert mix.readframes(1) == bytes(6)
        assert mix.readframes(1) != bytes(6)


def test_audio_origin():
    meta = dict(
        audio={"silence_db": -40, "silence": [dict(start_s=0.05, end_s=0.35)]},
        origin_pts=2,
        video={"time_base": "1/20"},
        decoded_frames=12,
        audio_streams=[dict(start_pts=0, time_base="1/48000")],
    )
    cues = []
    assert muse._silences(meta, Fraction(24), cues)["offset_seconds"] == "-1/10"
    assert cues == [(6, "sound", "Quiet ends")]


@pytest.mark.skipif(not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")), reason="needs FFmpeg")
def test_local_decode_and_cut_exclusion(tmp_path):
    video = tmp_path / "bars.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "32x18",
            "-r",
            "24",
            "-i",
            "pipe:0",
            "-c:v",
            "png",
            str(video),
        ],
        input=b"".join(bytes([i]) * 32 * 18 * 3 for i in (5, 5, 5, 255, 235, 234)),
        check=True,
    )
    out = tmp_path / "study"
    args = SimpleNamespace(
        video=video, out=out, backend="numpy", cut=["1/8"], single_shot=False, threshold=0.3
    )
    assert muse.distill(args)["frames"] == 6
    report = read_json(out / "study.json")
    assert report["source_sha256"] == sha256(video)
    assert report["audio"] is None
    a, b = report["shots"]
    assert a["identical_pairs"] == 2 and a["peak_frame"] is None
    assert b["entry_change"] == 250 and b["peak_frame"] == 4
    assert read_json(out / "timing.json")["shots"][1]["start"] == 3
    assert (out / "reference/storyboard.png").is_file()
