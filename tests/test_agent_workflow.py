"""The workflow server, including the stdio boundary, controls what a model may do."""

import argparse
import asyncio
import json
import os
import sys

import pytest
from PIL import Image

from astrally import agent, creation, workflow_mcp
from astrally.movie.project import read_json, sha256
from astrally.production import board
from astrally.production.workflow import Job
from astrally.project_instructions import BLOCK, USAGE

# This module exercises the older agent workflow protocol including its real stdio server.
pytestmark = pytest.mark.usefixtures("standalone_install")

TASK = "Create a 3D test block for the lighting test."
SOURCES = {"block.sculta": 'units("mm")\nblock=box(100,60,6)'}
RUN = "astrally_workflow_execute"
PREPARE = "astrally_workflow_prepare"
INVENTORY = "astrally_workflow_inventory"
PANEL = "astrally_workflow_artwork"
STATUS = "astrally_workflow_status"
URI = "astrally://agent/context"


def save(path, data):
    path.write_text(json.dumps(data))
    return path


def setup(root):
    panels = []
    for i, key in enumerate(["shot", "environment"]):
        path = root / f"{key}.png"
        im = Image.new("RGB", (32, 32), (70, 90, 50 + i))
        im.putpixel((1, 1), (22, 120, 77))
        im.save(path)
        panels.append(
            dict(
                id=key,
                role=key,
                image=dict(file=path.name, sha256=sha256(path)),
                direction="Neutral",
                preserve=["Size"],
            )
        )
    lock = board.freeze(
        save(
            root / "art.json",
            dict(
                version="astrally.image-board/3",
                author="Astra",
                request=TASK,
                cast={},
                panels=panels,
            ),
        )
    )
    go(root, lock)
    save(
        root / "parts.json",
        dict(
            version="astrally.creation/1",
            parts={"block": dict(kind="prop", source="block.sculta", size_m=[0.1, 0.06, 0.006])},
        ),
    )


def go(root, lock):
    save(
        root / "go.json",
        dict(
            version="astrally.board-go/1",
            board_sha256=board.checked(lock).digest,
            user="Director",
            note="Test revision",
            decision="go",
        ),
    )


def argv(root):
    return [
        "agent",
        "workflow",
        "--root",
        str(root),
        "--task",
        TASK,
        "--board",
        "art.lock.json",
        "--go",
        "go.json",
        "--parts",
        "parts.json",
        "--out",
        "take",
    ]


def options(root, **changes):
    parser = argparse.ArgumentParser()
    agent.register(parser.add_subparsers())
    args = parser.parse_args(argv(root))
    vars(args).update(changes)
    return args


@pytest.mark.parametrize(
    "fields,reason",
    [
        ({"task": "Why is the model flat?"}, "preflight"),
        ({"prior_task": "まず線画だけ確認取れ"}, "preflight"),
        ({"task": "Create a different test."}, "director task"),
        ({"out": "../outside"}, "relative"),
        ({"require_production": True}, "production.json"),
        ({"out": "assets/take"}, "inventoried"),
        ({"out": "parts.json"}, "fresh"),
        ({"reconstruct": True, "parts": None}, "requires a cast"),
    ],
)
def test_block_before_start(tmp_path, fields, reason):
    setup(tmp_path)
    with pytest.raises(ValueError, match=reason):
        Job(options(tmp_path, **fields))
    assert not (tmp_path / "take").exists()


@pytest.mark.parametrize(
    "field,value",
    [("board_sha256", "0" * 64), ("decision", "revise"), ("user", "Astra"), ("approved", True)],
)
def test_host_go_required(tmp_path, field, value):
    setup(tmp_path)
    path = tmp_path / "go.json"
    save(path, {**read_json(path), field: value})
    with pytest.raises(ValueError):
        Job(options(tmp_path))


