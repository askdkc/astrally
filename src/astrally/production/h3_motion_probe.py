"""Read local AVC track metadata for the MiniMax H3 preflight."""

import os
from pathlib import Path

from astrally import lispect
from astrally.movie import isobmff

PROGRAM = Path(__file__).with_suffix(".lisp")


def probe(path):
    if path.suffix.lower() not in isobmff.MOV_SUFFIXES or not lispect.native_binary():
        return None
    with path.open("rb") as stream:
        movie = isobmff.read_atoms(stream, os.fstat(stream.fileno()).st_size)
    if movie is None or not (result := isobmff.run(PROGRAM, movie.metadata)):
        return None
    width, height, rate = result.splitlines()
    return dict(width=int(width), height=int(height), avg_frame_rate=rate)
