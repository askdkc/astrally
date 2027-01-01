"""Character gateway evidence from synthetic registered targets and RGBA captures."""

import json
import shutil
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image
from test_turnaround import _design

from astrally.movie.project import fingerprint, sha256
from astrally.production import board, gateway, studio_character, studio_job, supervision


def revision(root, drift=None):
    art = root / "board/work"
    art.mkdir(parents=True)
    data = _design(art)
    names = data["cast"]["lead"].values()
    board.write_once(art / "board.json", data)
    path = board.freeze(art / "board.json", diagnostic=True)
    spec = studio_job.Studio(
        kind="character",
        artwork=studio_job.Input.pin(path),
        humanoit="portrait",
        timeline=dict.fromkeys(names, 1),
        frames=1,
        fps=24,
        samples=1,
    )
    plan = SimpleNamespace(
        studio=spec,
        stages=spec.stages(),
        profile="general",
        views={k: gateway.View(reference=k + ".png") for k in names},
        references={k + ".png": sha256(art / (k + ".png")) for k in names},
    )
    folder = root / "r000000"
    work = folder / "work"
    frames = work / "frames"
    frames.mkdir(parents=True)
    (folder / "captures").mkdir()
    for key in names:
        with Image.open(art / (key + ".png")) as image:
            if drift and key == "lead-back":
                image.putpixel((48, 48), drift)
            frame = frames / (key + ".png")
            image.save(frame, compress_level=0)
            shutil.copyfile(frame, folder / "captures" / key)
    scene = work / "scene.blend"
    scene.write_bytes(b"test scene identity only")
    dest = work / "scene.blend.fit"
    dest.mkdir()
    result = studio_character._fit(spec, scene, frames, board.checked(path), path, dest)
    board.write_once(work / "studio.json", dict(scene_sha256=sha256(scene), character=result))
    captures = gateway.measure(folder, gateway.views(plan))
    scores = supervision.limits(supervision.policy(plan), 0)
    if drift:
        scores.update({"character_fit": 0, "panel.lead-back": 0})
    files = supervision.files(work)
    inspection = supervision.Inspection(
        evidence=fingerprint(files),
        measurements=scores,
        diagnosis="test fixture",
        panels={k: dict(verdict="pass", observation="checked " + k) for k in names},
    )
    return plan, folder, captures, inspection


def test_every_character_stage_requires_each_panel(tmp_path):
    plan, folder, captures, inspection = revision(tmp_path)
    stages = supervision.policy(plan)
    for i in range(len(stages)):
        required = supervision.limits(stages, i)
        assert all(required.get("panel." + k) == 1000000 for k in plan.views)
    result = studio_character.prove_panels(plan, folder, captures, inspection)
    assert result["lispect"]["status"] == "proved" and len(result["panels"]) == 13
    inspection.panels["lead-left"].verdict = "revise"
    with pytest.raises(ValueError, match="Lispect rejected"):
        studio_character.prove_panels(plan, folder, captures, inspection)
    inspection.measurements["panel.lead-left"] = 0
    studio_character.prove_panels(plan, folder, captures, inspection)
    del inspection.panels["lead-right"]
    with pytest.raises(ValueError, match="coverage"):
        studio_character.prove_panels(plan, folder, captures, inspection)


@pytest.mark.parametrize("pixel", [(241, 150, 60, 255), (240, 150, 60, 254)])
def test_single_pixel_cannot_be_averaged_away(tmp_path, pixel):
    plan, folder, captures, inspection = revision(tmp_path, pixel)
    assert captures["lead-back"]["score"] >= 950000
    result = studio_character.prove_panels(plan, folder, captures, inspection)
    assert result["panels"]["lead-back"] == dict(different_pixels=1, bounds=[48, 48, 49, 49])
    thresholds = supervision.limits(supervision.policy(plan), 0)
    assert not supervision.prove(1, 0, thresholds, inspection.measurements, [], True)[0]
    for name in ("panel.lead-back", "character_fit"):
        forged = inspection.model_copy(deep=True)
        forged.measurements[name] = 1000000
        with pytest.raises(ValueError, match="Lispect rejected"):
            studio_character.prove_panels(plan, folder, captures, forged)


