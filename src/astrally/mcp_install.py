"""Manage only Astrally's stdio entry in the current user's Codex configuration."""

import json
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

ARGS = ["-I", "-m", "astrally.cli", "mcp", "global-stdio"]


def _codex(*args):
    exe = shutil.which("codex") or (
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
    )
    if not os.access(exe, os.X_OK):
        raise ValueError("Install the Codex CLI first")
    # Run outside the project to avoid mistaking a local override for a global entry.
    result = subprocess.run(
        [str(Path(exe).absolute()), "mcp", *args],
        cwd="/",
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise ValueError(f"codex mcp {args[0]} failed: {result.stderr.strip()[-500:]}")
    return result.stdout


def _server():
    rows = json.loads(_codex("list", "--json"))
    if not isinstance(rows, list) or any(
        not isinstance(r, dict) or not r.get("name") for r in rows
    ):
        raise ValueError("Unexpected Codex server list")
    return next((r for r in rows if r["name"] == "astrally"), None)


def manage(action):
    row = _server()
    if row is not None:
        connection = row.get("transport", {})
        if not (
            connection.get("type") == "stdio"
            and connection.get("command") == sys.executable
            and connection.get("args") == ARGS
            and not connection.get("cwd")
            and not connection.get("env")
            and not connection.get("env_vars")
        ):
            raise ValueError(
                "A different Codex MCP entry named astrally already exists. Preserved it."
            )
    if action == "install":
        if find_spec("mcp") is None:
            raise ValueError("Install Astrally with the mcp extra first")
        if row is None:
            _codex("add", "astrally", "--", sys.executable, *ARGS)
            return manage("verify")
        if row.get("enabled") is not True:
            raise ValueError("The existing Astrally MCP entry is disabled in Codex")
    elif action == "verify":
        if not row or row.get("enabled") is not True:
            raise ValueError("Codex did not enable the requested Astrally MCP entry")
    elif action == "uninstall" and row:
        _codex("remove", "astrally")
        if _server() is not None:
            raise ValueError("Codex still lists the Astrally MCP entry")
        row = None
    return dict(
        name="astrally",
        scope="global",
        client="codex",
        installed=row is not None,
        enabled=bool(row and row.get("enabled")),
        command=sys.executable if row else None,
    )
