"""MCP is part of the 3D workflow. A failed inspection must not publish a draft."""

import asyncio
import json
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrally import creation, creation_mcp, sculta
from astrally.blender_bridge import first_use
from astrally.production.host_policy import gateway_required


def test_recipe_via_real_stdio(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "parts.json"
    path.write_text(
        json.dumps(dict(version="astrally.creation/1", parts={"floor": dict(kind="prop")}))
    )
    args = [sys.executable, "-m", "astrally.cli", "--json", "create-3d", str(path), "--plan"]
    if gateway_required():
        for flags in ([], ["--require-mcp"]):
            blocked = subprocess.run([*args, *flags], capture_output=True, text=True)
            assert blocked.returncode == 2 and "Lispect gateway" in blocked.stderr
        return
    assert "mcp" not in json.loads(subprocess.check_output(args))
    result = json.loads(subprocess.check_output([*args, "--require-mcp"]))
    assert result["mcp"]["astrally"]["tools"] == ["astrally_check"]
    first_use.preference_file().parent.mkdir()
    first_use.preference_file().write_text("installed")
    assert result == json.loads(subprocess.check_output(args))
    first_use.preference_file().write_text("skip")
    assert "mcp" not in json.loads(subprocess.check_output(args))


@pytest.mark.skipif(not shutil.which("lispect"), reason="requires Lispect")
def test_character_inventory_via_real_stdio(tmp_path):
    pytest.importorskip("mcp")
    recipe = creation.Creation(
        version="astrally.creation/1", parts={"face": dict(kind="face", authoring="humanoit")}
    )
    plan = creation.plan(recipe)
    assert plan["model_guard"]["required_parts"] == ["face"]
    assert plan["parts"]["face"]["face_benchmark"]["status"] == "pending"
    if gateway_required():
        from astrally.production.studio_character import _connect

        with pytest.raises(ValueError, match="Missing tools.*astrally_check"):
            asyncio.run(creation_mcp.check_recipe(recipe, plan))
        result = asyncio.run(_connect(tmp_path, "portrait"))
        assert result["humanoit"]["fit_proof"]["result"]["ok"]
        report = {"character": result["inventory"]}
    else:
        report = asyncio.run(creation_mcp.check_recipe(recipe, plan))
        assert report["tools"] == ["astrally_check", "astrally_face_inventory"]
    assert report["character"]["preflight"]["result"]["ok"]
    assert report["character"]["inventory"]["heads"] == {}
    assert report["character"]["inventory"]["neutral_topology_sha256"]


@pytest.mark.parametrize(
    "issue", ["ok", "wrong-file", "reused-pid", "missing", "moved", "changed", "tool-error"]
)
def test_inspection_is_bound_to_own_pid_and_all_pages(tmp_path, monkeypatch, issue):
    draft = tmp_path / "draft.blend"
    objects = {"Left": dict(type="EMPTY", matrix=[[1]]), "Right": dict(type="MESH", matrix=[[2]])}
    saved = dict(frame=1, scene_objects=objects, blender="5.3.1")
    calls = []

    class Client:
        async def call_tool(self, tool, args):
            calls.append((tool, args))
            if tool == "session":
                if args["action"] == "list":
                    data = dict(instances=[{"pid": 11}])
                elif args["action"] == "launch":
                    assert (
                        args["factory_startup"]
                        and args["headless"]
                        and args["file"] == str(draft.resolve())
                    )
                    data = dict(pid=11 if issue == "reused-pid" else 22, headless=True)
                else:
                    assert args == {"action": "close", "pid": 22}
                    data = None
            else:
                assert args["instance"] == 22
                if tool == "file":
                    data = dict(
                        path="other" if issue == "wrong-file" else str(draft),
                        headless=True,
                        unsaved_changes=False,
                        revision=0,
                        blender_version="5.3.1",
                    )
                elif tool == "scene":
                    if issue == "tool-error":
                        return SimpleNamespace(isError=True, content=[])
                    offset = args["offset"]
                    name = list(objects)[offset]
                    row = dict(name=name, **objects[name])
                    if issue == "moved" and offset == 1:
                        row["matrix"] = [[3]]
                    data = dict(
                        total=2,
                        offset=offset,
                        objects=[row],
                        revision=0,
                        next_offset=1 if not offset and issue != "missing" else None,
                    )
                else:
                    assert tool == "render" and args["action"] == "settings"
                    data = dict(
                        revision=int(issue == "changed"),
                        warnings=[],
                        settings=dict(
                            engine=dict(engine="CYCLES", camera=None),
                            frame=dict(frame_current=1),
                            denoise={},
                        ),
                    )
            return SimpleNamespace(isError=False, structuredContent=data)

    @asynccontextmanager
    async def server(*_args):
        yield Client(), "test"

    monkeypatch.setattr(creation_mcp, "server", server)
    monkeypatch.setattr(creation_mcp, "bridge_path", lambda: "fake")
    monkeypatch.setattr(creation_mcp, "require_blender_access", lambda: None)
    job = creation_mcp.check_draft(draft, saved, "fake", 30)
    if issue == "ok":
        report = asyncio.run(job)
        assert report["closed"] and report["objects"] == 2
    else:
        with pytest.raises(ValueError):
            asyncio.run(job)
    if issue == "reused-pid":
        assert len(calls) == 2
    else:
        assert calls[-1] == ("session", {"action": "close", "pid": 22})


@pytest.mark.parametrize("issue", ["disconnect", "changed"])
def test_unverified_draft_is_not_published(tmp_path, monkeypatch, issue):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    first_use.preference_file().parent.mkdir()
    first_use.preference_file().write_text("installed")
    recipe = creation.Creation(version="astrally.creation/1", parts={"floor": dict(kind="prop")})
    seen = []

    async def check_recipe(*args):
        seen.append("plan")
        return {}

    def stage_blend(_script, paths, **kwargs):
        seen.append("stage")
        Path(paths[1]).write_bytes(b"draft")
        Path(paths[2]).write_text('{"scene_objects":{}}')
        return SimpleNamespace(success=True)

    async def check_draft(draft, *_args):
        seen.append("inspect")
        if issue == "disconnect":
            raise ValueError("MCP disconnected")
        draft.write_bytes(b"changed")

    monkeypatch.setattr(creation_mcp, "check_recipe", check_recipe)
    monkeypatch.setattr(creation, "stage", lambda *args: ({}, {}))
    monkeypatch.setattr(creation, "run_blender_script", stage_blend)
    monkeypatch.setattr(creation_mcp, "check_draft", check_draft)
    with pytest.raises(ValueError, match="MCP"):
        creation.assemble(recipe, tmp_path, tmp_path / "stage.blend", None, 30)
    assert seen == ["plan", "stage", "inspect"]
    assert not list(tmp_path.glob("*.blend"))


@pytest.mark.blender
@pytest.mark.skipif(
    not sculta.executable() or not creation_mcp.enabled(False),
    reason="requires Sculta and configured Rust Blender MCP",
)
def test_staging_calls_both_servers(tmp_path):
    path = tmp_path / "panel.sculta"
    path.write_text('units("mm")\npanel=box(1000,500,40)')
    part = dict(
        kind="prop", source=path.name, size_m=[1, 0.5, 0.04], positions_m=[[0, 0, 0], [1.25, 0, 0]]
    )
    recipe = creation.Creation(version="astrally.creation/1", parts={"panel": part})
    output = tmp_path / "mcp check.blend"
    result = creation.assemble(recipe, tmp_path, output, None, 60)
    assert result["mcp"]["astrally"]["tools"] == ["astrally_check"]
    bridge = result["mcp"]["blender"]
    assert bridge["closed"] and bridge["objects"] == 2
    assert result["sha256"] == creation.sha256(output)
    assert result["model_guard"]["source_sha256"] == result["sha256"]
    assert result["model_guard"]["status"] == "proved"
    assert result["model_guard"]["required_parts"] == ["panel"]
    assert len(result["reopened"]["model_geometry"]["panel"]["separation_ppm"]) == 9
    assert result["visual_review"] == "pending"