def test_changed_comparison_and_stale_repair_input(tmp_path):
    plan, folder, captures, inspection = revision(tmp_path)
    previous = dict(id=folder.name, files=supervision.files(folder / "work"), captures=captures)
    trial = tmp_path / "trial"
    studio_character.copy_comparison(tmp_path, trial, previous)
    images = []
    packet = dict(repair=dict(revision=folder.name), views=plan.views, issues={"topology": 1})
    feedback = studio_character.repair_feedback(packet, trial, images)
    assert len(images) == 39 and all(path.is_file() for label, path in images)
    assert feedback["issues"] == packet["issues"] and "views" not in feedback
    assert not (trial / "base").exists()
    path = folder / "work/scene.blend.fit/review/lead-left/difference.png"
    Image.new("L", (96, 96), 255).save(path)
    with pytest.raises(ValueError, match="changed difference"):
        studio_character.prove_panels(plan, folder, captures, inspection)
    with pytest.raises(ValueError, match="changed repair"):
        studio_character.copy_comparison(tmp_path, tmp_path / "next", previous)


def test_mcp_character_resume_allows_repair_cycle(tmp_path, monkeypatch):
    import asyncio
    import sys
    from pathlib import Path

    from astrally import mcp
    from astrally.production import ai_team, automatic, host_policy

    marker = tmp_path / "mandatory"
    marker.touch()
    monkeypatch.setattr(host_policy, "GATEWAY_MARKER", marker)
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: Path(sys.executable))
    monkeypatch.setattr(studio_job, "sources", lambda spec: "test-worker")
    plan, *_ = revision(tmp_path)
    project = tmp_path / "job"
    sources = {k: tmp_path / "board/work" / v.reference for k, v in plan.views.items()}
    automatic._new(project, "Create a 3D character.", sources, [], studio=plan.studio)
    budgets = []

    def run(path, pin, out, programs, budget, *, require_gateway):
        assert require_gateway and path == project / "job.json" and sha256(path) == pin
        budgets.append(budget)
        return dict(status="pending", accepted_base=None)

    monkeypatch.setattr(supervision, "run", run)

    async def check():
        server = mcp.create_server(project, global_stdio=True)
        result = await server.call_tool("astrally_gateway", {})
        assert json.loads(result[0].text)["status"] == "pending"

    asyncio.run(check())
    automatic.produce(project, budget=1)
    assert budgets == [10, 1]


def complete_session(role, answer, sources):
    from astrally.production import live_sessions

    events = [
        {"type": "thread.started", "thread_id": str(uuid4())},
        dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(answer))),
        dict(type="turn.completed", usage=dict(input_tokens=1, output_tokens=1)),
    ]
    live_sessions.completed(
        role,
        "\n".join(map(json.dumps, events)),
        "synthetic worker",
        [sha256(p) for p in sources],
        answer,
        sources=sources,
    )


def test_inspector_receives_all_images_and_cannot_substitute_a_duplicate(tmp_path, monkeypatch):

    from astrally.movie.project import read_json
    from astrally.production import ai_team, character_standard, live_sessions, studio_adapter

    plan, folder, captures, inspection = revision(tmp_path, (241, 150, 60, 255))
    shutil.copytree(tmp_path / "board/work", folder / "references")
    work = folder / "work"
    path = work / "studio.json"
    doc = read_json(path)
    doc.update(
        audit=dict(geometry={"pass": True}, rigs={}, fabric={}),
        comparison_fab=dict(passed=True),
    )
    path.write_text(json.dumps(doc))
    board.write_once(work / "recipe.json", {})
    monkeypatch.setattr(character_standard, "references", lambda spec: ({}, []))
    monkeypatch.setattr(studio_adapter, "light_response", lambda folder: True)
    for name in ("left", "right", "rear"):
        shutil.copyfile(folder / "captures/lead-front", work / "frames" / f"light-{name}.png")
    packet = dict(
        operation="measure", stage="sculpt", views=gateway.views(plan), evidence=inspection.evidence
    )
    worker = studio_adapter.Worker("inspector", "fixture", "a" * 64, plan.studio)
    omit = False

    def ask(role, instruction, data, images, schema):
        assert set(schema["properties"]["panels"]["required"]) == plan.views.keys()
        answer = dict(
            editable="pass",
            brief="pass",
            construction="pass",
            technical_limit=False,
            diagnosis="regional test",
            panels=inspection.model_dump()["panels"],
        )
        sources = [p for _, p in images]
        if omit:
            mask = work / "scene.blend.fit/review/lead-back/difference.png"
            sources[sources.index(mask)] = sources[0]
        complete_session(role, answer, sources)
        return answer

    monkeypatch.setattr(ai_team, "ask", ask)
    result = ai_team.worker_run(worker, folder, packet, writable=False)
    assert packet["_sessions"][0]["panel_inputs"]["status"] == "proved"
    measured = supervision.Inspection.model_validate_json(result)
    proof = studio_character.prove_panels(plan, folder, captures, measured)
    assert proof["failed"] == ["lead-back"]
    omit = True
    with pytest.raises(ValueError, match="Lispect rejected"):
        ai_team.worker_run(worker, folder, packet, writable=False)
    assert not live_sessions.active()


