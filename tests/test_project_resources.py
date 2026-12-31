"""Local artwork survives init, new sessions, plan selection and isolated handoffs."""

import asyncio
import json
import sys
from zipfile import ZipFile

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from PIL import Image

from astrally import cli, mcp
from astrally.movie.project import read_json, sha256
from astrally.production import host_policy as host
from astrally.production import initialization, project_resources, supervision
from astrally.project_instructions import RESOURCES


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "film"
    root.mkdir()
    monkeypatch.setattr(host, "USER_REGISTRY", tmp_path / "config" / "supervision.json")
    monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
    return root


def artwork(root, name):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (12, 16), "navy").save(path)
    return path


def bundle(root):
    path = root / "output" / "originals.zip"
    path.parent.mkdir(exist_ok=True)
    with ZipFile(path, "w") as z:
        z.writestr("art/J.PNG", b"original")
        z.writestr("frames/A01.jpg", b"frame")
        for item in ("../outside.png", "/absolute.png", "__MACOSX/._file.png", "notes.txt"):
            z.writestr(item, b"skip")
    return path


def test_init_and_context_from_below_project(project, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["astrally", *args])
        assert cli.main() == 0
        return json.loads(capsys.readouterr().out)

    key = "output/Muse/art/J.PNG"
    names = [key, "front.jpg", "素材/横 顔.webp", "assets/a.png", "input-preview/plates/A01.png"]
    for name in names:
        artwork(project, name)
    bundle(project)
    draft = dict(version="astrally.supervise/1", references={key: "draft", "../outside.png": "x"})
    (project / "job.draft.json").write_text(json.dumps(draft))
    (project / "AGENTS.md").write_text("Keep this")
    info = run("init", str(project))["project_resources"]
    assert info["images"] == sorted(names)
    assert info["pinned_references"] is None
    assert info["draft_references"] == {"job.draft.json": [key]}
    assert info["archives"] == {"output/originals.zip": ["art/J.PNG", "frames/A01.jpg"]}
    assert not (project / "art").exists()
    run("init", str(project))
    instructions = (project / "AGENTS.md").read_text()
    assert instructions.startswith("Keep this") and instructions.count(RESOURCES) == 1
    monkeypatch.chdir(project / "素材")
    assert run("agent", "context")["project_resources"] == info
    assert run("agent", "context", "--resources-only") == info
    (project / key).unlink()
    artwork(project, "new.png")
    refreshed = run("agent", "context", "--resources-only")
    assert key not in refreshed["images"] and "new.png" in refreshed["images"]
    assert not refreshed["draft_references"]["job.draft.json"]


def test_global_mcp_refresh_and_registration_boundary(project):
    sibling = project.parent / "sibling"
    artwork(sibling, "other.png")
    artwork(project, "reference/a.png")
    (project / "other").symlink_to(sibling)
    (project / "linked.png").symlink_to(sibling / "other.png")
    (project / "broken.zip").write_bytes(b"incomplete")
    (project / "empty.png").touch()
    server = mcp.create_server(project / "reference", global_stdio=True)

    async def context():
        resource = await server.read_resource("astrally://agent/context")
        return json.loads(list(resource)[0].content)

    async def check():
        assert "project_resources" not in await context()
        info = initialization.initialize(project)["project_resources"]
        assert info["images"] == ["reference/a.png"]
        assert info["unavailable"] == ["broken.zip", "empty.png"]
        assert (await context())["project_resources"] == info
        assert "astrally_check" not in {t.name for t in await server.list_tools()}
        first = json.loads((await server.call_tool("astrally_context", {"size": 32000}))[0].text)
        assert mcp.compact(info) in first["text"]
        artwork(project, "b.jpg")
        with pytest.raises(ToolError, match="changed briefing"):
            await server.call_tool("astrally_context", {"cursor": first["next_cursor"]})
        assert "b.jpg" in (await context())["project_resources"]["images"]
        assert project_resources.registered_resources(project.parent) is None
        assert project_resources.registered_resources(sibling) is None
        host.USER_REGISTRY.unlink()
        assert "project_resources" not in await context()

    asyncio.run(check())


