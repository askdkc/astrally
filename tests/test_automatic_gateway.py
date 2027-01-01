"""The live test uses a disposable registry and a synthetic, non-project calibration task."""

import os
import sys

import pytest

from astrally.production import ai_team, automatic, host_policy

TASK = (
    "Create an editable technical color calibration chart for an automated test. "
    "One 192x128 opaque RGB image, no text or decorations. White background. "
    "Four equal filled squares, side 40 pixels, with upper left at (44,12), (108,12), "
    "(44,76), (108,76) respectively, solid #FF0000, #00FF00, #0000FF, #000000. "
    "Pixel aligned, no antialias. Save the editable Python source and PNG. "
)


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    return tmp_path / "chart"


@pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("RUN_ASTRALLY_CODEX") != "1",
    reason="requires Codex login and macOS worker isolation",
)
def test_live_ai_gateway(account):
    result = automatic.produce(account, task=TASK)
    assert result["status"] == "candidate", result
    assert result["scores"]["view.main"] == 1000000
    assert automatic.produce(account) == result


def test_gateway_restrictions_cli_and_mcp(tmp_path, monkeypatch, account, capsys):
    import asyncio

    from astrally import cli, mcp

    marker = tmp_path / "mandatory"
    marker.touch()
    monkeypatch.setattr(host_policy, "GATEWAY_MARKER", marker)
    monkeypatch.chdir(tmp_path)
    for args in [
        ["agent", "run", "--task", "Create a chart", "--", "/usr/bin/true"],
        ["world", "generate", "recipe.json", "--out", "world"],
        ["world", "sdf", "recipe.json", "--out", "preview.html"],
        ["model", "prop.sculta", "-o", "prop.glb"],
        ["create-3d", "parts.json", "--art-check"],
        ["blender", "--tool", "env_report"],
        ["build", "model.yaml", "--dry-run"],
        ["direct", "inbetween", "keys", "take", "--fps", "24"],
        ["finish", "render", "edit.json", "output"],
    ]:
        monkeypatch.setattr(sys, "argv", ["astrally", *args])
        assert cli.main() == 2
        assert "Lispect gateway" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [marker]

    async def check():
        for global_stdio in (True, False):
            server = mcp.create_server(
                tmp_path, global_stdio=global_stdio, allow_finish_render=True
            )
            names = {t.name for t in await server.list_tools()}
            assert {"astrally_gateway", "astrally_plan"} <= names
            for tool in (
                "astrally_master_register",
                "astrally_finish_render",
                "astrally_face_actor",
                "astrally_hair",
                "astrally_art_check",
                "astrally_check",
                "astrally_world_query",
            ):
                assert tool not in names
                with pytest.raises(ValueError, match="Host-supervised"):
                    await server.call_tool(tool, {})
            from mcp.server.fastmcp.exceptions import ToolError

            with pytest.raises(ToolError):
                await server.call_tool("astrally_gateway", {"project": "../unregistered"})

    asyncio.run(check())


def test_required_host_rejects_legacy_jobs(account, monkeypatch):
    from test_agent_workflow import options, setup
    from test_quality_supervision import fixture

    from astrally.movie.project import sha256
    from astrally.production import initialization, supervision, workflow

    marker = account.parent / "mandatory"
    marker.touch()
    monkeypatch.setattr(host_policy, "GATEWAY_MARKER", marker)
    account.mkdir()
    setup(account)
    with pytest.raises(ValueError, match="Lispect gateway"):
        workflow.Job(options(account))
    plan, workers = fixture(account)
    history = account / "history"
    with pytest.raises(ValueError, match="gateway"):
        initialization.initialize(account, plan, sha256(plan), history)
    with pytest.raises(ValueError, match="gateway"):
        supervision.run(plan, sha256(plan), history, workers, 1)
    assert not history.exists()
    assert not (account / host_policy.MARKER).exists()


