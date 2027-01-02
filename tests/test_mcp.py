"""Exercise the installed SDK over real pipes and check the underlying production results."""

import asyncio
import base64
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

import astrally
from astrally.docs.astra import read_cards, search
from astrally.docs.production import agent_context, production_root
from astrally.mcp import check_files, context_page, fit_summary, guide_lookup, workflow_lookup
from astrally.movie.project import sha256
from astrally.production import board

ROOT = Path(__file__).resolve().parents[1]
CARDS = production_root() / ".agents/skills/astra-workflows/references/workflows.md"


def make_lock(root):
    cast = {}
    panels = []
    for i, key in enumerate(["hero", *board.TurnaroundSheets.model_fields]):
        image = root / f"{key}.png"
        Image.new("RGB", (32, 32), (60, i, 100)).save(image)
        if i:
            cast[key] = key
        panels.append(
            dict(
                id=key,
                image=dict(file=image.name, sha256=sha256(image)),
                role="shot" if not i else "character" if i <= 9 else "detail",
                direction="Moonlight",
                preserve=["Outline"],
            )
        )
    panels.append({**panels[0], "id": "close", "direction": "会話、瞬き"})
    path = root / "board.json"
    path.write_text(
        json.dumps(
            dict(
                version="astrally.image-board/3",
                author="Astra",
                request="Film",
                cast={"lead": cast},
                panels=panels,
            )
        )
    )
    return board.freeze(path, diagnostic=True)


def make_captures(tmp_path):
    source = tmp_path / "revision.blend"
    source.write_bytes(b"fixture")
    folder = tmp_path / "revision.blend.fit"
    folder.mkdir()
    for key in board.TurnaroundSheets.model_fields:
        with Image.open(tmp_path / f"{key}.png") as image:
            image.convert("RGBA").save(folder / f"{key}.png")
    return source, folder


async def check_context_pages(call, expected):
    cursor = ""
    text = ""
    while cursor is not None:
        page = json.loads(await call("astrally_context", cursor=cursor, size=32000))
        assert page["offset"] == len(text)
        assert 0 < len(page["text"]) <= 32000
        assert page["total_chars"] == len(expected)
        assert page["sha256"] == hashlib.sha256(expected.encode()).hexdigest()
        text += page["text"]
        cursor = page["next_cursor"]
    assert text == expected


async def check_world_samples(call, client, object_id):
    times = [0.5, 0, 0.25]
    args = dict(directory="graph", object_id=object_id)
    batch = json.loads(await call("astrally_world_query", **args, seconds=times))
    assert [frame["time"] for frame in batch["samples"]] == times
    for frame in batch["samples"]:
        single = json.loads(await call("astrally_world_query", **args, seconds=frame["time"]))
        for obj in frame["objects"]:
            obj["material"] = batch["materials"][obj["id"]]
        assert dict(frame, wind=batch["wind"], revision=batch["revision"]) == single
    for bad in ([], [0] * 17, [0, -1], [0, 600]):
        assert (await client.call_tool("astrally_world_query", dict(args, seconds=bad))).isError
    for invalid in (dict(limit=100), dict(camera="missing")):
        request = dict(directory="graph", seconds=times, **invalid)
        assert (await client.call_tool("astrally_world_query", request)).isError


async def check_shot_batch(call, client, lock):
    ids = ["close", "hero"]
    raw = await call("astrally_shot", lock=lock.name, shot=ids)
    batch = json.loads(raw)
    assert [row["shot"]["id"] for row in batch["shots"]] == ids
    assert not batch["art_approved"]
    assert batch["scene_skills"]["rigging"]["shots"] == ["close"]
    assert batch["scene_skills"]["color_quality"]["guide"] == "color-quality"
    shared = {k: v for k, v in batch.items() if k not in ("shots", "scene_skills")}
    singles = []
    for row in batch["shots"]:
        key = row["shot"]["id"]
        single = await call("astrally_shot", lock=lock.name, shot=key)
        singles.append(single)
        original = json.loads(single)
        skills = original.pop("scene_skills")
        assert {**shared, **row} == original
        assert batch["scene_skills"]["shots"][key] == skills["shots"][key]
        for genre, body in skills["applications"].items():
            assert batch["scene_skills"]["applications"][genre] == body
    assert len(raw.encode()) < sum(len(s.encode()) for s in singles)
    for bad in ([], ["hero"] * 2, ["hero", "front"], ["hero", "unknown"], ["hero"] * 17):
        assert (await client.call_tool("astrally_shot", dict(lock=lock.name, shot=bad))).isError


