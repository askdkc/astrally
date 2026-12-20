"""Exercise the actual publication boundaries with disposable test media."""

import pytest
from test_movie_release import example_form, stage
from test_movie_workflow import cli, ffmpeg
from test_movie_workflow import project as project

from astrally.movie.assets import write_json
from astrally.movie.project import read_json


@ffmpeg
def test_playback_alone_cannot_publish(project):
    screening = stage(project, read_json(project))
    report = project.parent / "playback.json"
    write_json(report, example_form(screening))
    cli("assemble", project, "--review", report, error="production.json")
    assert not list((project.parent / (project.name + ".work") / "releases").iterdir())


def test_missing_receipts_and_self_approval(tmp_path, monkeypatch):
    from production_fixture import authorize, fixture

    from astrally.production import gates

    keys = fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="01.receipt"):
        gates.check(tmp_path, 2, prepare=True)
    draft = gates.check(tmp_path, 1, prepare=True)
    wrong = keys["artist"].sign(draft["messages"]["director"].encode()).hex()
    with pytest.raises(ValueError, match="director signature"):
        gates.check(tmp_path, 1, signatures={"director": wrong})
    assert not gates.receipt(tmp_path, 1).exists()
    assert not authorize(tmp_path, 1, keys)["certified"]
    trust = gates.TRUST_DIRECTORY / "stripes.json"
    data = read_json(trust)
    data["roles"]["visual"]["public_key"] = data["roles"]["artist"]["public_key"]
    write_json(trust, data)
    with pytest.raises(ValueError, match="independent"):
        gates.check(tmp_path, 1)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request", "Make a test."),
        ("method", "3d"),
        ("requirements", {"change": "Simplify"}),
        ("frames", 10),
        ("cast", {"lead": {"body": "Body", "hands": True, "hair_dynamics": True}}),
    ],
)
def test_downgrade_or_prompt_rewrite(tmp_path, monkeypatch, field, value):
    from production_fixture import authorize, fixture

    from astrally.production import gates

    keys = fixture(tmp_path, monkeypatch)
    authorize(tmp_path, 1, keys)
    path = tmp_path / "production.json"
    write_json(path, {**read_json(path), field: value})
    with pytest.raises(ValueError, match="intent"):
        gates.check(tmp_path, 1)


def test_discovery_and_replay(tmp_path, monkeypatch):
    from production_fixture import authorize, fixture

    from astrally.production import gates

    keys = fixture(tmp_path, monkeypatch)
    authorize(tmp_path, 1, keys)
    authorize(tmp_path, 2, keys)
    folder = tmp_path / "prototypes"
    folder.mkdir()
    asset = folder / "hand.blend"
    asset.write_bytes(b"new available hand prototype")
    with pytest.raises(ValueError, match="every discovered"):
        gates.check(tmp_path, 2)
    asset.rename(tmp_path / "hand.blend")
    path = gates.receipt(tmp_path, 2)
    data = read_json(path)
    data["payload"]["previous"] = "0" * 64
    write_json(path, data)
    with pytest.raises(ValueError, match="Stale"):
        gates.check(tmp_path, 2)


def test_art_rejection_blocks_modeling_and_technical_pass_cannot_grant_art(tmp_path, monkeypatch):
    from production_fixture import authorize, fixture, populate

    from astrally.production import gates
    from astrally.production.reconstruct import reconstruct

    keys = fixture(tmp_path, monkeypatch)
    recipe = tmp_path / "recipe.json"
    write_json(recipe, {"synthetic": True})
    populate(tmp_path, recipe, recipe, recipe)
    for n in range(1, 4):
        authorize(tmp_path, n, keys)
    path = tmp_path / "gates/04.json"
    master = read_json(path)
    write_json(path, dict(master, art_approved=False))
    with pytest.raises(ValueError, match="art_approved"):
        reconstruct(tmp_path / "art.lock.json", None, tmp_path / "model")
    assert not (tmp_path / "model").exists()
    write_json(path, master)
    for n in range(4, 11):
        authorize(tmp_path, n, keys)
    review = tmp_path / "gates/11.json"
    write_json(review, dict(read_json(review), verdicts={"technical_integrity": "pass"}))
    with pytest.raises(ValueError, match="separate passing"):
        gates.check(tmp_path, 11, prepare=True)
    (tmp_path / "pattern.ora").write_bytes(b"replacement")
    with pytest.raises(ValueError, match="OpenRaster"):
        gates.check(tmp_path, 10)


@ffmpeg
def test_finish_publishes_signed_bytes_only(tmp_path, monkeypatch):
    import subprocess

    from production_fixture import authorize, fixture, populate
    from test_finish import fixture as finish_recipe

    from astrally.finish import delivery, render
    from astrally.movie.project import sha256
    from astrally.production import gates

    recipe = finish_recipe(tmp_path, "24")
    keys = fixture(tmp_path, monkeypatch, 320, 180, 12)
    take = tmp_path / "take"
    package = tmp_path / "candidate"
    preview = tmp_path / "preview.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x90:r=24:d=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            str(preview),
        ],
        check=True,
    )
    cut = package / "prores-hq.mov"
    populate(
        tmp_path,
        recipe,
        preview,
        cut,
        masters={"master": "take/report.json", "package": "candidate/report.json"},
    )
    path = tmp_path / "gates/10.json"
    data = read_json(path)
    for n in ["tone.wav", *(f"{i}.png" for i in range(9))]:
        data["files"][n] = n
    write_json(path, data)
    with pytest.raises(ValueError, match="01.receipt"):
        render.run(recipe, take)
    assert not take.exists()
    for n in range(1, 12):
        authorize(tmp_path, n, keys)
    render.run(recipe, take)
    delivery.candidate(take, package, ["prores-hq"])
    authorize(tmp_path, 12, keys)
    dest = tmp_path / "published"
    with pytest.raises(ValueError, match="13.receipt"):
        delivery.run(take, dest, ["prores-hq"])
    assert not dest.exists()
    path = tmp_path / "gates/13.json"
    data = read_json(path)
    write_json(path, {**data, "files": {"cut": "preview.mov"}})
    with pytest.raises(ValueError, match="exact rendered cut"):
        gates.check(tmp_path, 13, prepare=True)
    write_json(path, data)
    authorize(tmp_path, 13, keys)
    assert delivery.run(take, dest, ["prores-hq"])["certified"]
    assert sha256(dest / cut.name) == sha256(cut)
    assert delivery.verify(take, dest)["certified"]
    (tmp_path / "0.png").write_bytes(b"altered")
    with pytest.raises(ValueError, match="Stale"):
        gates.check(tmp_path)
    with pytest.raises(ValueError, match="Stale"):
        delivery.verify(take, dest)


def test_lispect_rejects_technical_only_policy_and_skipped_stage(tmp_path, monkeypatch):
    from production_fixture import fixture

    from astrally.production import gate_proof, gates

    fixture(tmp_path, monkeypatch)
    program = gates.check(tmp_path, 1, prepare=True)["payload"]["lispect"]
    assert gate_proof.verify(program, 1)["obligations"] == 2
    for mutation in (
        program.replace("(+ 0 1)", "(+ 1 1)"),
        program.replace("(logand available 1) 1", "(logand available 256) 256", 1),
    ):
        assert mutation != program
        with pytest.raises(ValueError):
            gate_proof.verify(mutation, 1)
    monkeypatch.setenv("LISPECT", str(tmp_path / "missing-compiler"))
    with pytest.raises(FileNotFoundError):
        gates.check(tmp_path, 1, prepare=True)
    assert not gates.receipt(tmp_path, 1).exists()