@pytest.mark.usefixtures("standalone_install")
def test_only_host_references_reach_workers(project, monkeypatch):
    import tempfile

    from test_quality_supervision import fixture

    # Reproduce a host temporary directory reached through an OS alias.
    temp = project.parent / "temp"
    temp.mkdir()
    alias = project.parent / "tmp-alias"
    alias.symlink_to(temp, target_is_directory=True)
    monkeypatch.setattr(tempfile, "tempdir", str(alias))

    plan, programs = fixture(project)
    image = artwork(project, "plates/lead.png")
    artwork(project, "output/extra.png")
    archive = bundle(project)
    data = read_json(plan)
    data["references"] = {str(p.relative_to(project)): sha256(p) for p in (image, archive)}
    plan.write_text(json.dumps(data))
    pin = sha256(plan)
    out = project / "custom-history"
    info = initialization.initialize(project, plan, pin, out)["project_resources"]
    assert info["images"] == ["output/extra.png", "plates/lead.png"]
    assert info["pinned_references"] == sorted(data["references"])
    assert not info["draft_references"]
    calls = []

    def isolated(program, folder, packet, *, writable):
        assert folder == folder.resolve(strict=True)
        if writable:
            resources = packet["project_resources"]
            assert resources["root"] == "references"
            assert resources["images"] == ["plates/lead.png"]
            assert resources["archives"]["output/originals.zip"] == ["art/J.PNG", "frames/A01.jpg"]
            assert sha256(folder / resources["root"] / "plates/lead.png") == sha256(image)
            assert "extra.png" not in json.dumps(packet)
            calls.append(program.name)
        else:
            assert "project_resources" not in packet
        return supervision.invoke(program, folder, packet)

    monkeypatch.setattr("astrally.production.host_isolation.isolated_run", isolated)
    assert supervision.run(plan, pin, out, programs, 2)["status"] == "pending"
    assert supervision.run(plan, pin, out, programs, 5)["status"] == "candidate"
    assert "designer" in calls and "maker" in calls
    artwork(out, "unused/preview.png")
    assert project_resources.registered_resources(project) == info


def test_review_tracks_bytes_and_select_stays_closed(project, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["astrally", "resources", *args])
        assert cli.main() == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.chdir(project)
    original = artwork(project, "original.png")
    failed = project / "bad.png"
    failed.write_bytes(b"original")
    copy = project / "copy.jpeg"
    copy.write_bytes(failed.read_bytes())
    archive = bundle(project)
    (project / "job.draft.json").write_text(
        json.dumps({"version": "astrally.supervise/1", "references": {"copy.jpeg": "draft"}})
    )
    initialization.initialize(project)
    run("reject", "bad.png", "--reason", "手が崩れた")
    info = project_resources.registered_resources(project)
    assert info["images"] == ["original.png"] and not info["archives"]
    assert info["draft_references"]["job.draft.json"] == []
    assert info["excluded_count"] == 3
    listing = run("list")
    assert listing["decisions"][sha256(copy)]["reason"] == "手が崩れた"
    assert "copy.jpeg" in listing["candidates"]["images"]
    assert archive.exists() and failed.exists()
    run("select", "original.png", "--reason", "正面の基準")
    (project / "new.png").write_bytes(b"later unreviewed render")
    info = project_resources.registered_resources(project)
    assert info["selected"] == info["images"] == ["original.png"]
    original.write_bytes(b"changed")
    info = project_resources.registered_resources(project)
    assert info["selection_active"] and not info["images"]
    selected = next(k for k, v in run("list")["decisions"].items() if v["decision"] == "select")
    run("reset", selected)
    run("reset", "copy.jpeg")
    info = project_resources.registered_resources(project)
    assert not info["selection_active"] and len(info["images"]) == 4
    assert info["archives"]["output/originals.zip"]


