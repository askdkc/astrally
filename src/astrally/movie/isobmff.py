"""Local ISO BMFF byte I/O. Lispect interprets and writes the atom payloads."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from astrally import lispect

MAX_METADATA = 8 * 1024**2
PROGRAM = Path(__file__).with_suffix(".lisp")
MOV_SUFFIXES = {".mov", ".mp4", ".m4v"}


class Movie(NamedTuple):
    metadata: bytes
    data: tuple[tuple[int, int], ...]  # (start, stop) for each mdat payload


def read_atoms(stream, size: int) -> Movie | None:
    """Locate metadata and media ranges without reading compressed samples."""
    metadata = None
    data = []
    cursor = 0
    while cursor < size:
        stream.seek(cursor)
        head = stream.read(8)
        if len(head) != 8:
            return None
        length, name = struct.unpack(">I4s", head)
        header = 8
        if length == 1:
            extended = stream.read(8)
            if len(extended) != 8:
                return None
            (length,) = struct.unpack(">Q", extended)
            header = 16
        elif length == 0:
            length = size - cursor
        if length < header or length > size - cursor or name == b"moof":
            return None
        if name == b"moov":
            if metadata is not None or length - header > MAX_METADATA:
                return None
            metadata = stream.read(length - header)
            if len(metadata) != length - header:
                return None
        elif name == b"mdat" and length > header:
            data.append((cursor + header, cursor + length))
        cursor += length
    return Movie(metadata, tuple(data)) if metadata and data else None


def run(program: Path, metadata: bytes, *args: int) -> str | None:
    """Execute the bundled Lispect parser with data on stdin and an empty PATH."""
    if not (native := lispect.native_binary()):
        return None
    with TemporaryDirectory(prefix="astrally-mov-") as work:
        source = Path(work) / "media.lisp"
        source.write_bytes(PROGRAM.read_bytes() + b"\n" + program.read_bytes())
        result = subprocess.run(
            [native, "run", "--arm64", str(source), *map(str, args)],
            env={"PATH": ""},
            input=metadata.hex(),
            capture_output=True,
            encoding="ascii",
            timeout=30,
            check=False,
        )
    if result.returncode:
        raise ValueError("Lispect media operation failed: " + result.stderr.strip()[-500:])
    return result.stdout or None
