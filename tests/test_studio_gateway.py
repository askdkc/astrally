"""Studio routing and synthetic full-clock Blender integration."""

import os
import wave

import pytest
from PIL import Image

from astrally.production import studio_adapter as adapter
from astrally.production import studio_job as job
from astrally.production import studio_movie as movie


def recipe():
    return dict(
        parts=[
            dict(
                name="calibration",
                shape="cube",
                position=[0, 0, 0],
                rotation=[0, 0, 0],
                size=[1, 1, 1],
                color=[0.12, 0.3, 0.8],
                roughness=0.4,
                metallic=0,
                bevel=0.07,
            )
        ],
        cameras=[dict(name="main", position=[0, -6, 2], target=[0, 0, 0], ortho=4, lens=50)],
        lights=[dict(position=[-3, -4, 4], target=[0, 0, 0], power=600, size=3, color=[1, 1, 1])],
        keys=[
            dict(name="calibration", bone="", frame=i, position=[x, 0, 0], rotation=[0, 0, 10])
            for i, x in [(1, -0.5), (3, 0.5)]
        ],
        background=[0.4, 0.4, 0.4],
    )


def spec(tmp_path):
    audio = tmp_path / "sound.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(12000))
    return job.Studio(
        kind="film",
        frames=3,
        fps=24,
        samples=2,
        timeline={"first": 1, "last": 3},
        audio=job.Input.pin(audio),
    )


@pytest.mark.skipif(os.getenv("RUN_BLENDER") != "1", reason="Requires a desktop session")
def test_blender_clock(tmp_path):
    settings = spec(tmp_path)
    dims = {"first": [128, 96], "last": [128, 96]}
    scene = tmp_path / "scene.blend"
    data = adapter.Recipe.model_validate(recipe()).check(settings, {}).model_dump()
    adapter.blender(settings, "build", tmp_path, recipe=data, size=[128, 96])
    frames = tmp_path / "frames"
    frames.mkdir()
    qa = adapter.blender(
        settings, "render", frames, source=scene, targets=adapter.targets(settings, dims, True)
    )
    assert qa["geometry"]["pass"], qa
    path = tmp_path / "test.mov"
    movie.encode(settings, frames, path)
    proof = movie.verify(settings, frames, path, [128, 96])
    assert proof["changes"] == 2 and proof["frames"] == 3 and proof["lispect"]["status"] == "proved"
    Image.new("RGB", (128, 96)).save(frames / "f0000002.png")
    with pytest.raises(ValueError, match="frame 2"):
        movie.verify(settings, frames, path, [128, 96])
    with pytest.raises(ValueError, match="timing"):
        movie.verify(settings.model_copy(update={"fps": 25}), frames, path, [128, 96])


def test_automatic_route_and_validation(tmp_path):
    assert job.route("Blenderで小道具を作る", "auto") == "blender"
    assert job.route("3Dキャラクター制作", "auto") == "character"
    assert job.route("映画を制作", "auto", frames=3, fps=24) == "film"
    with pytest.raises(ValueError, match="fps"):
        job.route("映画を制作", "auto")
    with pytest.raises(ValueError, match="character|Character"):
        job.configure(
            "character",
            {},
            [],
            scene=None,
            artwork=None,
            humanoit=None,
            audio=None,
            frames=None,
            fps=None,
            samples=32,
        )
    with pytest.raises(ValueError):
        adapter.Recipe.model_validate({**recipe(), "script": "not allowed"})
    with pytest.raises(ValueError, match="Invalid key"):
        r = recipe()
        r["keys"][-1]["frame"] = 4
        adapter.Recipe.model_validate(r).check(spec(tmp_path), {})


