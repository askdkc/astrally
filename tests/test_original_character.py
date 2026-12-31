"""One-shot dispatch is distinct from operator-managed project registration."""

import json
import shutil
import sys
from pathlib import Path

import pytest

from astrally.production import (
    ai_team,
    automatic,
    design_model,
    host_policy,
    one_shot,
    studio_job,
    studio_master,
    supervision,
)


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host" / "supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    monkeypatch.setattr(ai_team, "executable", lambda: Path(sys.executable))
    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(studio_job, "binary", lambda name: Path(sys.executable))
    return tmp_path / "new"


TASK = "Create an original adult character for an editable design."


def test_rejection_stops_before_geometry(session, monkeypatch):
    def reject(*args, **kwargs):
        raise ValueError("Independent artwork veto")

    monkeypatch.setattr(studio_master, "prepare", reject)
    with pytest.raises(ValueError, match="veto"):
        automatic.produce(session, task=TASK, one_shot=True)
    plan, pin = one_shot.authorize(session)
    assert plan.studio.layered_mouth and plan.studio.drafting
    assert not (session / "model").exists() and not host_policy.USER_REGISTRY.exists()
    assert (session / "history/contract.json").is_file()
    with pytest.raises(ValueError, match="Register"):
        supervision.run(
            session / "job.json", pin, session / "history", None, 1, require_gateway=True
        )
    with pytest.raises(ValueError, match="Resume"):
        automatic.produce(session, task=TASK, one_shot=True)
    copy = session.with_name("moved")
    shutil.copytree(session, copy)
    with pytest.raises(ValueError, match="signature"):
        one_shot.authorize(copy)
    path = session / "job.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(dict(data, task=TASK + " changed")))
    with pytest.raises(ValueError, match="signature"):
        automatic.produce(session, one_shot=True)


def test_linked_or_existing_inputs_cannot_enter(session):
    for option in [
        dict(scene=Path("outside.blend")),
        dict(go="a" * 64),
        dict(rig_go="b" * 64),
        dict(artwork=Path("board.json")),
        dict(sources={"front": Path("existing.png")}),
        dict(engine="blender"),
        dict(prepare_only=True),
    ]:
        with pytest.raises(ValueError, match="One-shot"):
            automatic.produce(session, task=TASK, one_shot=True, **option)
    assert not session.exists()
    session.mkdir()
    (session / host_policy.MARKER).parent.mkdir()
    (session / host_policy.MARKER).write_text("{}")
    with pytest.raises(ValueError, match="Host-supervised"):
        automatic.produce(session / "another", task=TASK, one_shot=True)


def test_design_requires_native_coverage(tmp_path):
    with pytest.raises(ValueError, match="direction"):
        design_model.evidence(tmp_path, dict(captures={}))


def test_one_shot_handoff_pinned_and_no_interactive_input(session, monkeypatch):
    """The host owns the transition; no approval or renderer response is fabricated here."""
    calls = []

    def hold(*args, **kwargs):
        calls.append("art")
        assert kwargs["budget"] == 2
        return dict(status="pending", next="fresh_master", art_approved=False)

    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("interactive input"))
    monkeypatch.setattr(studio_master, "prepare", hold)
    assert automatic.produce(session, task=TASK, one_shot=True, budget=2)["status"] == "pending"
    assert automatic.produce(session, one_shot=True, budget=2)["next"] == "fresh_master"
    assert calls == ["art", "art"] and not (session / "model").exists()

    def handoff(*args, **kwargs):
        return dict(status="awaiting_sheet", art_approved=False, master="missing.json")

    monkeypatch.setattr(studio_master, "prepare", handoff)
    assert automatic.produce(session, one_shot=True, through_art=True)["status"] == "awaiting_sheet"

    def build(project, plan, result, check):
        check()
        assert plan.task == TASK and project == session and not result["art_approved"]
        raise ValueError("expected Blender entry")

    monkeypatch.setattr(design_model, "build", build)
    with pytest.raises(ValueError, match="expected Blender entry"):
        automatic.produce(session, one_shot=True)
    assert not host_policy.USER_REGISTRY.exists()


