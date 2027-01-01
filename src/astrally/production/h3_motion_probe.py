"""Read local AVC track metadata for the MiniMax H3 preflight."""

import struct
import subprocess
from pathlib import Path

from astrally import lispect

PROGRAM = Path(__file__).with_suffix(".lisp")
MAX_METADATA = 8 * 1024**2


def _movie_atom(path):
    # Read the top-level headers without copying or decoding the media samples.
    size = path.stat().st_size
    movie = None
    has_media = False
    with path.open("rb") as stream:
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
                length, = struct.unpack(">Q", extended)
                header = 16
            elif length == 0:
                length = size - cursor
            if length < header or length > size - cursor or name == b"moof":
                return None
            if name == b"moov":
                if movie is not None or length - header > MAX_METADATA:
                    return None
                movie = stream.read(length - header)
                if len(movie) != length - header:
                    return None
            elif name == b"mdat" and length > header:
                has_media = True
            cursor += length
    return movie if has_media else None


def probe(path):
    if path.suffix.lower() not in {".mov", ".mp4", ".m4v"} or not (
        native := lispect.native_binary()
    ):
        return None
    if not (movie := _movie_atom(path)):
        return None
    result = subprocess.run(
        [native, "run", "--arm64", str(PROGRAM)],
        env={"PATH": ""},
        input=movie.hex(),
        capture_output=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    if result.returncode:
        raise ValueError("Lispect could not inspect the motion reference: " + result.stderr[-500:])
    if not result.stdout:
        return None
    width, height, rate = result.stdout.splitlines()
    return dict(width=int(width), height=int(height), avg_frame_rate=rate)
