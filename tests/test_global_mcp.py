"""Test Codex registration in a disposable CODEX_HOME and talk to the saved command."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image


def cli(home, *args):
    env = dict(os.environ, CODEX_HOME=str(home))
    return subprocess.run(
        [sys.executable, "-I", "-m", "astrally.cli", "mcp", *args],
        env=env,
        cwd=home,
        text=True,
        capture_output=True,
        timeout=20,
    )


def codex(home, *args):
    return subprocess.run(
        ["codex", "mcp", *args],
        env=dict(os.environ, CODEX_HOME=str(home)),
        cwd=home,
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )


@pytest.mark.skipif(not shutil.which("codex"), reason="Codex CLI required")
def test_global_install_stdio_and_uninstall(tmp_path, gateway_mode):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    codex(tmp_path, "add", "other", "--", "/usr/bin/true")
    result = cli(tmp_path, "install", "--global")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["installed"]
    config = (tmp_path / "config.toml").read_bytes()
    assert cli(tmp_path, "--global").returncode == 0
    assert config == (tmp_path / "config.toml").read_bytes()
    assert json.loads(cli(tmp_path, "status").stdout)["installed"]
    row = json.loads(codex(tmp_path, "get", "--json", "astrally").stdout)["transport"]
    assert row["args"] == ["-I", "-m", "astrally.cli", "mcp", "global-stdio"]
    assert row["cwd"] is None and Path(row["command"]).is_absolute()
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    async def check():
        params = StdioServerParameters(command=row["command"], args=row["args"], cwd=workspace)
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            await client.send_ping()
            tools = {t.name for t in (await client.list_tools()).tools}
            assert {"astrally_plan", "astrally_face_inventory", "astrally_tawawa_bake"} <= tools
            assert ("astrally_gateway" in tools) == gateway_mode
            assert ("astrally_check" in tools) != gateway_mode
            assert "astrally_finish_render" not in tools
            assert {"astrally_quality_plan", "astrally_reference_score"} <= tools
            assert not (await client.call_tool("astrally_plan", {})).isError
            assert not list(workspace.iterdir())
            art = Image.new("RGBA", (100, 100), (255, 255, 255, 0))
            art.paste((255, 255, 255, 255), (25, 20, 75, 80))
            art.paste((255, 255, 255, 48), (24, 20, 25, 80))
            art.save(workspace / "ideal.png")
            art.paste((255, 255, 255, 112), (24, 20, 25, 80))
            art.save(workspace / "halo.png")
            result = await client.call_tool("astrally_reference_score", {
                "ideal": "ideal.png", "candidates": ["ideal.png", "halo.png"],
            })
            assert not result.isError, result.content
            first, last = json.loads(result.content[0].text)["rounds"]
            assert first["passed"] and not last["passed"]
            assert last["lispect"]["status"] == "proved"
            assert last["registration"]["antialias_max_rgb_delta"] == {"black": 64, "white": 0}
            assert {p.name for p in workspace.iterdir()} == {"ideal.png", "halo.png"}
            for path in (str(workspace / "ideal.png"), "../outside.png"):
                assert (await client.call_tool("astrally_reference_score", {
                    "ideal": "ideal.png", "candidates": [path],
                })).isError
            guard = workspace / ".astrally"
            guard.mkdir()
            (guard / "guard.json").write_text("{}")
            names = {t.name for t in (await client.list_tools()).tools}
            assert "astrally_plan" in names and "astrally_face_actor" not in names
            assert "astrally_tawawa_bake" not in names
            plan = await client.call_tool("astrally_quality_plan", {"stages": ["still"]})
            assert not plan.isError
            quality = json.loads(plan.content[0].text)
            assert quality["execution"]["protected"]
            assert not quality["stages"]["still"]["mcp"]["astrally_reference_score"]
            assert (await client.call_tool("astrally_reference_score", {
                "ideal": "x", "candidates": ["y"],
            })).isError
            assert (await client.call_tool("astrally_check", {"files": ["x"]})).isError

    asyncio.run(check())
    for _ in range(2):
        assert cli(tmp_path, "uninstall").returncode == 0
    assert [t["name"] for t in json.loads(codex(tmp_path, "list", "--json").stdout)] == ["other"]


@pytest.mark.skipif(not shutil.which("codex"), reason="Codex CLI required")
def test_other_mcp_registration_preserved(tmp_path):
    codex(tmp_path, "add", "astrally", "--", "/usr/bin/true")
    original = (tmp_path / "config.toml").read_bytes()
    for args in [
        ("install",),
        ("uninstall",),
        ("install", "--allow-finish-render"),
        ("install", "--root", str(tmp_path)),
    ]:
        assert cli(tmp_path, *args).returncode == 2
        assert original == (tmp_path / "config.toml").read_bytes()