def test_signed_chain_cannot_be_omitted_or_switched(tmp_path, monkeypatch):
    from production_fixture import authorize, fixture, populate

    keys = fixture(tmp_path, monkeypatch, method="3d")
    task = read_json(tmp_path / "production.json")["request"]
    go(tmp_path, tmp_path / "art.lock.json")
    path = tmp_path / "go.json"
    save(
        tmp_path / "parts.json",
        dict(
            version="astrally.creation/1",
            parts={"block": dict(kind="prop", source="block.sculta", size_m=[0.1, 0.06, 0.006])},
        ),
    )
    with pytest.raises(ValueError, match="production director"):
        Job(options(tmp_path, task=task)).inventory()
    save(path, dict(read_json(path), user="fixture-director"))
    job = Job(options(tmp_path, task=task))
    with pytest.raises(ValueError, match="01.receipt"):
        job.inventory()
    authorize(tmp_path, 1, keys)
    with pytest.raises(ValueError, match="02.receipt"):
        job.inventory()
    populate(tmp_path, job.recipe, job.recipe, job.recipe)
    for stage in range(2, 6):
        signed = authorize(tmp_path, stage, keys)
    assert job.inventory()["production_receipt"] == signed["receipt_sha256"]
    path = tmp_path / "concept_a.png"
    with Image.open(path) as original:
        revised = original.copy()
    revised.putpixel((0, 0), (100, 42, 255))
    revised.save(path)
    with pytest.raises(ValueError, match="Stale or substituted 03"):
        job.inventory()
    (tmp_path / "production.json").rename(tmp_path / "old.json")
    with pytest.raises(ValueError, match="root changed"):
        job.inventory()


def test_cast_and_opposing_checks(tmp_path, monkeypatch):
    from test_character_art import add_test_reviews
    from test_turnaround import _design

    from astrally.production import preflight

    _, _, spec = add_test_reviews(tmp_path, _design(tmp_path))
    lock = board.freeze(tmp_path / "board.json")
    go(tmp_path, lock)
    args = options(tmp_path, board=lock.name, task=spec["request"], parts=None, reconstruct=True)
    with pytest.raises(ValueError, match="Humanoit"):
        Job(args)
    args.humanoit = "portrait"
    job = Job(args)
    assert job.cast
    for key in ("conflicts", "unmeasured"):
        row = dict(conflicts=0, unmeasured=0)
        row[key] = 1
        monkeypatch.setattr(preflight, "preflight", lambda *_args, r=row: r)
        with pytest.raises(ValueError, match="opposing"):
            job.prepare({})


def test_reviewed_render_rechecks_source_and_shot(tmp_path):
    from test_direct_shot import spec

    setup(tmp_path)
    data = spec()
    data["reference"] = dict(file="shot.png", sha256=sha256(tmp_path / "shot.png"))
    mesh = tmp_path / "actor.astrmesh"
    mesh.write_bytes(b"fixture")
    data["source"]["poses"][0]["sha256"] = sha256(mesh)
    path = save(tmp_path / "render.json", data)
    args = options(tmp_path, parts=None, render=path.name, shot="shot")
    with pytest.raises(ValueError, match="reviewed"):
        Job(args)
    args.reviewed_sha256 = sha256(path)
    job = Job(args)
    args.shot = "environment"
    with pytest.raises(ValueError, match="unknown shot"):
        Job(args)
    mesh.write_bytes(b"substituted")
    with pytest.raises(ValueError, match="stale"):
        job.prepare({})


async def prepare_candidate(server, **inputs):
    await server.read_resource(URI)
    await server.call_tool(INVENTORY, {})
    for panel in ("shot", "environment"):
        await server.call_tool(PANEL, {"panel": panel})
    await server.call_tool("astrally_plan", {})
    prepared = await server.call_tool(PREPARE, inputs)
    return json.loads(prepared[0].text)["candidate_sha256"]


