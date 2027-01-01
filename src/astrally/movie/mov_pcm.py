"""Copy one AVC shot and its PCM WAV master into a new Lispect-authored MOV."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally import lispect

from . import isobmff
from .audio import wav_layout

PROGRAM = Path(__file__).with_suffix(".lisp")
READ_PROGRAM = PROGRAM.with_name("mov_pcm_read.lisp")


def _copy_exact(source, target, start: int, size: int) -> None:
    source.seek(start)
    while size:
        block = source.read(min(size, 1024 * 1024))
        if not block:
            raise ValueError("Source media was truncated during MOV assembly")
        target.write(block)
        size -= len(block)


def _identity(file) -> tuple[int, int, int, int]:
    data = os.fstat(file.fileno())
    return data.st_dev, data.st_ino, data.st_size, data.st_mtime_ns


def remux(clip: Path, master: Path, destination: Path) -> bool:
    """Return false before writing if the input needs the existing muxer."""
    if clip.suffix.lower() not in isobmff.MOV_SUFFIXES or not lispect.native_binary():
        return False
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Choose a fresh MOV output: {destination}")
    with clip.open("rb") as picture, master.open("rb") as sound:
        picture_pin, sound_pin = _identity(picture), _identity(sound)
        movie = isobmff.read_atoms(picture, picture_pin[2])
        if movie is None or len(movie.data) != 1:
            return False
        audio = wav_layout(master)
        if not os.path.samestat(os.fstat(sound.fileno()), master.stat()):
            raise ValueError("Master WAV changed during MOV assembly")
        lo, hi = movie.data[0]
        response = isobmff.run(PROGRAM, movie.metadata, lo, hi,
                              audio.channels, audio.rate, audio.samples)
        if response is None:
            return False
        headers = response.splitlines()
        if len(headers) != 3 or not all(headers):
            raise ValueError("Incomplete Lispect MOV metadata")
        start, separator, final = map(bytes.fromhex, headers)
        with TemporaryDirectory(dir=destination.parent, prefix=".astrally-mux-") as work:
            staged = Path(work) / "movie.mov"
            with staged.open("xb") as target:
                target.write(start)
                _copy_exact(picture, target, lo, hi - lo)
                target.write(separator)
                _copy_exact(sound, target, audio.offset, audio.samples * audio.channels * 2)
                target.write(final)
            if (_identity(picture), _identity(sound)) != (picture_pin, sound_pin):
                raise ValueError("Source media changed during MOV assembly")
            os.link(staged, destination)
    return True


def pcm_digest(path: Path, *, channels: int, rate: int, samples: int) -> str | None:
    """Hash stored little-endian PCM for the exact layout in the muxed movie."""
    if not lispect.native_binary():
        return None
    with path.open("rb") as movie:
        pin = _identity(movie)
        atoms = isobmff.read_atoms(movie, pin[2])
        if atoms is None:
            return None
        output = isobmff.run(READ_PROGRAM, atoms.metadata, channels, rate, samples)
        if output is None:
            return None
        start, stop = map(int, output.splitlines())
        if (start, stop) not in atoms.data or stop - start != samples * channels * 2:
            return None
        digest = hashlib.sha256()
        movie.seek(start)
        remaining = stop - start
        while remaining:
            block = movie.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError("Movie PCM was truncated during verification")
            digest.update(block)
            remaining -= len(block)
        if _identity(movie) != pin:
            raise ValueError("Movie changed during PCM verification")
    return digest.hexdigest()