@pytest.mark.usefixtures("standalone_install")
def test_rejection_blocks_plan_and_replay(project, monkeypatch):
    from types import SimpleNamespace

    from test_quality_supervision import fixture

    from astrally.production import resource_review

    monkeypatch.chdir(project)
    path, programs = fixture(project)
    source = project / "bad.png"
    source.write_bytes(b"original")
    archive = bundle(project)
    data = read_json(path)
    out = project / "history"
    initialization.initialize(project)
    decision = SimpleNamespace(action="reject", files=["bad.png"], reason="failed")
    resource_review.edit(decision)
    for item in (source, archive):
        data["references"] = {str(item.relative_to(project)): sha256(item)}
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError, match="Rejected resource"):
            initialization.initialize(project, path, sha256(path), out)
    decision.action = "reset"
    resource_review.edit(decision)
    initialization.initialize(project, path, sha256(path), out)
    decision.action = "reject"
    resource_review.edit(decision)
    info = project_resources.registered_resources(project)
    assert info["blocked"] and not info["pinned_references"]
    with pytest.raises(ValueError, match="Rejected resource"):
        supervision.run(path, sha256(path), out, programs, 1)
    assert not out.exists()
    decision.files = ["../bad.png"]
    with pytest.raises(ValueError, match="invalid production file"):
        resource_review.edit(decision)


def test_scratch_images_need_explicit_selection(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    artwork(project, "tmp/a.png")
    artwork(project, "failed/b.png")
    info = initialization.initialize(project)["project_resources"]
    assert info["excluded_count"] == 2 and not info["images"]
    monkeypatch.setattr(
        sys, "argv", ["astrally", "resources", "select", "tmp/a.png", "--reason", "chosen"]
    )
    assert cli.main() == 0
    capsys.readouterr()
    assert "tmp/a.png" in project_resources.registered_resources(project)["selected"]


def test_visual_veto_cannot_promote_a_new_base():
    # First trial protects a partial pass. Higher scores on a rejected second
    # trial must not replace the previous repair base.
    state = dict(
        stage=0,
        scores={},
        passed=[],
        misses={},
        seen=[],
        comparison=0,
        winner=None,
        preferred=None,
        best=None,
    )
    for index, side in enumerate((60, 99)):
        row = dict(
            id=str(index),
            digest=str(index),
            strategy="compare",
            inspection=dict(measurements=dict(front=99, side=side), technical_limit=False),
            review=dict(checks={"naturalness": "revise"}) if index else None,
        )
        supervision.decision(state, row, {"front": 90, "side": 90}, 1)
    assert state["best"] == "0" and state["preferred"]["id"] == "0"
    assert "visual.naturalness" in state["misses"]


@pytest.mark.usefixtures("standalone_install")
def test_reviewed_media_follow_signed_stage_decisions(project, monkeypatch, capsys):
    from test_quality_supervision import fixture

    monkeypatch.chdir(project)
    path, programs = fixture(project)
    data = read_json(path)
    data["stages"]["light"] = {"rim": 90}
    # One genuinely signed visual veto before the first stage passes.
    reviewer = programs["reviewer"]
    reviewer.write_text(
        reviewer.read_text().replace(
            "key = Ed25519PrivateKey",
            'if Path("work/model").read_text() == "1": review["checks"]["whole"] = "revise"\n'
            "key = Ed25519PrivateKey",
        )
    )
    data["programs"]["reviewer"] = sha256(reviewer)
    path.write_text(json.dumps(data))
    out = project / "runs"
    pin = sha256(path)
    initialization.initialize(project, path, pin, out)
    calls = []
    interrupt = True

    def isolated(program, folder, packet, *, writable):
        nonlocal interrupt
        if writable:
            i = packet["trial"]
            calls.append(i)
            if i < 3:
                assert not (folder / "base").exists()
            else:
                assert (folder / "base/model").read_text() == "2"
            (folder / "work/model").write_text(str(i))
            Image.new("RGB", (8, 8), (i, 10, 20)).save(folder / "work/frame.png")
            return ""
        if program.name == "inspector":
            if interrupt:
                interrupt = False
                raise TimeoutError("paused")
            i = int((folder / "work/model").read_text())
            scores = dict.fromkeys(packet["thresholds"], 99)
            if i == 0:
                scores["profile"] = 20
            return json.dumps(
                dict(
                    evidence=packet["evidence"],
                    measurements=scores,
                    diagnosis="Measured the profile",
                )
            )
        return supervision.invoke(program, folder, packet)

    def listing():
        monkeypatch.setattr(sys, "argv", ["astrally", "resources", "list"])
        assert cli.main() == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.setattr("astrally.production.host_isolation.isolated_run", isolated)
    with pytest.raises(TimeoutError):
        supervision.run(path, pin, out, programs, 1)
    copy = project / "earlier.png"
    copy.write_bytes((out / "pending/work/frame.png").read_bytes())
    assert listing()["decisions"][sha256(copy)]["decision"] == "hold"
    assert "earlier.png" not in project_resources.registered_resources(project)["images"]

    result = supervision.run(path, pin, out, programs, 2)
    assert result["accepted_base"] is None
    bad = out / "r000001/work/frame.png"
    with ZipFile(project / "copy.zip", "w") as z:
        z.write(bad, "changed-name.png")
    info = project_resources.registered_resources(project)
    assert not info["images"] and not info["archives"]
    rows = listing()["workflow"]
    assert [r["outcome"] for r in rows] == ["reject", "reject"]
    assert "profile" in rows[0]["reason"] and "whole" in rows[1]["reason"]

    assert supervision.run(path, pin, out, programs, 1)["accepted_base"] == "r000002"
    assert project_resources.registered_resources(project)["selected"] == [
        "runs/r000002/work/frame.png"
    ]
    assert supervision.run(path, pin, out, programs, 1)["status"] == "candidate"
    assert calls == [0, 1, 2, 3]
    assert not listing()["manual"]
    assert [r["outcome"] for r in listing()["workflow"]] == ["reject", "reject", "select", "select"]
    evidence = out / "r000003/result.json"
    row = read_json(evidence)
    row["review"]["observations"]["whole"] = "tampered"
    evidence.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="signature"):
        project_resources.registered_resources(project)