async def check_japanimation(call, client):
    tool = "astrally_japanimation"
    gait = json.loads(await call(tool, plan=["world-first", "gait"]))
    assert "astrally_gait_reference" in gait["techniques"]["gait-lab"]["手順"]
    assert "motion.bvh" in await call("astrally_guide", name="gait")
    args = {"clip": "F01_run", "out": "reference/run", "cycles": 2}
    staged = json.loads(await call("astrally_gait_reference", **args))
    assert staged["out"] == args["out"] and staged["frame_count"] == 84
    for path in (args["out"], "../escape"):
        assert (await client.call_tool("astrally_gait_reference", {**args, "out": path})).isError
    for brief in ("replace head studies", "make an anime character", "キャラ資料パック"):
        route = json.loads(await call("astrally_plan", brief=brief))
        assert "model-sheet" in route["settei"]["build"]
        assert "model-sheet" in json.loads(await call(tool, search=brief))["techniques"]
    assert "character-modeling" in json.loads(await call(tool))["scenes"]
    hits = json.loads(await call(tool, search="全身８方向の設定指示書"))
    assert "character-modeling" in hits["scenes"]
    sheet = json.loads(await call(tool, plan=["character-modeling"]))
    cli = subprocess.check_output(
        [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "docs",
            "japanimation",
            "--plan",
            "character-modeling",
        ],
        text=True,
        timeout=20,
    )
    assert sheet == json.loads(cli)
    assert sheet["anime_3d_shortcuts"] == await call("astrally_guide", name="anime-3d-shortcuts")
    assert sheet["character_pack"] == await call("astrally_guide", name="character-pack")
    guides = json.loads(await call("astrally_guide"))
    for i in range(1, 9):
        name = f"character-sheet-{i:02}"
        assert name in guides
        page = await call("astrally_guide", name=name)
        assert page in sheet["template"] and page.startswith(f"## Sheet {i:02}")
        assert page.count("## Sheet") == 1
    assert (await client.call_tool("astrally_guide", {"name": "character-sheet-09"})).isError
    resources = {str(r.uri): r for r in (await client.list_resources()).resources}
    for filename, mime in (
        ("character-production-reference-pack.pdf", "application/pdf"),
        ("shino-turnaround.webp", "image/webp"),
        ("shino-expression.webp", "image/webp"),
    ):
        uri = f"astrally://japanimation/{filename}"
        assert uri in sheet["character_pack"]
        assert resources[uri].mimeType == mime
        item = (await client.read_resource(resources[uri].uri)).contents[0]
        assert item.mimeType == mime
        source = production_root() / "docs/assets/japanimation" / filename
        assert base64.b64decode(item.blob) == source.read_bytes()
    assert sheet["character_prompt"] == await call("astrally_guide", name="character-prompt")
    assert "character_prompt" not in hits
    assert sheet["template"].count("![") == 13
    assert sheet["character_3d"] == await call("astrally_guide", name="character-3d")
    assert len(sheet["techniques"]) == 8
    evidence = json.loads(await call(tool, source="manaimovie"))
    assert evidence["sources"] == {"s70": sheet["sources"]["s70"]}
    assert "CheshireMew/character-3d" in sheet["sources"]["s74"]["url"]
    article = json.loads(await call(tool, source="0xCheshire"))
    assert article["sources"] == {"s75": sheet["sources"]["s75"]}
    assert article["sources"]["s75"]["url"] in sheet["character_3d"]
    vhbm = json.loads(await call(tool, source="VHBM"))
    assert vhbm["sources"] == {"s76": sheet["sources"]["s76"]}
    assert vhbm["sources"]["s76"]["url"] in sheet["character_3d"]
    assert "template" not in evidence
    guide = await call("astrally_guide", name="character-modeling")
    assert sheet["template"] in guide and "2132790681056026624" in guide
    for invalid in (
        {"plan": []},
        {"plan": ["turn-test"] * 17},
        {"plan": ["character-modeling", "../unknown"]},
        {"search": "　"},
        {"plan": ["character-modeling"], "source": "s70"},
        {"search": "turnaround", "source": "s70"},
    ):
        assert (await client.call_tool(tool, invalid)).isError


async def check_atlas(call, client, root):
    from test_atlas import plates

    from astrally.direct import atlas

    folder = root / "plates"
    folder.mkdir()
    cli = plates(folder)
    tool = "astrally_atlas"
    plan = json.loads(await call("astrally_japanimation", plan=["pan", "atlas"]))
    assert tool in plan["techniques"]["atlas"]["手順"]
    request = dict(layout="plates", views=2, holdout=[11])
    before = set(root.rglob("*"))
    summary = json.loads(await call(tool, **request))
    assert set(root.rglob("*")) == before
    assert "report" not in summary and "cloud" not in summary
    assert summary["selected"] == [10, 12] and summary["points"] == 64
    assert summary["initial_selection"] == summary["selected"]
    assert summary["frames"] == 3 and summary["unmeasured"] == 0
    assert summary["lowest_coverage"]["coverage"] == 0.75
    assert summary["totals"]["missing"] == 16
    (reserved,) = summary["held_out_frames"]
    assert reserved["frame"] == 11 and reserved["coverage"] == 1
    assert summary["visual_review"] == "pending" and not summary["art_approved"]
    single = json.loads(await call(tool, layout="plates", holdout=[10, 12]))
    assert single["selected"] == [11] and single["unmeasured"] == 1

    atlas.command(cli)
    destination = "reviews/atlas"
    saved = json.loads(await call(tool, out=destination, **request))
    assert saved["report"] == "reviews/atlas/report.json"
    assert saved["cloud"] == "reviews/atlas/world.ply"
    assert saved["projection"] == "reviews/atlas/projection"
    assert saved["surface_depth_frames"] == 0
    assert saved["totals"]["sky_pixels"] == 0
    assert saved["totals"]["transparent_pixels"] == 16
    assert saved["cloud_sha256"] == sha256(root / saved["cloud"])
    assert saved["totals"] == summary["totals"]
    for path in cli.out.rglob("*"):
        if path.is_file():
            assert sha256(root / destination / path.relative_to(cli.out)) == sha256(path)

    (root / "linked").symlink_to(folder, target_is_directory=True)
    for invalid in (
        {"layout": str(folder)},
        {"layout": "../plates"},
        {"layout": "linked"},
        {"out": destination},
        {"out": str(root / "absolute")},
        {"out": "reviews/../escape"},
        {"out": "linked/escape"},
        {"views": 0},
        {"views": 129},
        {"holdout": [-1]},
        {"holdout": [11] * 17},
        {"holdout": [9]},
        {"holdout": [10, 11, 12]},
    ):
        assert (await client.call_tool(tool, {**request, **invalid})).isError
    assert not (folder / "escape").exists() and not (root / "escape").exists()
    assert sha256(root / saved["cloud"]) == saved["cloud_sha256"]

    # Holdouts must be rechecked even though they never enter the point cloud.
    depth = folder / "frame-000011.npy"
    original = depth.rename(folder / "original.npy")
    depth.symlink_to(original)
    assert (await client.call_tool(tool, request)).isError
    depth.unlink()
    depth.write_bytes(b"stale")
    assert (await client.call_tool(tool, {**request, "out": "failed"})).isError
    assert not (root / "failed").exists()


