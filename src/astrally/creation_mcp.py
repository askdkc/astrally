"""Check the recipe over Astrally stdio and the unpublished draft over Rust Blender MCP."""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.blender_bridge import first_use
from astrally.blender_bridge.runner import require_blender_access, resolve_blender
from astrally.movie.project import fingerprint


def enabled(required: bool) -> bool:
    if required:
        return True
    choice = first_use.preference()
    return choice == "installed" or (choice is None and bool(os.getenv("ASTRALLY_BLENDER_MCP")))


def bridge_path() -> str:
    override = os.getenv("ASTRALLY_BLENDER_MCP")
    if override:
        return str(Path(override).expanduser().resolve(strict=True))
    native = Path.home() / "Library/Application Support/rust-blender-mcp/bin/rust-blender-mcp"
    if sys.platform == "darwin" and native.is_file():
        return str(native)
    path = shutil.which("rust-blender-mcp")
    if not path:
        raise ValueError("Rust Blender MCP required. Set ASTRALLY_BLENDER_MCP to its executable")
    return path


@asynccontextmanager
async def server(name, command, args, tools):
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError as exc:
        raise ValueError("Install astrally[mcp] for the 3D workflow") from exc

    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "HOME") if k in os.environ}
    if "astrally_face_workflow" in tools:
        from astrally.face.fitting import REVISION

        installed = Path.home() / ".local/share/astrally" / ("humanoit-" + REVISION)
        env["ASTRALLY_HUMANOIT_HOME"] = os.environ.get("ASTRALLY_HUMANOIT_HOME", str(installed))
    params = StdioServerParameters(command=command, args=args, env=env)
    try:
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            info = (await asyncio.wait_for(client.initialize(), 15)).serverInfo
            if info.name != name:
                raise ValueError(f"Unexpected server {info.name}")
            await asyncio.wait_for(client.send_ping(), 5)
            listed = await asyncio.wait_for(client.list_tools(), 10)
            missing = tools - {t.name for t in listed.tools}
            if missing:
                raise ValueError(f"Missing tools: {sorted(missing)}")
            yield client, info.version
    except Exception as exc:
        cause = exc
        while getattr(cause, "exceptions", None):
            cause = cause.exceptions[0]
        raise ValueError(f"{name} MCP: {cause or type(cause).__name__}") from exc


async def call(client, tool, timeout=30, **args):
    result = await asyncio.wait_for(client.call_tool(tool, args), timeout)
    if result.isError:
        raise ValueError(f"{tool}: {result.content[0].text if result.content else 'failed'}")
    return result


async def check_recipe(recipe, expected):
    from astrally.creation import HUMANOIT_PARTS

    character = any(part.kind in HUMANOIT_PARTS for part in recipe.parts.values())
    tools = {"astrally_check"}
    if character:
        tools.add("astrally_face_inventory")
    # Use the same in-memory revision as the builder, including explicitly set fields.
    with TemporaryDirectory() as folder:
        snapshot = recipe.model_dump(mode="json", exclude_unset=True)
        (Path(folder) / "parts.json").write_text(json.dumps(snapshot, allow_nan=False))
        args = ["-I", "-m", "astrally.cli", "mcp", "--root", folder]
        async with server("astrally", sys.executable, args, tools) as (client, version):
            report = dict(version=version, recipe_sha256=fingerprint(snapshot), tools=sorted(tools))
            if character:
                response = await call(client, "astrally_face_inventory")
                evidence = json.loads(response.content[0].text)
                if (
                    evidence["connected"] is not True
                    or evidence["preflight"]["result"]["ok"] is not True
                ):
                    raise ValueError("Character inventory or Lispect check failed")
                report["character"] = evidence
            response = await call(client, "astrally_check", files=["parts.json"])
            checked = json.loads(response.content[0].text)
            row = dict(file="parts.json", kind="routing", **expected)
            if checked["valid"] is not True or fingerprint(checked["results"]) != fingerprint(
                [row]
            ):
                raise ValueError("MCP rejected the recipe or returned a different creation plan")
            return report


async def check_scene(client, pid, draft, saved):
    info = (await call(client, "file", instance=pid, action="info")).structuredContent
    if (
        info["headless"] is not True
        or info["unsaved_changes"] is not False
        or not info["path"]
        or Path(info["path"]).resolve() != draft.resolve()
        or info["blender_version"] != saved["blender"]
    ):
        raise ValueError("MCP opened a different Blender revision")
    expected = saved["scene_objects"]
    objects = set()
    while True:
        offset = len(objects)
        result = await call(
            client, "scene", instance=pid, fields=["matrix"], offset=offset, limit=250
        )
        page = result.structuredContent
        if (
            page["revision"] != info["revision"]
            or page["offset"] != offset
            or page["total"] != len(expected)
            or not page["objects"]
        ):
            raise ValueError("Incomplete or changed MCP scene")
        for row in page["objects"]:
            name = row["name"]
            if name in objects or name not in expected or expected[name]["type"] != row["type"]:
                raise ValueError(f"Unexpected or duplicate Blender object: {name}")
            # The bridge rounds matrix elements to six decimal places.
            if not all(
                math.isclose(x, y, abs_tol=1e-6, rel_tol=0)
                for a, b in zip(expected[name]["matrix"], row["matrix"], strict=True)
                for x, y in zip(a, b, strict=True)
            ):
                raise ValueError(f"Changed MCP transform: {name}")
            objects.add(name)
        if page.get("next_offset") is None:
            break
        if page["next_offset"] != len(objects):
            raise ValueError("Missing MCP scene page")
    if objects != expected.keys():
        raise ValueError("Missing objects in MCP scene")
    render = (await call(client, "render", instance=pid, action="settings")).structuredContent
    settings = render["settings"]
    if (
        render["revision"] != info["revision"]
        or settings["frame"]["frame_current"] != saved["frame"]
    ):
        raise ValueError("MCP scene changed during inspection")
    return dict(
        pid=pid,
        revision=info["revision"],
        objects=len(objects),
        objects_sha256=fingerprint(expected),
        engine=settings["engine"]["engine"],
        camera=settings["engine"]["camera"],
        denoise=settings["denoise"],
        warnings=render["warnings"],
    )


async def check_draft(draft, saved, blender, timeout):
    require_blender_access()
    args = ["--exec", "off", "--blender", resolve_blender(blender), "serve"]
    tools = {"session", "file", "scene", "render"}
    async with server("rust-blender-mcp", bridge_path(), args, tools) as (client, version):
        listed = await call(client, "session", action="list")
        existing = {row["pid"] for row in (listed.structuredContent or {}).get("instances", [])}
        launch = await call(
            client,
            "session",
            timeout=timeout,
            action="launch",
            headless=True,
            factory_startup=True,
            file=str(draft.resolve()),
        )
        session = launch.structuredContent
        pid = session["pid"]
        if type(pid) is not int or pid <= 0 or pid in existing or session["headless"] is not True:
            raise ValueError("Expected a dedicated headless Blender session")
        try:
            report = await check_scene(client, pid, draft, saved)
        finally:
            await call(client, "session", action="close", pid=pid)
        return dict(version=version, tools=sorted(tools), closed=True, **report)
