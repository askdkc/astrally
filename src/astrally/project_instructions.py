"""Install the README's production instructions before a project agent starts."""

from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

from astrally.docs.production import production_root

USAGE = "ASTRALLY-AI-USAGE.md"
BLOCK = """## Astrally Production

Before executing any Astrally production command,
read ASTRALLY-AI-USAGE.md in full and follow its instructions.

Load the complete Astrally agent context, select the
appropriate production engines, and verify actual
artifacts against the director's acceptance criteria."""
RESOURCES = """## Astrally project resources

Read project_resources in the current Astrally context before requesting source material.
Refresh with `astrally agent context --resources-only` from this project or a subdirectory.
Check the designated local files, ZIP entries and earlier project work first.
Do not request another upload merely because a local image is absent from chat.
Keep source availability, provenance, worker access and artistic approval separate."""


def _install(path: Path, content: bytes, *, append: bool = False) -> None:
    # Never follow a project link or append to a file shared with another project.
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Expected an unlinked project file: {path}")
    if path.exists():
        if not append and path.stat().st_size:
            return
        if append and content.decode().rstrip() in path.read_text(encoding="utf-8"):
            return
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o644), "a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a private regular project file: {path}")
        stream.seek(0)
        previous = stream.read()
        if previous:
            if not append or content.rstrip() in previous.replace(b"\r\n", b"\n"):
                return
            newline = b"\r\n" if b"\r\n" in previous else b"\n"
            separator = newline if previous.endswith(b"\n") else newline * 2
            content = separator + content.replace(b"\n", newline)
        stream.write(content)
        stream.flush()


def ensure_project(root: Path, *, initialized: bool = False) -> None:
    """Keep project edits and add the production block at most once."""
    root = root.resolve(strict=True)
    _install(root / USAGE, (production_root() / USAGE).read_bytes())
    _install(root / "AGENTS.md", (BLOCK + "\n").encode(), append=True)
    if initialized:
        _install(root / "AGENTS.md", (RESOURCES + "\n").encode(), append=True)