@pytest.mark.usefixtures("standalone_install")
def test_comparison_holds_art_until_winner_and_preserves_originals(project, monkeypatch):
    from test_quality_supervision import fixture

    from astrally.production import resource_review

    plan, programs = fixture(project)
    out = project / "history"
    pin = sha256(plan)
    initialization.initialize(project, plan, pin, out)

    def isolated(program, folder, packet, *, writable):
        result = supervision.invoke(program, folder, packet)
        if writable:
            work = folder / "work"
            (work / "image.png").write_bytes((work / "model").read_bytes())
            (work / "original.png").write_bytes((folder / "references/original").read_bytes())
        return result

    monkeypatch.setattr("astrally.production.host_isolation.isolated_run", isolated)
    assert supervision.run(plan, pin, out, programs, 5)["comparison"] == 2
    job = project_resources.registration(project)[1]
    review, pins, rows = resource_review.effective(project, job)
    assert rows[-1]["outcome"] == "hold"
    assert not review.selected and not review.rejected.intersection(pins.values())
    assert not project_resources.registered_resources(project)["selected"]
    assert supervision.run(plan, pin, out, programs, 2)["accepted_base"] == "r000004"
    info = project_resources.registered_resources(project)
    winner = "history/r000004/work/image.png"
    assert info["reviewed_by_stage"] == {"shape": [winner]}
    assert info["selected"] == [winner]
    assert supervision.run(plan, pin, out, programs, 1)["status"] == "candidate"
    assert project_resources.registered_resources(project) == info
    (project / winner).write_bytes(b"new content")
    with pytest.raises(ValueError, match="Changed revision"):
        project_resources.registered_resources(project)