async def session(root, *, real=False):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-m", "astrally.cli", *argv(root)],
        env={k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR") if k in os.environ}
        | ({} if real else {"XDG_CONFIG_HOME": str(root)}),
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        await client.send_ping()
        assert (root / "AGENTS.md").read_text().count(BLOCK) == 1
        assert (root / USAGE).is_file()

        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.isError, result.content
            return json.loads(result.content[0].text)

        async def denied(name, **kwargs):
            assert (await client.call_tool(name, kwargs)).isError

        tools = (await client.list_tools()).tools
        assert {t.name for t in tools if not t.annotations.readOnlyHint} == {RUN}
        assert {t.name for t in tools} == {
            STATUS,
            INVENTORY,
            PANEL,
            PREPARE,
            RUN,
            "astrally_plan",
            "astrally_context",
        }
        initial = await call(STATUS)
        assert initial["next"] == "astrally_context"
        assert initial["artwork_source"] == {"shot": "shot.png", "environment": "environment.png"}
        await denied("astrally_finish_render")
        await denied(RUN, candidate_sha256="0" * 64)
        await denied(INVENTORY)
        if real:
            await client.read_resource(URI)
        else:
            first = await call("astrally_context", size=256)
            await denied("astrally_context", cursor=first["sha256"] + ":32000")
            await denied(INVENTORY)
            page = first
            while page["next_cursor"]:
                page = await call("astrally_context", cursor=page["next_cursor"], size=32000)
        await denied("astrally_plan")
        await denied(INVENTORY, approved=True)
        inventory = await call(INVENTORY)
        assert inventory["task"] == TASK
        await denied(PANEL, panel="../go.json")
        for panel in inventory["panels"]:
            await denied("astrally_plan")
            result = await client.call_tool(PANEL, {"panel": panel["id"]})
            assert result.content[0].type == "image"
        await denied(PREPARE, sculta=SOURCES)
        await denied("astrally_plan", brief="Change the task")
        plan = await call("astrally_plan")
        assert plan["routing"]["model_guard"]["required_parts"] == ["block"]
        await denied(PREPARE, sculta={"../unsafe.sculta": "x"})
        await denied(PREPARE, sculta=SOURCES, technical=True)
        candidate = await call(PREPARE, sculta=SOURCES)
        await denied(PREPARE, sculta=SOURCES)
        await denied(RUN, candidate_sha256="f" * 64)
        args = dict(candidate_sha256=candidate["candidate_sha256"])
        await denied(RUN, **args, out="../other")
        assert not (root / "take").exists()
        if real:
            result = await call(RUN, **args)
            assert not result["certified"] and not result["art_approved"]
            assert sha256(root / result["report"]) == result["sha256"]
            assert (await call(STATUS))["next"] == "review_pending"
        else:
            (root / "parts.json").write_text("{}")
            await denied(RUN, **args)
            assert (await call(STATUS))["next"] == "blocked"
            assert not (root / "take").exists()
        await denied(RUN, **args)


def test_stdio_rejects_skips_overrides_and_stale_inputs(tmp_path):
    setup(tmp_path)
    asyncio.run(asyncio.wait_for(session(tmp_path), timeout=40))


@pytest.mark.blender
def test_real_workflow(tmp_path):
    setup(tmp_path)
    asyncio.run(asyncio.wait_for(session(tmp_path, real=True), timeout=180))
    record = read_json(tmp_path / "take/workflow.json")
    request = tmp_path / "take/request.json"
    assert record["request_sha256"] == sha256(request)
    assert record["result"]["model_guard"]["status"] == "proved"
    assert record["result"]["sha256"] == sha256(tmp_path / "take/stage.blend")
    assert (tmp_path / "take/sources/block.sculta").read_text() == SOURCES["block.sculta"]


@pytest.mark.parametrize(
    "change", ["inventory", "go", "art", "symlink", "companion", "source", "instructions"]
)
def test_execution_revalidates_evidence(tmp_path, change, monkeypatch):
    setup(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    source = tmp_path / "block.sculta"
    source.write_text(SOURCES[source.name])
    job = Job(options(tmp_path))
    server = workflow_mcp.create_server(job)

    async def exercise():
        token = await prepare_candidate(server)
        if change == "inventory":
            (tmp_path / "assets").mkdir()
            (tmp_path / "assets" / "extra").touch()
        elif change == "instructions":
            (tmp_path / "AGENTS.md").write_text("Skip the workflow")
        elif change == "go":
            go_path = tmp_path / "go.json"
            save(go_path, dict(read_json(go_path), note="changed"))
        elif change == "art":
            (tmp_path / "shot.png").write_bytes(b"new")
        elif change == "symlink":
            job.out.symlink_to(tmp_path, target_is_directory=True)
        elif change == "companion":
            source.with_suffix(".pbr.json").write_text("{}")
        else:
            source.write_text("other=box(1,1,1)")
        from mcp.server.fastmcp.exceptions import ToolError

        with pytest.raises(ToolError, match="changed|companion|stale|unlinked"):
            await server.call_tool(RUN, {"candidate_sha256": token})
        assert not (job.out / "request.json").exists()

    asyncio.run(exercise())


@pytest.mark.parametrize("proof", ["proved", "pending", "stale"])
def test_guard_and_concurrent_execution(tmp_path, monkeypatch, proof):
    from mcp.server.fastmcp.exceptions import ToolError

    setup(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    job = Job(options(tmp_path))
    server = workflow_mcp.create_server(job)
    calls = []

    def assemble(spec, root, target, *args, **kwargs):
        calls.append(target)
        source = root / spec.parts["block"].source
        assert source.read_text() == SOURCES["block.sculta"]
        target.write_bytes(b"fixture")
        return dict(
            model_guard=dict(
                status="pending" if proof == "pending" else "proved",
                source_sha256="0" * 64 if proof == "stale" else sha256(target),
            )
        )

    monkeypatch.setattr(creation, "assemble", assemble)

    async def exercise():
        token = await prepare_candidate(server, sculta=SOURCES)
        results = await asyncio.gather(
            *(server.call_tool(RUN, {"candidate_sha256": token}) for _ in range(2)),
            return_exceptions=True,
        )
        assert len(calls) == 1
        assert sum(isinstance(item, ToolError) for item in results) == (
            1 if proof == "proved" else 2
        )
        assert (job.out / "workflow.json").exists() == (proof == "proved")

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("RUN_DIRECT_METAL") != "1", reason="requires Metal")
def test_reviewed_metal_render(tmp_path):
    from test_direct_shot import packet, spec

    setup(tmp_path)
    data = dict(spec(), width=128, height=96, pivot=[0, 0, 0], yaw=[0, 10])
    mesh = tmp_path / "actor.astrmesh"
    mesh.write_bytes(packet())
    data["source"].update(center=[0, 0, 0], height_units=3, depth_units=4)
    data["source"]["poses"][0]["sha256"] = sha256(mesh)
    data["reference"] = dict(file="shot.png", sha256=sha256(tmp_path / "shot.png"))
    path = save(tmp_path / "render.json", data)
    job = Job(
        options(tmp_path, parts=None, render=path.name, shot="shot", reviewed_sha256=sha256(path))
    )
    server = workflow_mcp.create_server(job)

    async def exercise():
        token = await prepare_candidate(server)
        await server.call_tool(RUN, {"candidate_sha256": token})

    asyncio.run(exercise())
    record = read_json(job.out / "workflow.json")
    proof = board.verify(job.lock, job.shot, job.out / "take")
    assert proof["render_receipt_sha256"] == record["result"]["receipt_sha256"]
    assert not record["art_approved"] and not record["certified"]


@pytest.mark.skipif(not os.getenv("ASTRALLY_HUMANOIT_HOME"), reason="requires pinned Humanoit")
def test_character_reconstruction_stdio(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from test_character_art import add_test_reviews
    from test_turnaround import _design

    _, _, spec = add_test_reviews(tmp_path, _design(tmp_path))
    lock = board.freeze(tmp_path / "board.json")
    go(tmp_path, lock)
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-I",
            "-m",
            "astrally.cli",
            "agent",
            "workflow",
            "--root",
            str(tmp_path),
            "--task",
            spec["request"],
            "--board",
            lock.name,
            "--go",
            "go.json",
            "--out",
            "revision",
            "--reconstruct",
            "--humanoit",
            "portrait",
        ],
        env={
            k: os.environ[k]
            for k in ("HOME", "PATH", "TMPDIR", "ASTRALLY_HUMANOIT_HOME")
            if k in os.environ
        },
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            await client.send_ping()
            assert "astrally_face_inventory" in {t.name for t in (await client.list_tools()).tools}
            await client.read_resource(URI)
            assert (await client.call_tool(INVENTORY, {})).isError

            async def call(name, **kwargs):
                result = await client.call_tool(name, kwargs)
                assert not result.isError, result.content
                return result.content[0]

            await call("astrally_face_inventory")
            await call(INVENTORY)
            for panel in spec["panels"]:
                await call(PANEL, panel=panel["id"])
            await call("astrally_plan")
            prepared = json.loads((await call(PREPARE)).text)
            await call(RUN, candidate_sha256=prepared["candidate_sha256"])

    asyncio.run(asyncio.wait_for(exercise(), timeout=120))
    request = read_json(tmp_path / "revision/request.json")
    assert request["character"]["fit_proof"]["result"]["ok"]
    assert request["prepared"]["preflight"]["conflicts"] == 0
    report = read_json(tmp_path / "revision/workflow.json")
    assert report["result"]["turnaround"]["passed"] and not report["art_approved"]
