"""Test the Tawawa guide and the fixed solver boundary."""

import asyncio
import json
import shutil
import struct
import subprocess
import sys

import numpy as np
import pytest

from astrally.docs.scene import scene_skills


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", *args],
        capture_output=True,
        text=True,
        timeout=45,
    )


def test_tawawa_guide_follows_named_shots():
    report = scene_skills(
        {
            "a": "Use Tawawa_Engine",
            "b": "Use Ｔａｗａｗａ",
            "c": "Use an IK rig",
            "d": "tawawamotion",
            "e": "Add subtle torso follow-through during the walk",
            "f": "髪の揺れを調整",
            "g": "歩行時の胸の二次動作を調整",
        }
    )
    assert report["tawawa"]["shots"] == ["a", "b", "e", "g"]
    guide = cli("docs", "prompts", "tawawa")
    assert guide.returncode == 0, guide.stderr
    assert guide.stdout.strip() == report["tawawa"]["guide"]
    assert guide.stdout.strip() in cli("docs", "scene", "--task", "Use Tawawa").stdout


@pytest.mark.usefixtures("standalone_install")
def test_tawawa_requires_adult_confirmation(tmp_path):
    output = tmp_path / "take"
    result = cli("tawawa-bake", str(output))
    assert result.returncode == 2
    assert "--adult" in result.stderr
    assert not output.exists()


@pytest.fixture
def tawawa_tools():
    from astrally.scripts.cel_law import tool_path

    if not shutil.which("node") or any(
        not shutil.which(name, path=tool_path()) for name in ("lispect", "z3")
    ):
        pytest.skip("Tawawa integration needs Node.js, Lispect and Z3")


@pytest.mark.usefixtures("tawawa_tools")
def test_tawawa_bundled_solver_and_lispect(tmp_path):
    output = tmp_path / "take"
    result = cli("--json", "tawawa-bake", str(output), "--adult", "--frames", "60")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report == json.loads((output / "reference.json").read_text())
    assert report["frames"] == 60
    assert report["exact_reopens"] == 21
    assert report["lispect"]["theorems"] == 5
    assert (output / "displacements.f64le").stat().st_size == 60 * 246 * 3 * 8
    mesh = (output / "motion.mdd").read_bytes()
    assert struct.unpack_from(">ii", mesh) == (60, 1300)
    assert len(mesh) == 8 + 60 * (4 + 1300 * 12)
    assert struct.unpack_from(">f", mesh, 8)[0] == pytest.approx(1 / 60)
    assert (output / "torso.obj").is_file()


@pytest.mark.usefixtures("standalone_install", "tawawa_tools")
def test_tawawa_transfers_explicit_weights(tmp_path):
    output = tmp_path / "take"
    binding = tmp_path / "bind.json"
    binding.write_text(
        json.dumps(
            {
                "schema": "astrally.tawawa-bind/1",
                "positions": [[0, 0, 0], [1, 2, 3]],
                "source_to_target": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
                "weights": [{"target": 1, "sources": [[100, 0.5]]}],
            }
        )
    )
    result = cli(
        "--json", "tawawa-bake", str(output), "--adult", "--frames", "12", "--bind", str(binding)
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    displacements = np.fromfile(output / "displacements.f64le", dtype="<f8").reshape(12, 246, 3)
    with (output / "motion.mdd").open("rb") as cache:
        assert struct.unpack(">ii", cache.read(8)) == (12, 2)
        cache.read(12 * 4)
        points = np.fromfile(cache, dtype=">f4").reshape(12, 2, 3)
    source = displacements[:, report["vertices"].index(100)]
    expected = source[:, [0, 2, 1]] * [0.5, -0.5, 0.5] + [1, 2, 3]
    assert report["mapped_vertices"] == 1
    np.testing.assert_array_equal(points[:, 0], np.zeros((12, 3)))
    np.testing.assert_array_equal(points[:, 1], expected.astype("f4"))

    altered = tmp_path / "altered"
    asset = altered / "assets/model-data.js"
    asset.parent.mkdir(parents=True)
    asset.write_text("Altered engine data")
    rejected = tmp_path / "rejected"
    result = cli("tawawa-bake", str(rejected), "--adult", "--checkout", str(altered))
    assert result.returncode == 2
    assert "Tawawa input differs" in result.stderr
    assert not rejected.exists()


@pytest.mark.usefixtures("tawawa_tools")
def test_mcp_routes_and_bakes_without_engine_in_brief(tmp_path, gateway_mode):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "astrally.cli", "mcp", "global-stdio"],
        cwd=tmp_path,
    )

    async def exercise():
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            info = await client.initialize()
            assert "torso secondary motion" in info.instructions
            tool = "astrally_tawawa_bake"
            assert tool in {item.name for item in (await client.list_tools()).tools}
            for brief in (
                "Add torso follow-through on an adult anime walk",
                "成人キャラの胸の揺れ",
            ):
                plan = await client.call_tool("astrally_plan", {"brief": brief})
                assert not plan.isError, plan.content
                assert tool in json.loads(plan.content[0].text)["tawawa"]["build"]
            unrelated = await client.call_tool(
                "astrally_plan", {"brief": "Add secondary hair motion"}
            )
            assert "tawawa" not in json.loads(unrelated.content[0].text)
            request = {"out": "walk", "adult": True, "frames": 12}
            assert (await client.call_tool(tool, dict(request, adult=False))).isError
            assert (await client.call_tool(tool, dict(request, out="../elsewhere"))).isError
            if gateway_mode:
                denied = await client.call_tool(tool, dict(request, binding="character.json"))
                assert denied.isError and "registered production workflow" in denied.content[0].text
            result = await client.call_tool(tool, request)
            assert not result.isError, result.content
            receipt = json.loads(result.content[0].text)
            assert receipt["frames"] == 12 and receipt["lispect"]["status"] == "proved"
            assert (tmp_path / receipt["files"]["cache"]).is_file()
            assert (await client.call_tool(tool, request)).isError

    asyncio.run(asyncio.wait_for(exercise(), timeout=30))