def test_design_inspection_uses_the_whole_review():
    images = [f"capture{i}" for i in range(18)]
    review = dict(
        checks=dict.fromkeys(design_model._criteria(images), "pass"), observations="synthetic"
    )
    geometry = {"pass": True, "skipped": [], "errors": []}
    assert design_model._verdict(review, geometry, images)["accepted"]
    geometry["skipped"] = ["floating"]
    assert not design_model._verdict(review, geometry, images)["accepted"]
    geometry["skipped"] = []
    review["checks"]["hair"] = "revise"
    result = design_model._verdict(review, geometry, images)
    assert not result["accepted"] and result["lispect"]["status"] == "proved"
    del review["checks"]["hair"]
    with pytest.raises(ValueError, match="Incomplete"):
        design_model._verdict(review, geometry, images)


def test_native_design_replay_needs_all_16_views(tmp_path):
    from PIL import Image

    from astrally.production.board import TURNAROUND

    angles = {
        f"{group}-{key}": dict(projection="ORTHO", yaw=value % 360)
        for group in ["head", "body"]
        for key, value in TURNAROUND.items()
    }
    for i, name in enumerate([*angles, "portrait", "figure"]):
        im = Image.new("RGBA", (64, 64), (210, 220, 210, 255))
        im.paste((41, i, 82, 255), (20, 14, 40, 52))
        im.save(tmp_path / (name + ".png"))
    objects = {
        k: dict(vertices=10)
        for k in ["Iris.L", "Iris.R", "Anatomy", "Anatomy.eye.L", "Anatomy.eye.R"]
    }
    fibers = {
        f"{kind}.{side}": dict(strands=20, tapered=True)
        for kind in ("Upper lashes", "Lower lashes")
        for side in ("L", "R")
    }
    for side in ("L", "R"):
        fibers[f"Locks.{side}.0"] = dict(strands=150, tapered=True)
    report = dict(objects=objects, fibers=fibers, captures=angles)
    images, proof = design_model.evidence(tmp_path, report)
    assert len(images) == 18 and proof["status"] == "proved"
    angles["head-left"]["yaw"] = 90
    with pytest.raises(ValueError, match="projection"):
        design_model.evidence(tmp_path, report)
    angles["head-left"]["yaw"] = 270
    fibers["Upper lashes.L"]["tapered"] = False
    with pytest.raises(ValueError, match="Lispect rejected"):
        design_model.evidence(tmp_path, report)
    del fibers["Lower lashes.R"]
    with pytest.raises(ValueError, match="lashes"):
        design_model.evidence(tmp_path, report)