def test_resume_repair_and_isolate_redesign(tmp_path, monkeypatch):
    """Script the worker boundary only. Replay real comparisons, signed history and transitions."""
    import base64

    from astrally.movie.project import read_json
    from astrally.production import ai_team, host_policy, live_sessions, studio_adapter

    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/supervision.json")
    trials = [revision(tmp_path / str(i), (241 + i, 150, 60, 255)) for i in range(5)]
    plan = trials[0][0]
    plan.review_key = ai_team.signing_key().public_key().public_bytes_raw().hex()
    plan.blender = None
    plan.task = "Synthetic repair loop"
    plan.model_copy = lambda update: plan
    root = tmp_path / "history"
    shutil.copytree(tmp_path / "0/board", root / "board")
    board.write_once(root / "character-preflight.json", dict(reconstruction={}))
    board.write_once(root / "director-go.json", dict(fixture=True))
    baseline = dict(references=plan.references)
    monkeypatch.setattr(gateway, "board", lambda *args: baseline)
    steps = []

    def run(worker, folder, packet, writable):
        role = worker.role
        if writable:
            i = len(steps)
            steps.append(packet["strategy"])
            if i in (0, 4):
                assert "repair" not in packet and not (folder / "comparison").exists()
                if i == 4:
                    assert role == "designer" and "diagnosis" not in packet
            else:
                assert packet["repair"]["revision"] == f"r{i - 1:06}"
                assert packet["repair"]["differences"]["lead-back"]["different_pixels"] == 1
                assert len(list((folder / "comparison").glob("*/*.png"))) == 39
            shutil.copytree(trials[i][1] / "work", folder / "work", dirs_exist_ok=True)
            images = [
                (k, folder / "references" / v["reference"]) for k, v in packet["views"].items()
            ]
            studio_character.repair_feedback(packet, folder, images)
            answer = {}
        elif packet["operation"] == "capture":
            return json.dumps(
                dict(
                    evidence=packet["evidence"],
                    captures={
                        k: base64.b64encode(
                            (folder / "work/frames" / (k + ".png")).read_bytes()
                        ).decode()
                        for k in packet["views"]
                    },
                )
            )
        else:
            assert role == "inspector"
            answer = trials[len(steps) - 1][3].model_dump()
            answer["measurements"] = {k: answer["measurements"][k] for k in packet["thresholds"]}
            views = {k: v["reference"] for k, v in packet["views"].items()}
            images = ai_team._pairs(folder, views) + studio_adapter.comparisons(folder, views)
        complete_session(role, answer, [p for _, p in images])
        return json.dumps(answer)

    monkeypatch.setattr(studio_adapter.Worker, "run", run)
    workers = {
        role: studio_adapter.Worker(role, plan.task, plan.review_key, plan.studio)
        for role in ai_team.ROLES
    }

    def drive(budget):
        return supervision.drive(
            root,
            plan,
            supervision.policy(plan),
            workers,
            lambda: None,
            dict(workflows=["fixture"], sandbox="fixture"),
            {"fixture": True},
            {},
            tmp_path,
            budget,
            baseline,
        )

    assert drive(2)["status"] == "pending"
    result = drive(3)
    assert steps == [
        "baseline",
        "diagnose_repair",
        "compare",
        "alternative",
        "independent_redesign",
    ]
    assert result["status"] == "pending" and result["accepted_base"] is None
    assert result["next"] == "targeted"
    assert drive(0) == result
    for row in sorted(root.glob("r*/result.json")):
        saved = read_json(row)
        assert saved["character_check"]["failed"] == ["lead-back"]
        live_sessions.check(saved["sessions"], [saved["sessions"][0]["role"], "inspector"])