def test_role_boundaries_and_registration(account, monkeypatch):
    import io

    from PIL import Image

    for bad in ("../escape", "/absolute", "."):
        with pytest.raises(ValueError):
            automatic.produce(account, task=TASK, views=[bad])
    assert not account.exists()
    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: ai_team.Path(sys.executable))
    sessions = []

    def ask(role, instruction, data, images, schema):
        sessions.append(role)
        if role in ("designer", "maker"):
            if role == "designer":
                assert not images
            else:
                assert len(images) == 1
            return dict(source=role, blocker="")
        if role == "inspector":
            assert data["source"] == "maker"
            return dict(
                editable="pass", brief="pass", diagnosis="Dimensions match", technical_limit=False
            )
        assert set(data) == {"task", "kind", "checks", "evidence"}
        return dict(
            checks=dict.fromkeys(data["checks"], "pass"),
            observations=dict.fromkeys(data["checks"], "Checked the four color regions"),
        )

    def render(source):
        image = Image.new("RGB", (32, 32), (255, 255, 255))
        image.paste((0, 20, 0), (0, 0, 16, 16))
        target = io.BytesIO()
        image.save(target, format="PNG", compress_level=1 if source == "designer" else 9)
        return {"art/main.png" if source == "designer" else "main.png": target.getvalue()}

    monkeypatch.setattr(ai_team, "ask", ask)
    monkeypatch.setattr(ai_team, "render", render)
    result = automatic.produce(account, task=TASK)
    assert sessions == ["designer", "reviewer", "maker", "inspector", "reviewer"]
    assert result["status"] == "candidate"
    assert result["scores"]["view.main"] == 1000000
    assert result == automatic.produce(account)
    assert len(sessions) == 5
    assert not list(account.rglob("*.key"))
    with pytest.raises(ValueError, match="Resume"):
        automatic.produce(account, task="Replace existing target")


def test_reopen_rejects_drift(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    (work / "scene.py").write_text("source")
    (work / "main.png").write_bytes(b"original")
    monkeypatch.setattr(ai_team, "render", lambda _: {"main.png": b"changed"})
    with pytest.raises(ValueError, match="reproduce"):
        ai_team._capture(tmp_path, dict(views=["main"]))


def test_pinned_board_prepare_and_mcp_resume(account, monkeypatch):
    import asyncio
    import json
    from pathlib import Path

    from PIL import Image

    from astrally import mcp
    from astrally.movie.project import read_json, sha256

    marker = account.parent / "mandatory"
    marker.touch()
    monkeypatch.setattr(host_policy, "GATEWAY_MARKER", marker)
    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: Path(sys.executable))
    src = account.parent / "ref.png"
    image = Image.new("RGB", (32, 32), (255, 255, 255))
    image.paste((10, 20, 30), (0, 0, 8, 8))
    image.save(src)
    result = automatic.produce(account, task=TASK, sources={"front": src}, prepare_only=True)
    assert result["status"] == "plan_pinned"
    assert read_json(account / "job.json")["references"] == {"art/front.png": sha256(src)}
    assert not (account / "history").exists()

    def run(path, pin, out, programs, budget, *, require_gateway):
        assert path == account / "job.json" and pin == result["pin"]
        assert programs is None and require_gateway and budget == 10
        return dict(status="pending", accepted_base=None)

    monkeypatch.setattr(automatic.supervision, "run", run)

    async def check():
        server = mcp.create_server(account, global_stdio=True)
        report = await server.call_tool("astrally_gateway", {})
        assert json.loads(report[0].text)["status"] == "pending"

    asyncio.run(check())