async def check_event_review(call, client, root):
    from test_event_review import command as event_args
    from test_event_review import fixture

    from astrally.direct.event_review import command

    src = Path(shutil.copy(ROOT / "examples/skychime-events.json", root))
    fixture(root)
    tool = "astrally_review_events"
    request = dict(plan=src.name, cut="C10")
    before = set(root.rglob("*"))
    assert "1673" in await call("astrally_guide", name="event-review")
    assert "--checkpoint" in await call("astrally_guide", name="finishing")
    checked = json.loads(await call("astrally_check", files=[src.name]))
    assert checked["valid"] and checked["results"][0]["kind"] == "event-plan"
    report = json.loads(await call(tool, **request))
    assert report["events"] == 66 and report["planned"] == 1469 and report["regular"] == 672
    assert report["inspected"] == 0 and "viewer" not in report
    assert report["director_approval"] == "pending" and not report["art_approved"]
    events = report["items"]
    assert [e["frame"] for e in events if e["kind"] == "cel_change"] == [1673, 1673]
    first = json.loads(await call(tool, **request, limit=5))
    second = json.loads(await call(tool, **request, offset=first["next_offset"]))
    assert first["items"] + second["items"] == events and second["next_offset"] is None
    assert set(root.rglob("*")) == before
    command(event_args(root, "cli-events"))
    media = dict(plan="plan.json", frames="final", sources="source", compare="fast")
    result = json.loads(await call(tool, **media, out="mcp-events"))
    assert result["clock_comparison"]["matched"] and result["inspected"] == 15
    assert result["compare_luma_peak"]["frame"] == 35
    assert result["viewer"] == "mcp-events/index.html"
    assert result["report"] == "mcp-events/report.json"
    for name in ("report.json", "index.html"):
        assert sha256(root / "mcp-events" / name) == sha256(root / "cli-events" / name)
    Image.new("RGB", (32, 18), "red").save(root / "fast/frame-000028.png")
    mismatch = json.loads(await call(tool, **media, out="changed-events"))["clock_comparison"]
    assert not mismatch["matched"] and mismatch["mismatched"] == [14]
    for invalid in (
        dict(plan="../bad"),
        dict(out="../bad"),
        dict(out="mcp-events"),
        dict(limit=33),
        dict(cut="absent", out="empty"),
        dict(frames="final"),
        dict(stills="/tmp"),
    ):
        assert (await client.call_tool(tool, {**request, **invalid})).isError
    assert not (root / "empty").exists()
    sub = root / "source/a"
    sub.rename(root / "real")
    sub.symlink_to(root / "real", target_is_directory=True)
    assert (await client.call_tool(tool, {**media, "out": "linked-events"})).isError
    assert not (root / "linked-events").exists()
    data = json.loads((root / "plan.json").read_text())
    data["takes"] = {"a": {"report": "../outside.json", "sha256": "0" * 64}}
    (root / "bad.json").write_text(json.dumps(data))
    assert not json.loads(await call("astrally_check", files=["bad.json"]))["valid"]
    assert (await client.call_tool(tool, dict(plan="bad.json"))).isError