def test_parallel_draws_only_consume_finished_inputs(tmp_path, monkeypatch):
    from threading import Barrier
    from types import SimpleNamespace

    from PIL import Image
    from test_character_supervision import complete_session

    from astrally.production import character_standard, live_sessions

    barrier = Barrier(3, timeout=8)
    plan = SimpleNamespace(
        studio=SimpleNamespace(automatic_design=True, layered_mouth=True), references={}, task=TASK
    )
    order = [
        "a_front_portrait",
        "a_three_quarter_portrait",
        "b_front_portrait",
        "a_front",
        "b_three_quarter_portrait",
        "a_three_quarter",
        "b_front",
        "b_three_quarter",
    ]
    monkeypatch.setattr(character_standard, "profiles", lambda: {})
    monkeypatch.setattr(character_standard, "handoff", lambda: {})

    def draw(role, prompt, data, guides, schema, *, illustration=None):
        if illustration is None:
            complete_session(role, {"layout": True}, [p for _, p in guides])
            return {
                key: dict(
                    top_y=15,
                    chin_y=340 if "portrait" in key else 108,
                    neck_base_y=(402 if "portrait" in key else 129)
                    + (3 if "quarter" in key else 0),
                    join_y=360 if "portrait" in key else 117,
                )
                for key in data["panels"]
            }
        key = illustration.parent.name
        index = order.index(key)
        sources = [p for _, p in guides]
        assert all(p.is_file() and p.stem in order[:index] for p in sources)
        if 0 < index < 7:
            barrier.wait()
        full = key in studio_master.PAIRS
        im = Image.new("RGB", (400, 600), (210, 126 + index, 92))
        im.paste(
            (0, 255, 255),
            (186 if full else 164, 80 if full else 270, 214 if full else 236, 83 if full else 274),
        )
        im.save(illustration)
        complete_session(role, {"key": key}, sources)

    monkeypatch.setattr(ai_team, "ask", draw)
    with live_sessions.collect() as calls:
        images, refs = studio_master._draw(plan, tmp_path, tmp_path)
    assert not refs and len(images) == 8
    live_sessions.check(calls, ["designer"] * 9)
    assert [call["images"] for call in calls] == [0, 1, 1, 1, 2, 2, 2, 3, 8]
    from astrally.production import portrait_layout

    portrait_layout.verify(tmp_path, images)
    result = json.loads((tmp_path / "layout.json").read_text())
    assert result["a_three_quarter"]["overlap"] == 3
    assert result["a_front"]["overlap"] == 0
    assert Image.open(images["a_three_quarter"]).size == (400, 597)
    path = tmp_path / "layout/a_front/head.png"
    Image.new("RGB", (400, 117)).save(path)
    with pytest.raises(ValueError, match="Changed drawing layer"):
        portrait_layout.verify(tmp_path, images)


def test_neck_placement_requires_real_allowance():
    from astrally.production import portrait_layout

    rows = {
        "front": dict(top_y=10, chin_y=210, neck_base_y=254, join_y=227),
        "angle": dict(top_y=12, chin_y=212, neck_base_y=306, join_y=230),
    }
    with pytest.raises(ValueError, match="allowances"):
        portrait_layout._placement(rows, rows.keys())
    rows["angle"]["join_y"] = 200
    with pytest.raises(ValueError, match="landmarks"):
        portrait_layout._placement(rows, rows.keys())