@pytest.mark.usefixtures("standalone_install")
def test_explicit_source_link_follows_review_and_scopes_worker(project, monkeypatch, capsys):
    from types import SimpleNamespace

    from test_quality_supervision import fixture

    from astrally.production import resource_review

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["astrally", "resources", *map(str, args)])
        assert cli.main() == 0
        return json.loads(capsys.readouterr().out)

    source = project.with_name("film-prep")
    source.mkdir()
    plan, programs = fixture(source)
    out = source / "history"
    pin = sha256(plan)
    initialization.initialize(source, plan, pin, out)
    initialization.initialize(project)
    monkeypatch.chdir(project)
    other = project.with_name("film-unrelated")
    initialization.initialize(other)
    packets = []

    def isolated(program, folder, packet, *, writable):
        if writable:
            if program.parent == source:
                i = packet["trial"]
                Image.new("RGB", (8, 8), (i, 10, 20)).save(folder / "work/plate.png")
            else:
                packets.append(packet["project_resources"])
                assert sorted(p.name for p in (folder / "references").iterdir()) == ["local.png"]
                assert str(source) not in json.dumps(packet)
                (folder / "work/model").write_text("assembled from the chosen plate")
            return ""
        if program.name == "inspector":
            scores = dict.fromkeys(packet["thresholds"], 99)
            if program.parent == source and (folder / "work/plate.png").read_bytes() == first:
                scores["profile"] = 20
            return json.dumps(
                dict(evidence=packet["evidence"], measurements=scores, diagnosis="QA")
            )
        return supervision.invoke(program, folder, packet)

    monkeypatch.setattr("astrally.production.host_isolation.isolated_run", isolated)
    failed = project / "renamed.png"
    Image.new("RGB", (8, 8), (0, 10, 20)).save(failed)
    first = failed.read_bytes()
    assert supervision.run(plan, pin, out, programs, 1)["status"] == "pending"
    assert "renamed.png" in project_resources.registered_resources(project)["images"]
    with pytest.raises(ValueError, match="pinned job"):
        resource_review.edit(SimpleNamespace(action="link", projects=[source, other]))
    assert not resource_review.load(project).links
    run("link", source)
    run("link", source)
    assert not project_resources.registered_resources(project)["images"]
    assert run("list")["decisions"][sha256(failed)]["decision"] == "reject"
    assert not resource_review.load(other).links
    assert supervision.run(plan, pin, out, programs, 1)["status"] == "candidate"
    original = out / "r000001/work/plate.png"
    target = project / "local.png"
    target.write_bytes(original.read_bytes())
    (project / "tmp").mkdir()
    (project / "tmp/duplicate.png").write_bytes(original.read_bytes())
    info = project_resources.registered_resources(project)
    assert info["selected"] == ["local.png"]
    assert info["reviewed_by_stage"] == {"shape": ["local.png"]}
    assert info["linked_references"] == {"local.png": sha256(original)}
    listing = run("list")
    assert not listing["manual"] and listing["linked_references"] == info["linked_references"]
    target.write_bytes(b"unreviewed replacement")
    assert not project_resources.registered_resources(project)["selected"]
    target.write_bytes(original.read_bytes())
    parent_plan, workers = fixture(project)
    data = read_json(parent_plan)
    parent_out = project / "shots"
    with ZipFile(project / "bad.zip", "w") as z:
        z.write(failed, "other-name.png")
    for file in (failed, project / "bad.zip", target):
        data["references"] = {file.name: sha256(file)}
        parent_plan.write_text(json.dumps(data))
        if file != target:
            with pytest.raises(ValueError, match="Rejected resource"):
                initialization.initialize(project, parent_plan, sha256(parent_plan), parent_out)
    initialization.initialize(project, parent_plan, sha256(parent_plan), parent_out)
    supervision.run(parent_plan, sha256(parent_plan), parent_out, workers, 1)
    assert packets[0]["reviewed_by_stage"] == {"shape": ["local.png"]}
    monkeypatch.chdir(source)
    run("reject", "history/r000001/work/plate.png", "--reason", "withdrawn")
    assert project_resources.registered_resources(project)["blocked"]
    with pytest.raises(ValueError, match="Rejected resource"):
        supervision.run(parent_plan, sha256(parent_plan), parent_out, workers, 1)
    run("reset", "history/r000001/work/plate.png")
    original.write_bytes(b"substituted")
    with pytest.raises(ValueError, match="Changed revision"):
        project_resources.registered_resources(project)
    monkeypatch.chdir(project)
    run("unlink", source)
    assert not resource_review.load(project).links