async def check_cut_report(call, client, root):
    from test_japanimation_world import run, shot

    run(root, shot(), "scene")
    for name in ("eyes", "flare"):
        (root / name).mkdir()
        for n in range(10, 17):
            white = name == "eyes" or n == 14
            Image.new("L", (16, 16), 255 if white else 0).save(root / name / f"frame-{n:06}.png")
    plan = dict(
        cut="turn",
        fps=60,
        start=10,
        endExclusive=17,
        blocking=dict(
            report="scene/report.json",
            sha256=sha256(root / "scene/report.json"),
            tracks=dict(head=dict(views=dict(front=dict(yaw=0, pitch=0, radius=15)))),
        ),
        occlusion=dict(face=dict(protected="eyes", foreground="flare", kind="lens")),
    )
    file = root / "checks.json"
    file.write_text(json.dumps(plan))
    tool = "astrally_cut_report"
    before = set(root.rglob("*"))
    summary = json.loads(await call(tool, checks=file.name))
    assert set(root.rglob("*")) == before
    assert summary["blocking"]["tracks"]["head"]["missing_views"]["count"] > 0
    assert summary["occlusion"]["face"]["hits"]["first"][0]["frame"] == 14
    saved = json.loads(await call(tool, checks=file.name, out="reviews/turn"))
    assert saved.pop("report") == "reviews/turn/report.json" and saved == summary
    assert (root / "reviews/turn/report.json").is_file()
    (root / "linked-matte").symlink_to(root / "eyes", target_is_directory=True)
    for bad in ("../escape", "linked-matte", str(root / "eyes")):
        plan["occlusion"]["face"]["protected"] = bad
        file.write_text(json.dumps(plan))
        assert (await client.call_tool(tool, dict(checks=file.name, out="bad-review"))).isError
        assert not (root / "bad-review").exists()


def edit_fixture(root):
    data = dict(
        fps="24",
        size=[32, 18],
        clips=[
            dict(
                id="shot",
                start=0,
                end=2,
                nodes=[dict(id="plate", op="source", source="{frame}.png")],
            )
        ],
    )
    (root / "edit.json").write_text(json.dumps(data))
    return dict(source="edit.json", out="render", checkpoint="cache")


async def check_estimate(call, client, root):
    request = edit_fixture(root)
    tool = "astrally_finish_estimate"
    before = set(root.rglob("*"))
    info = json.loads(await call(tool, **request))
    (volume,) = info["uncompressed_bytes"]
    assert volume["bytes"] == 6 * 32 * 18 * 8 + 4000 * 6
    assert [r["path"] for r in volume["paths"]] == ["render", "cache"]
    assert set(root.rglob("*")) == before
    for key in ("source", "out", "checkpoint"):
        assert (await client.call_tool(tool, {**request, key: "../escape"})).isError