@pytest.mark.parametrize("generated", [True, False])
def test_ten_regional_comparisons(account, monkeypatch, generated):
    """Real scoring, replay and Lispect, with deterministic stand-ins for the AI workers."""
    import io
    import json

    from PIL import Image

    from astrally.movie.project import read_json

    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: ai_team.Path(sys.executable))
    attempts = []
    reviews = []

    def ask(role, instruction, data, images, schema):
        if role in ("designer", "maker"):
            if data["stage"] == "quality_board":
                return dict(source="ideal", blocker="")
            if role == "designer":
                assert "comparisons" not in data
            elif attempts:
                weak = data["comparisons"]["main"]["weakest_regions"][0]
                assert weak["color"] < 95 and weak["light"] > 0
            attempts.append(data["strategy"])
            return dict(source=str(len(attempts)), blocker="")
        if role == "inspector":
            return dict(
                editable="pass", brief="pass", diagnosis="Check color", technical_limit=False
            )
        assert "comparisons" not in data
        reviews.append(data["kind"])
        return dict(
            checks=dict.fromkeys(data["checks"], "pass"),
            observations=dict.fromkeys(data["checks"], "Checked the calibration region"),
        )

    def render(source):
        chart = Image.new("RGB", (96, 96), "white")
        level = 60 if source == "ideal" else 60 + 5 * (10 - int(source))
        chart.paste((level, level, level), (30, 30, 62, 62))
        stream = io.BytesIO()
        chart.save(stream, "PNG", compress_level=1 if source == "ideal" else 9)
        return {"art/main.png" if source == "ideal" else "main.png": stream.getvalue()}

    monkeypatch.setattr(ai_team, "ask", ask)
    monkeypatch.setattr(ai_team, "render", render)
    sources = {}
    if not generated:
        target = account.parent / "target.png"
        target.write_bytes(render("ideal")["art/main.png"])
        sources["main"] = target
    result = automatic.produce(
        account, task="Create an editable gray calibration square.", sources=sources
    )
    assert len(attempts) == len(result["reference_scores"]) == 10
    assert result["reference_scores"][-1]["views"]["main"]["minimum"] == 1_000_000
    assert attempts[4] == "independent_redesign"
    assert len(reviews) == 2
    assert result["quality_board"]["origin"] == ("generated" if generated else "pinned")
    assert result["status"] == "candidate" and not result["art_approved"]
    assert result["best"] == "r000009"
    assert result["scores"]["region.main"] == 1_000_000
    history = sorted((account / "history").glob("r*/result.json"))
    assert len(history) == 10
    rows = [read_json(p) for p in history]
    assert any(row["inspection"]["measurements"]["view.main"] >= 950000 for row in rows[:-1])
    for row in rows[:-1]:
        report = row["captures"]["main"]["reference_score"]
        assert report["lispect"]["status"] == "proved"
        assert report["minimum"] < 950000 and row["review"] is None
    assert automatic.produce(account) == result
    assert len(attempts) == 10
    rows[0]["captures"]["main"]["reference_score"]["minimum"] = 1_000_000
    history[0].write_text(json.dumps(rows[0]))
    with pytest.raises(ValueError, match="Changed gateway comparison"):
        automatic.produce(account)


def test_registered_layer_stack_uses_actual_captures(account, monkeypatch):
    import io

    from PIL import Image

    from astrally.movie.project import read_json

    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: ai_team.Path(sys.executable))
    calls = []

    def ask(role, instruction, data, images, schema):
        if role in ("maker", "designer"):
            assert data["bottom_to_top"] == ["paint", "cover"]
            if role == "designer":
                return dict(source="ideal", blocker="")
            if "comparisons" in data:
                details = data["comparisons"]["paint"]
                assert details["composite"]["exact"]
                assert details["registration"]["changed_pixels"] == 1
                return dict(source="fixed", blocker="")
            return dict(source="defect", blocker="")
        if role == "inspector":
            return dict(
                editable="pass", brief="pass", diagnosis="Check the layers", technical_limit=False
            )
        assert "layer_composite" in data["checks"]
        assert any("composite" in label for label, _ in images)
        assert "comparisons" not in data
        calls.append(data["kind"])
        return dict(
            checks=dict.fromkeys(data["checks"], "pass"),
            observations=dict.fromkeys(data["checks"], "Verified the calibration chart"),
        )

    def render(source):
        paint = Image.new("RGBA", (96, 96), "white")
        paint.paste((88, 90, 93, 255), (20, 20, 70, 70))
        cover = Image.new("RGBA", paint.size)
        cover.paste((30, 130, 220, 255), (25, 25, 60, 60))
        if source == "defect":
            paint.putpixel((42, 40), (89, 90, 93, 255))
        outputs = {}
        for name, im in (("paint", paint), ("cover", cover)):
            stream = io.BytesIO()
            im.save(stream, "PNG", compress_level=1 if source == "ideal" else 9)
            outputs[("art/" if source == "ideal" else "") + name + ".png"] = stream.getvalue()
        return outputs

    monkeypatch.setattr(ai_team, "ask", ask)
    monkeypatch.setattr(ai_team, "render", render)
    first = automatic.produce(
        account,
        task="Create an editable calibration chart.",
        engine="still",
        views=["paint", "cover"],
        layer_stack=True,
        budget=1,
    )
    assert first["status"] == "pending"
    assert first["scores"]["stack.composite"] == 1000000
    assert first["scores"]["rgba.paint"] < 1000000 and calls == ["quality_board"]
    final = automatic.produce(account, budget=1)
    assert final["status"] == "candidate" and not final["art_approved"]
    assert final["scores"]["rgba.paint"] == 1000000
    assert calls == ["quality_board", "artwork"]
    assert automatic.produce(account) == final
    report = read_json(account / "history/r000000/result.json")["captures"]["paint"]["stack"]
    assert not report["passed"] and report["registration"]["exact"]
    assert [r["name"] for r in report["layers"]] == ["paint", "cover"]
