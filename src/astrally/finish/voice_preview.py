"""Local chibi-tts scratch dialogue on the finishing edit clock."""

from __future__ import annotations

import json
import shutil
import subprocess
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from astrally.core.clock_math import sample_at_edit_frame
from astrally.movie.project import Name, Record, Text, read_json, sha256

from .storage import new_take, write
from .timeline import Sound, mix


class Line(Record):
    id: Name
    text: Text = Field(max_length=500)
    voice: Literal["mio", "yamato"]
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    speed: float = Field(default=1.0, ge=0.5, le=2, allow_inf_nan=False)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


class Preview(Record):
    fps: Text
    frames: int = Field(gt=0)
    lines: list[Line] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_clock(self):
        if not 1 <= Fraction(self.fps) <= 240 or self.tick(self.frames) > 48000 * 600:
            raise ValueError("Expected 1–240 fps and no more than 10 minutes of preview")
        if len({x.id for x in self.lines}) != len(self.lines):
            raise ValueError("Voice preview line IDs must be unique")
        end = 0
        for line in sorted(self.lines, key=lambda x: x.start):
            if not end <= line.start < line.end <= self.frames:
                raise ValueError(f"Overlapping or invalid voice cue: {line.id}")
            end = line.end
        return self

    def tick(self, frame):
        return sample_at_edit_frame(frame, 48000, self.fps)


@dataclass(frozen=True)
class ScratchMix:
    clock: Preview
    audio: list[Sound]

    @property
    def frames(self):
        return self.clock.frames

    def tick(self, frame):
        return self.clock.tick(frame)


@dataclass(frozen=True)
class ScratchAssets:
    work: Path

    def path(self, name):
        return (self.work / name).resolve(strict=True)


def local_pins(engine, model, yomi, words):
    command = shutil.which(engine)
    if not command:
        raise FileNotFoundError("chibi-tts was not found; pass the installed local --engine path")
    paths = [Path(command), words]
    for folder in (model, yomi):
        paths.extend(folder / name for name in ("config.json", "model.safetensors"))
    return Path(command).absolute(), {p: sha256(p) for p in paths}


def synthesize(command, model, yomi, words, line, scratch, target):
    text, raw = scratch / "line.txt", scratch / "native.wav"
    text.write_text(line.text, encoding="utf-8")
    raw.unlink(missing_ok=True)
    proc = subprocess.run(
        [str(command), "speak", "--model", str(model), "--yomi", str(yomi),
         "--yomi-words", str(words), "--voice", line.voice, "--text-file", str(text),
         "--device", "cpu", "--speed", str(line.speed), "--seed", str(line.seed),
         "--output", str(raw)],
        check=False, capture_output=True, timeout=120,
    )
    if proc.returncode or not raw.is_file():
        raise ValueError(f"Local chibi-tts did not produce audio for {line.id} (exit {proc.returncode})")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_entries", "stream=sample_rate,channels",
         "-of", "json", str(raw)], check=True, capture_output=True, text=True, timeout=15,
    )
    streams = json.loads(probe.stdout)["streams"]
    if len(streams) != 1 or (streams[0].get("sample_rate"), streams[0].get("channels")) != ("24000", 1):
        raise ValueError(f"{line.id}: expected upstream 24 kHz mono")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-i", str(raw),
         "-map", "0:a:0", "-ar", "48000", "-c:a", "pcm_s16le", str(target)],
        check=True, timeout=30,
    )


def conform_line(path, planned, line_id):
    with wave.open(str(path), "rb") as src:
        if src.getparams()[:3] != (1, 2, 48000):
            raise ValueError(f"{line_id}: invalid offline preview PCM")
        actual = src.getnframes()
        samples = src.readframes(actual)
    if not any(samples) or len(samples) != actual * 2:
        raise ValueError(f"{line_id}: empty, silent or truncated speech")
    if actual < planned:
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, 48000, planned, "NONE", ""))
            out.writeframes(samples + bytes((planned - actual) * 2))
    return actual


def run(source, destination, engine, model, yomi, words):
    from tempfile import TemporaryDirectory

    digest = sha256(source)
    spec = Preview.model_validate(read_json(source))
    model, yomi, words = (p.resolve(strict=True) for p in (model, yomi, words))
    command, pins = local_pins(engine, model, yomi, words)
    with new_take(destination) as work, TemporaryDirectory(dir=work) as stage:
        scratch = Path(stage)
        clips, rows = [], []
        assets = ScratchAssets(work)
        for line in sorted(spec.lines, key=lambda x: x.start):
            name = f"{line.id}-scratch.wav"
            out = work / name
            margin = spec.tick(line.end) - spec.tick(line.start)
            synthesize(command, model, yomi, words, line, scratch, out)
            actual = conform_line(out, margin, line.id)
            rows.append(dict(id=line.id, voice=line.voice, range=[line.start,line.end],
                             audio_samples=actual, slot_samples=margin,
                             overrun_samples=max(0, actual - margin), file=name, sha256=sha256(out)))
            clips.append(Sound(path=name, stem="dialogue-preview", start=line.start, end=line.end,
                               preview_only=True))
        if sha256(source) != digest or any(sha256(p) != pin for p, pin in pins.items()):
            raise ValueError("Voice preview inputs changed during synthesis")
        good = not any(r["overrun_samples"] for r in rows)
        result = dict(status="ready" if good else "overrun", purpose="scratch_dialogue_only",
                      fps=spec.fps, frames=spec.frames, sample_rate=48000, input_sha256=digest,
                      lines=rows, models_sha256={role: {f: pins[root / f] for f in ("config.json", "model.safetensors")}
                                     for role, root in (("tts", model), ("yomi", yomi))},
                      dictionary_sha256=pins[words])
        if good:
            audio = mix(ScratchMix(spec, clips), assets)
            fragment = [row.model_dump() for row in clips]
            write(work / "preview-audio.json", {"audio": fragment})
            result.update(preview="mix.wav", preview_sha256=sha256(work / "mix.wav"), audio=audio)
        write(work / "voice-preview.json", result)
    return result
