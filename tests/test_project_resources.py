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


def test_only_host_references_reach_workers(project, monkeypatch):
    from test_quality_supervision import fixture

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