@pytest.mark.usefixtures("standalone_install")
def test_opt_in_finish_stdio(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    pytest.importorskip("cv2")
    request = edit_fixture(tmp_path)
    for frame, color in enumerate(("red", "blue")):
        Image.new("RGB", (32, 18), color).save(tmp_path / f"{frame}.png")
    params = StdioServerParameters(
        command=sys.executable,
        env={"PYTHONPATH": str(Path(astrally.__file__).resolve().parents[1])},
        args=["-B", "-m", "astrally.cli", "mcp", "--root", str(tmp_path), "--allow-finish-render"],
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tool = "astrally_finish_render"
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert not tools[tool].annotations.readOnlyHint
            for out, hits in [("first", 0), ("second", 2)]:
                result = await client.call_tool(tool, dict(request, out=out))
                assert not result.isError, result.content
                data = json.loads(result.content[0].text)
                assert data["checkpoint_hits"] == hits and not data["art_approved"]
                assert (tmp_path / data["report"]).is_file()
            assert (await client.call_tool(tool, dict(request, out="first"))).isError
            file = tmp_path / "edit.json"
            data = json.loads(file.read_text())
            (tmp_path / "linked.png").symlink_to(tmp_path / "1.png")
            for path in ("linked.png", "../1.png", str(tmp_path / "1.png")):
                data["clips"][0]["nodes"][0]["source"] = path
                file.write_text(json.dumps(data))
                assert (await client.call_tool(tool, request)).isError
                assert not (tmp_path / "render").exists()

    asyncio.run(asyncio.wait_for(exercise(), timeout=30))


@pytest.mark.usefixtures("standalone_install")
def test_stdio(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    lock = make_lock(tmp_path)
    shutil.copy(ROOT / "examples/minimal.yaml", tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        env={"PYTHONPATH": str(Path(astrally.__file__).resolve().parents[1])},
        args=["-B", "-m", "astrally.cli", "mcp", "--root", str(tmp_path)],
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == {
                "astrally_context",
                "astrally_face_edges",
                "astrally_face_inventory",
                "astrally_face_workflow",
                "astrally_master_register",
                "astrally_face_sample",
                "astrally_face_actor",
                "astrally_face_refine",
                "astrally_plan",
                "astrally_japanimation",
                "astrally_intent_preflight",
                "astrally_lighting_plan",
                "astrally_color_quality",
                "astrally_output_check",
                "astrally_reference_score",
                "astrally_guide",
                "astrally_quality_plan",
                "astrally_shot",
                "astrally_fit",
                "astrally_tooncrafter_status",
                "astrally_liteca_status",
                "astrally_liteca",
                "astrally_liteca_h3_preflight",
                "astrally_liteca_h3_motion_proxy",
                "astrally_art_check",
                "astrally_hair",
                "astrally_symplect3d_garment",
                "astrally_tooncrafter",
                "astrally_gait_reference",
                "astrally_tawawa_bake",
                "astrally_motion_natupy",
                "astrally_motion_natupy_rig",
                "astrally_motion_analyze",
                "astrally_motion_inspect",
                "astrally_motion_extract",
                "astrally_motion_apply",
                "astrally_director_preview",
                "astrally_director_revise",
                "astrally_atlas",
                "astrally_turntable",
                "astrally_contour",
                "astrally_img2threejs",
                "astrally_review_events",
                "astrally_cut_report",
                "astrally_finish_estimate",
                "astrally_check",
                "astrally_motion_search",
                "astrally_director_describe",
                "astrally_world_query",
            }
            assert {t.name for t in tools if not t.annotations.readOnlyHint} == {
                "astrally_master_register",
                "astrally_face_sample",
                "astrally_face_actor",
                "astrally_face_refine",
                "astrally_tooncrafter",
                "astrally_liteca",
                "astrally_liteca_h3_motion_proxy",
                "astrally_hair",
                "astrally_symplect3d_garment",
                "astrally_gait_reference",
                "astrally_tawawa_bake",
                "astrally_motion_natupy",
                "astrally_motion_natupy_rig",
                "astrally_motion_analyze",
                "astrally_motion_inspect",
                "astrally_motion_extract",
                "astrally_motion_apply",
                "astrally_director_preview",
                "astrally_director_revise",
                "astrally_atlas",
                "astrally_turntable",
                "astrally_contour",
                "astrally_img2threejs",
                "astrally_review_events",
                "astrally_cut_report",
            }
            assert all(
                not t.annotations.destructiveHint and not t.annotations.openWorldHint for t in tools
            )
            resource = (await client.list_resources()).resources[0]
            assert str(resource.uri) == "astrally://agent/context"
            async def quality_call(tool, arguments):
                result = await client.call_tool(tool, arguments)
                assert not result.isError, result.content
                return json.loads(result.content[0].text)

            index = await quality_call("astrally_quality_plan", {})
            quality = await quality_call(
                "astrally_quality_plan", {"stages": list(index["available_stages"])}
            )
            face = await quality_call("astrally_quality_plan", {"stages": ["anime-face"]})
            assert list(face["stages"]) == ["character", "hair-eyes", "anime-face"]
            assert quality["stages"]["still"]["mcp"]["astrally_reference_score"]
            assert not quality["stages"]["delivery"]["mcp"]["astrally_finish_render"]
            assert (await client.call_tool("astrally_quality_plan", {"stages": ["unknown"]})).isError
            for name in {guide for stage in quality["stages"].values() for guide in stage["guides"]}:
                response = await client.call_tool("astrally_guide", {"name": name})
                assert not response.isError and response.content[0].text.strip(), name
            name = "docs/ProductionGates.md"
            cursor, pages = "", []
            while cursor is not None:
                page = await quality_call("astrally_guide", {"name": name, "cursor": cursor})
                pages.append(page["text"])
                cursor = page["next_cursor"]
            assert len(pages) > 1
            assert "".join(pages) == (production_root() / name).read_text(encoding="utf-8")
            unsafe = await client.call_tool("astrally_intent_preflight", {
                "task": "How do those 4 fingers connect?", "operation": "line-art",
            })
            assert not unsafe.isError
            question = json.loads(unsafe.content[0].text)
            assert question["status"] == "clarification_required" and question["question"]
            ready = await client.call_tool("astrally_intent_preflight", {
                "task": "まずは線画を出して確認取れ", "target": "A05 f813",
            })
            assert not ready.isError
            assert json.loads(ready.content[0].text)["operation"] == "line-art"

            result = await client.read_resource(resource.uri)
            assert json.loads(result.contents[0].text) == agent_context()

            async def call(tool, **args):
                response = await client.call_tool(tool, args)
                assert not response.isError, response.content
                assert response.structuredContent is None and len(response.content) == 1
                return response.content[0].text

            detail = json.loads(await call("astrally_plan", brief="車輪が浮く", full=True))
            assert "接地" in detail["cart-contact"]["title"]
            assert "game-model-detail" in detail["cart-contact"]["sources"]
            assert "cart-contact" in await call("astrally_guide", name="game-model-detail")

            game = json.loads(await call("astrally_plan", field_guide="game-3d"))
            assert "機械" in game["repositories"]["CurioCrafter/CurioMesh"]["skip"]
            assert len(game["repositories"]) == 4
            guide = json.loads(await call("astrally_plan", field_guide="foot"))
            assert "世界座標" in guide["tasks"]["foot"]["check"]
            conflict = {"field_guide": "cad", "brief": "x"}
            assert (await client.call_tool("astrally_plan", conflict)).isError
            route = json.loads(await call("astrally_plan", brief="輪郭補正"))
            assert "astrally_contour" in route["contour"]["build"]
            assert "board contour" in await call("astrally_guide", name="3d-creation")
            invalid = dict(ref="../outside", model=["v1"], out="contour")
            assert (await client.call_tool("astrally_contour", invalid)).isError

            tool = "astrally_img2threejs"
            assert "8方向" in next(t.description for t in tools if t.name == tool)
            route = json.loads(await call("astrally_plan", brief="img2threejsで360度回転"))
            assert tool in route["hybrid-turntable"]["build"]
            assert "襟足" in await call("astrally_guide", name="img2threejs")
            assert json.loads(await call(tool))["angles"] == list(range(0, 360, 45))
            for invalid in ({"model": "../bad"}, {"views": ["x"]}, {"out": "../study"}):
                assert (await client.call_tool(tool, invalid)).isError

            (tmp_path / "output-spec.json").write_text(
                json.dumps(
                    {
                        "cut": "A02",
                        "phase": "crossing",
                        "producer": "artist",
                        "stage": "line_art",
                        "standard": "hand_cel",
                        "pose_reference": {"id": "pose", "version": "1"},
                        "production_reference": {"id": "paint", "version": "1"},
                    }
                )
            )
            output = json.loads(
                await call(
                    "astrally_output_check",
                    image="hero.png",
                    spec="output-spec.json",
                )
            )
            assert output["status"] == "awaiting_review" and not output["suitable_for_staging"]
            art = tmp_path / "costume.png"
            shutil.copy(ROOT / "examples/costume/fit-ref.png", art)
            spec_file = tmp_path / "output-spec.json"
            spec = json.loads(spec_file.read_bytes())
            spec["production_reference"]["sha256"] = sha256(art)
            spec["costume_regions"] = {
                "button": {"reference": [114, 54, 130, 70], "candidate": [0, 0, 16, 16]}
            }
            spec_file.write_text(json.dumps(spec))
            output = json.loads(
                await call(
                    "astrally_output_check",
                    image="hero.png",
                    spec="output-spec.json",
                    costume_reference="costume.png",
                )
            )
            assert output["status"] == "revise" and not output["costume_check"]["matched"]
            blocked_path = await client.call_tool(
                "astrally_output_check",
                {
                    "image": "../hero.png",
                    "spec": "output-spec.json",
                },
            )
            assert blocked_path.isError
            await check_context_pages(call, result.contents[0].text)
            await check_japanimation(call, client)
            plan = json.loads(
                await call("astrally_plan", brief="ヘッドレスBlenderで目視修正ループ")
            )
            assert "--preview" in plan["blender-loop"]["build"]
            guide = await call("astrally_guide", name="3d-creation")
            assert "Codex" in guide and "--preview" in guide and "--resume" in guide
            assert "人物の比較と部分レンダー" in guide
            assert "astrally board overlay" in guide and "astrally detail compare" in guide
            assert "肌の地色に影を焼き込まない" in guide
            assert "全画面・全必須方向" in guide
            guide = await call("astrally_guide", name="face-creation")
            assert "face-workflow" in guide and "Lispect" in guide
            if shutil.which("lispect") and shutil.which("z3"):
                face_plan = json.loads(await call("astrally_face_workflow"))
                assert len(face_plan["phases"]) == 10 and len(face_plan["views"]) == 50
            guide = await call("astrally_guide", name="humanoit-character")
            assert "Humanoit" in guide and "dialogue-cues" in guide

            patterns = json.loads(await call("astrally_lighting_plan"))
            assert len(patterns) == 14 and "reflective-prop" in patterns
            settings = dict(
                pattern="dialogue-close",
                narrative_focus="eyes",
                reference="board-7",
                targets=["actor.face"],
                protected=["window"],
                motivated_by="side window",
                frame_kind="dialogue",
                transition="continuous",
            )
            (tmp_path / "lighting.json").write_text(json.dumps(settings))
            result = json.loads(await call("astrally_lighting_plan", brief="lighting.json"))
            assert result["human_approval"] == "pending"
            assert "OKLCH" in await call("astrally_guide", name="color-quality")
            frame = tmp_path / "color.png"
            Image.new("RGBA", (3, 2), (255, 32, 0, 127)).save(frame)
            colors = json.loads(
                await call("astrally_color_quality", frame=frame.name, swatches=["#E9604D"])
            )
            assert result["color_quality"] == colors["recommendations"]
            assert colors["swatches"][0]["oklch"]["L"] == pytest.approx(0.659905)
            assert colors["frame"]["any_255"] == 6 and colors["frame"]["true_white"] == 0
            assert colors["human_approval"] == "pending"
            (tmp_path / "linked.png").symlink_to(frame)
            for path in ("../color.png", str(frame), "linked.png", "lighting.json"):
                assert (await client.call_tool("astrally_color_quality", {"frame": path})).isError
            assert result["lock"] and result["targets"] == ["actor.face"]
            assert "カット照明" in await call("astrally_guide", name="shot-lighting")
            for path in ("../lighting.json", str(tmp_path / "lighting.json")):
                assert (await client.call_tool("astrally_lighting_plan", {"brief": path})).isError

            await check_atlas(call, client, tmp_path)
            await check_event_review(call, client, tmp_path)
            await check_cut_report(call, client, tmp_path)
            await check_estimate(call, client, tmp_path)
            assert (await client.call_tool("astrally_context", {"cursor": "invalid"})).isError

            from astrally.procedural.compiler import build

            source = tmp_path / "world.json"
            source.write_text(
                json.dumps(
                    dict(
                        version="astrally.world/2",
                        seed=1,
                        generators=dict(
                            trolley=dict(
                                type="physics.body", size_m=[1, 1, 1], velocity_m_s=[1, 0, 0]
                            )
                        ),
                    )
                )
            )
            assert json.loads(await call("astrally_check", files=["world.json"]))["valid"]
            build(source, tmp_path / "graph")
            status = json.loads(await call("astrally_world_query", directory="graph", seconds=0.5))
            assert status["objects"][0]["position"] == [0.5, 0, 0]
            await check_world_samples(call, client, status["objects"][0]["id"])
            for cell in (tmp_path / "graph/cells").glob("*.bin"):
                cell.write_bytes(b"changed")
            stale = dict(directory="graph", seconds=[0, 0.5])
            assert (await client.call_tool("astrally_world_query", stale)).isError
            assert not (tmp_path / "graph/lock").exists()
            assert (await client.call_tool("astrally_world_query", {"directory": ".."})).isError

            brief = "駅の看板がちらつく"
            assert json.loads(await call("astrally_plan")) == {
                key: row["title"] for key, row in read_cards(CARDS).items()
            }
            summary = json.loads(await call("astrally_plan", brief=brief))
            assert list(summary) == ["route"]
            card = read_cards(CARDS)["route"]
            assert summary["route"] == {k: card[k] for k in ("title", "build", "check", "repair")}
            full = await call("astrally_plan", ids=["route"], full=True)
            assert json.loads(full) == {"route": card}
            plan = json.loads(await call("astrally_plan", brief="UE5 airfield walkthrough"))
            assert "unreal-background" in plan
            guide = await call("astrally_guide", name="unreal-background")
            assert guide == (production_root() / "docs/UnrealBackground.md").read_text()
            plan = json.loads(await call("astrally_plan", brief="AI slopを消して"))
            assert 'astrally_guide(name="candid")' in plan["candid"]["build"]
            guide = await call("astrally_guide", name="candid")
            assert guide == (production_root() / "docs/CandidFootage.md").read_text()
            plan = json.loads(await call("astrally_plan", brief="AnyHair hair cards"))
            assert "astrally anyhair" in plan["anyhair"]["build"]
            guide = await call("astrally_guide", name="anyhair")
            assert guide == (production_root() / "docs/AnyHair.md").read_text()
            rig = "conceptual-smooth-rigging"
            plan = json.loads(await call("astrally_plan", brief="動く足場で足滑り"))
            assert "rig-motion-check" in plan[rig]["check"]
            guide = await call("astrally_guide", name=rig)
            assert guide == (production_root() / "docs/ConceptualSmoothRigging.md").read_text()
            sheet = json.loads(await call("astrally_japanimation", plan=[rig]))
            assert "rig-motion-check" in sheet["techniques"]["rig-contact"]["手順"]
            assert rig in sheet["sources"]["s73"]["url"]
            plan = json.loads(await call("astrally_plan", brief="UniMate text-to-motion"))
            assert "CC BY-NC 4.0" in plan["unimate"]["build"]
            guide = await call("astrally_guide", name="unimate")
            assert guide == (production_root() / "docs/UniMateMotion.md").read_text()
            assert (await client.call_tool("astrally_plan", {"ids": ["route", "invalid"]})).isError
            assert (await client.call_tool("astrally_guide", {"name": "../private"})).isError
            skill = "astrally-image-board"
            assert skill in json.loads(await call("astrally_guide"))
            assert await call("astrally_guide", name=skill) == agent_context()["skills"][skill]
            assert "カメラだけの一周" in await call("astrally_guide", name="anime-character-studio")
            hits = json.loads(await call("astrally_guide", name=skill, query="ａｓｔｒａｌｌｙ"))
            assert hits["matches"][0]["name"] == skill
            assert "astrally" in hits["matches"][0]["excerpt"].lower()
            assert (await client.call_tool("astrally_guide", {"name": "..", "query": "a"})).isError
            assert (await client.call_tool("astrally_check", {"files": []})).isError
            response = await call("astrally_check", files=["minimal.yaml", lock.name])
            assert json.loads(response)["valid"]
            args = dict(lock=lock.name, shot="hero")
            shot = json.loads(await call("astrally_shot", **args))
            original = board.handoff(lock, "hero")
            original.pop("agent_context")
            assert shot == original
            await check_shot_batch(call, client, lock)
            source, folder = make_captures(tmp_path)
            fit = json.loads(await call("astrally_fit", lock=lock.name, source=source.name))
            assert not fit["face_edges"]["passed"]
            assert fit["exact"] and not fit["art_approved"] and not (folder / "review").exists()
            (tmp_path / "back.png").write_bytes(b"changed")
            assert (await client.call_tool("astrally_shot", args)).isError
            stale = dict(lock=lock.name, shot=["close", "hero"])
            assert (await client.call_tool("astrally_shot", stale)).isError
            result = json.loads(await call("astrally_check", files=[lock.name, "minimal.yaml"]))
            assert not result["valid"] and "stale" in result["results"][0]["error"]
            assert result["results"][1]["kind"] == "character"

    asyncio.run(asyncio.wait_for(exercise(), timeout=30))


def test_context_rejects_changed_revision(monkeypatch):
    monkeypatch.setattr("astrally.mcp.agent_context", lambda: {"a": "駅" * 512})
    cursor = context_page("", 256)["next_cursor"]
    monkeypatch.setattr("astrally.mcp.agent_context", lambda: {"a": "海" * 512})
    with pytest.raises(ValueError, match="changed briefing"):
        context_page(cursor, 256)


def test_guide_search():
    root = production_root()
    assert "check-vfx" in guide_lookup(root, "vfx", "")
    hits = json.loads(guide_lookup(root, "", "Blender"))
    assert hits["total"] > 8 and len(hits["matches"]) == 8
    assert len({h["name"] for h in hits["matches"]}) == 8
    more = json.loads(guide_lookup(root, "", "Blender", hits["next_offset"]))
    assert more["matches"] and more["total"] == hits["total"]
    assert {h["name"] for h in more["matches"]}.isdisjoint(h["name"] for h in hits["matches"])
    assert guide_lookup(root, "docs/FaceEdges.md", "") == guide_lookup(root, "face-to-face", "")
    for hit in hits["matches"]:
        line = guide_lookup(root, hit["name"], "").splitlines()[hit["line"] - 1]
        assert hit["excerpt"] in line and len(hit["excerpt"]) <= 280
    assert json.loads(guide_lookup(root, "", "駅の看板がちらつく"))["matches"]
    assert not json.loads(guide_lookup(root, "", "no-such-phrase-1357"))["matches"]
    with pytest.raises(ValueError, match="nonempty"):
        guide_lookup(root, "", "　")


def test_character_review_batch(tmp_path):
    from test_character_art import add_test_reviews
    from test_turnaround import _design

    add_test_reviews(tmp_path, _design(tmp_path))
    files = ["master.json", "sheet.json"]
    result = check_files(tmp_path, files)
    assert result["valid"]
    for row in result["results"]:
        assert row["evidence_valid"] and not row["art_approved"]
        assert row["review_sha256"] == sha256(tmp_path / row["file"])
    (tmp_path / "design.blend").write_bytes(b"changed")
    result = check_files(tmp_path, files)
    assert not result["valid"] and "stale" in result["results"][1]["error"]


def test_workflow_cache_invalidates(tmp_path):
    path = tmp_path / "cards.md"
    shutil.copy(CARDS, path)
    lookup = workflow_lookup(path)
    brief = "Three JS city sign"
    hits = search(read_cards(path), brief)
    assert list(lookup(brief, None, False)) == list(hits)[:2]
    unknown = lookup("credit calculator", None, False)
    assert unknown["matches"] == [] and "astrally_guide" in unknown["next"]
    path.write_text(path.read_text().replace("station signs", "credit station signs"))
    assert "route" in lookup("credit calculator", None, False)
    path.write_text("")
    with pytest.raises(ValueError, match="No workflows"):
        lookup(brief, None, False)


def test_batch_scope_and_pins(tmp_path):
    shutil.copytree(ROOT / "examples/world", tmp_path / "world")
    parts = tmp_path / "parts.json"
    parts.write_text(
        json.dumps(
            {
                "version": "astrally.creation/1",
                "parts": {
                    "base": {"kind": "prop"},
                    "hero": {"kind": "character", "performance": "unimate"},
                    "fringe": {"kind": "hair", "authoring": "anyhair"},
                },
            }
        )
    )
    files = ["world/terrace.json", "parts.json"]
    result = check_files(tmp_path, files)
    assert result["valid"]
    world, plan = result["results"]
    assert world["technical_only"] and world["shots"] == 2
    assert plan["parts"]["hero"]["geometry"] == "Blender"
    assert plan["parts"]["hero"]["performance"]["source"] == "UniMate"
    assert plan["parts"]["fringe"]["handoff"]["authoring"] == "AnyHair"
    assert plan["parts"]["base"]["geometry"] == "Sculta"
    (tmp_path / "world/banner.jpg").write_bytes(b"changed")
    (tmp_path / "linked.json").symlink_to(parts)
    parts.write_text('{"version":"astrally.creation/1","parts":{}}')
    bad = check_files(tmp_path, [*files, "../parts.json", "linked.json", str(parts)])
    assert not bad["valid"] and all("error" in row for row in bad["results"])
    assert "stale" in bad["results"][0]["error"]
    assert bad["results"][1]["error"][0][0] == "parts"


def test_fit_rechecks_all_views_without_writing(tmp_path):
    lock = make_lock(tmp_path)
    source, folder = make_captures(tmp_path)
    report = fit_summary(tmp_path, lock.name, source.name)
    assert report["exact"] and report["panels"] == 13
    assert report["quality"] is None and not report["art_approved"]
    path = folder / "back_left.png"
    with Image.open(path) as image:
        cg = image.copy()
    cg.putpixel((0, 0), (60, 6, 100, 254))
    cg.save(path)
    report = fit_summary(tmp_path, lock.name, source.name)
    assert report["initial_fit"]["passed"] and not report["exact"]
    assert report["different_pixels"] == {"back_left": 1}
    cg.putalpha(100)
    cg.save(path)
    report = fit_summary(tmp_path, lock.name, source.name)
    assert report["initial_fit"]["below_target"] == ["back_left"]
    assert report["weakest_bounds"] == [0, 0, 32, 32]
    assert not (folder / "review").exists()
    path.unlink()
    path.symlink_to(tmp_path / "back_left.png")
    with pytest.raises(ValueError, match="Linked"):
        fit_summary(tmp_path, lock.name, source.name)