@pytest.mark.parametrize("stroke", [20, 55])
def test_figure_mouth_tracks_portrait_not_marker(tmp_path, stroke):
    from PIL import Image

    from astrally.production import mouth_layer, portrait_layout

    key = "a_three_quarter"
    detail = key + "_portrait"
    rows = {key: dict(top_y=31, chin_y=254), detail: dict(top_y=85, chin_y=885)}
    panels = tmp_path / "layers"
    folder = panels / key
    (panels / detail).mkdir(parents=True)
    (panels / detail / "mouth.json").write_text('{"left":410,"right":560}')
    folder.mkdir()
    base = Image.new("RGB", (896, 1536), (218, 161, 142))
    base.paste((0, 255, 255), (401 - stroke // 2, 223, 401 - stroke // 2 + stroke, 226))
    base.save(folder / "base.png")
    width = portrait_layout._width(tmp_path, key, rows)
    assert width == 42
    mouth_layer.draw(
        folder / "base.png",
        tmp_path / (key + ".png"),
        portrait=False,
        oblique=True,
        measured_width=width,
    )
    record = json.loads((folder / "mouth.json").read_text())
    assert record["right"] - record["left"] == 42
    assert mouth_layer.verify(tmp_path, [key])["status"] == "proved"


def test_neck_layer_transition_preserves_jaw_and_closure():
    import numpy as np
    from PIL import Image

    from astrally.production import portrait_layout

    marks = dict(top_y=120, chin_y=905, neck_base_y=1032, join_y=916)
    rows = np.clip(120 + np.arange(1100) - 905, 0, 255).astype("uint8")
    img = np.broadcast_to(rows[:, None, None], (1100, 90, 3)).copy()
    img[1032:] = [128, 0, 0]
    upper, lower, canvas = portrait_layout._assemble(Image.fromarray(img), marks, 28)
    rgb = np.asarray(canvas)
    assert np.array_equal(rgb[:906], img[:906])
    assert np.array_equal(rgb[1004:], img[1032:])
    assert np.max(np.abs(np.diff(rgb[905:999, :, 0].astype(int), axis=0))) <= 3
    assert upper.mode == "RGBA" and lower.mode == "RGB"


@pytest.mark.parametrize(("middle", "yaw"), [(22, 35), (38, -35), (30, None)])
def test_camera_follows_measured_face_direction(tmp_path, middle, yaw):
    from test_character_art import add_test_reviews
    from test_turnaround import _design

    master, _, _ = add_test_reviews(tmp_path, _design(tmp_path))
    points = dict(
        top_y=4,
        chin_y=34,
        neck_base_y=41,
        face_x=[14, 46],
        shoulder_x=[6, 54],
        mouth=[[24, 27], [30, 27], [36, 27]],
    )
    oblique = dict(points, mouth=[[middle - 5, 27], [middle, 27], [middle + 5, 27]])
    master["portrait"] = dict(oblique="front_left", front=points, three_quarter=oblique)
    (tmp_path / "master.json").write_text(json.dumps(master))
    targets = [
        ("master " + key, tmp_path / master["candidates"][master["selected"]][key]["file"])
        for key in ("front", "three_quarter")
    ]
    if yaw is None:
        with pytest.raises(ValueError, match="Ambiguous"):
            design_model.comparison_views(tmp_path, targets)
    else:
        result = design_model.comparison_views(tmp_path, targets)
        assert result["master front"]["yaw"] == 0
        assert result["master three_quarter"]["yaw"] == yaw


def test_independent_construction_uses_only_approved_art_and_task(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PIL import Image
    from test_character_art import add_test_reviews
    from test_turnaround import _design

    data, _, _ = add_test_reviews(tmp_path, _design(tmp_path))
    points = dict(
        top_y=4,
        chin_y=17,
        neck_base_y=19,
        face_x=[14, 46],
        shoulder_x=[6, 54],
        mouth=[[23, 14], [30, 14], [37, 14]],
    )
    data["portrait"] = dict(oblique="front_left", front=points, three_quarter=points)
    inputs = []
    for key in ("master", "detail-master"):
        (tmp_path / (key + ".json")).write_text(json.dumps(data))
        for angle in ("front", "three_quarter"):
            name = key + " " + angle
            path = tmp_path / (name + ".png")
            Image.new("RGB", (60, 90)).save(path)
            inputs.append((name, path))
    response = dict(
        sole_y=84,
        hem=22,
        waist=12,
        part_x=35,
        local="detail",
        rebuild="proportions",
        alternative="shell",
        preservation="check each camera",
        brief="independent",
    )

    def ask(role, instruction, payload, images, schema):
        assert role == "designer"
        assert payload == {"task": TASK}
        assert images == inputs
        return response

    monkeypatch.setattr(ai_team, "ask", ask)

    def run():
        return design_model.reconstruction(SimpleNamespace(task=TASK), inputs, tmp_path)

    assert run()["head"] == pytest.approx(13 / 80)
    assert run()["part"] == pytest.approx(5 / 32)
    for key, bad in (
        ("waist", 0),
        ("hem", 71),
        ("sole_y", 90),
        ("part_x", 51),
        ("alternative", " "),
    ):
        old = response[key]
        response[key] = bad
        with pytest.raises(ValueError, match="independent"):
            run()
        response[key] = old


def test_exhausted_design_needs_new_geometry_source():
    pins = design_model._sources()
    assert not design_model._new_geometry(pins, dict(pins))
    assert not design_model._new_geometry(pins, {**pins, "production/design_model.py": "f" * 64})
    for part in ("face", "hair", "blender", "costume"):
        name = "production/_design_" + part + ".py"
        assert name in pins
        assert design_model._new_geometry(pins, {**pins, name: "f" * 64})