@pytest.mark.skipif(
    not (
        os.getenv("ASTRALLY_LIVE_FILM")
        and os.getenv("RUN_BLENDER") == "1"
        and os.getenv("RUN_ASTRALLY_CODEX") == "1"
    ),
    reason="Requires director-authorized film, live Codex and Blender",
)
def test_film_gateway():
    from pathlib import Path

    from astrally.movie.project import read_json
    from astrally.production import automatic, live_sessions, supervision

    project = Path(os.environ["ASTRALLY_LIVE_FILM"]).resolve(strict=True)
    plan = supervision.Plan.model_validate(read_json(project / "job.json"))
    assert plan.studio.kind == "film" and (project / "history/director-go.json").is_file()
    result = automatic.produce(project, budget=7)
    assert result["status"] == "candidate", result
    assert len(result["passed"]) == 3 and result["scores"]["timeline"] == 1000000
    assert set(plan.stages) == {"keyframes", "preview", "cut"}
    sessions = read_json(project / "history/board/lock.json")["sessions"]["calls"]
    for path in sorted((project / "history").glob("r[0-9]*/result.json")):
        sessions.extend(read_json(path)["sessions"])
    live_sessions.check(sessions, [row["role"] for row in sessions])
    assert len(sessions) >= 10 and not result["certified"]
    assert automatic.produce(project) == result


@pytest.mark.skipif(
    os.getenv("RUN_ASTRALLY_CODEX") != "1" or os.getenv("RUN_BLENDER") != "1",
    reason="Requires a live Codex account and a desktop session",
)
def test_blender_ai(tmp_path, monkeypatch):
    from astrally.production import automatic, host_policy

    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "account/supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    source = tmp_path / "scene.blend"
    dims = {"main": [192, 144]}
    setup = job.Studio(kind="blender", frames=1, fps=24, samples=32, timeline={"main": 1})
    template = recipe()
    template["keys"] = []
    template["lights"][0]["power"] = 595
    adapter.blender(setup, "build", tmp_path, recipe=template, size=dims["main"])
    adapter.blender(
        setup, "render", tmp_path, source=source, targets=adapter.targets(setup, dims, False)
    )
    template["lights"][0]["power"] = 600
    adapter.blender(setup, "build", tmp_path, recipe=template, size=dims["main"])
    result = automatic.produce(
        tmp_path / "studio",
        scene=source,
        sources={"main": tmp_path / "main.png"},
        task=(
            "Make an editable Blender calibration scene copy and PNG. One blue beveled cube "
            "on dark gray. Retain the supplied calibration master unchanged with the existing "
            "main camera, no extra objects, lights or keys. This is a rendering pipeline test."
        ),
        samples=32,
    )
    assert result["status"] == "candidate" and result["engine"] == "blender", result
    assert result["scores"]["geometry"] == 1000000 and result["scores"]["view.main"] >= 950000


def test_original_clock_detects_only_middle_error(tmp_path):
    settings = spec(tmp_path)
    frames = tmp_path / "frames"
    frames.mkdir()
    for i in range(1, 4):
        im = Image.new("RGB", (64, 48), (230, 240, 235))
        im.paste((0, 70, 140), (i * 10, 8, i * 10 + 16, 32))
        im.save(frames / f"f{i:07}.png")
    src = tmp_path / "original.mov"
    movie.encode(settings, frames, src)
    settings = settings.model_copy(update={"original": job.Input.pin(src)})
    before = movie.compare_original(settings, frames, True, None)
    assert before["minimum"] >= 950000
    Image.new("RGB", (64, 48), "black").save(frames / "f0000002.png")
    after = movie.compare_original(settings, frames, True, tmp_path / "comparison")
    assert after["minimum"] < 950000 and after["worst"] == 2
    assert (tmp_path / "comparison/difference.png").is_file()


def test_engine_input_pins(tmp_path):
    path = tmp_path / "packed.blend"
    path.write_bytes(b"first")
    pin = job.Input.pin(path)
    assert pin.check() == path
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        pin.check()
    with pytest.raises(ValueError, match="first and last"):
        job.Studio(kind="film", frames=12, fps=24, samples=32, timeline={"first": 1})
