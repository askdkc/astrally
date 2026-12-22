"""Compile a voice sheet and audition original score cues on the picture clock."""

import shutil
import subprocess
import wave
from typing import Literal

import numpy as np
from pydantic import Field

from astrally.finish.storage import write
from astrally.finish.timeline import Sound, mix
from astrally.finish.voice_preview import Preview, ScratchAssets, conform_line
from astrally.movie.project import Record, Text, read_json, sha256

RATE = 48000


class Voice(Record):
    reference: Text | None = None
    say: Text | None = None
    chibi: Literal["mio", "yamato"] | None = None


class Note(Record):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    instrument: Literal["keys", "pad", "impact"]
    midi: int = Field(ge=21, le=108)
    gain: float = Field(gt=0, le=1, allow_inf_nan=False)


def prepare_sound(work, edit, sequence, dialogue):
    sheet = dict(
        fps=edit.fps,
        frames=edit.frames,
        sample_rate=RATE,
        lines=dialogue,
        review="pending",
    )
    sheet.update(sequence.model_dump(include={"voices", "score"}, exclude_none=True))
    write(work / "sound.json", sheet)
    if dialogue and sequence.voices and all(sequence.voices[d["speaker"]].chibi for d in dialogue):
        lines = [
            dict(
                id=d["id"],
                start=d["start"],
                end=d["end"],
                text=d["text"],
                voice=sequence.voices[d["speaker"]].chibi,
            )
            for d in dialogue
        ]
        spec = Preview(fps=edit.fps, frames=edit.frames, lines=lines)
        write(work / "dialogue.json", spec.model_dump())


def _say(voice, text, target):
    if not voice:
        raise ValueError("Assign a macOS say voice to each speaker or supply --voice-take")
    if "[[" in text:
        raise ValueError("Use plain dialogue without embedded say commands")
    native = target.with_suffix(".aiff")
    subprocess.run(
        ["say", "-v", voice, "-o", str(native), "-f", "-"],
        input=text.encode(),
        check=True,
        timeout=60,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-n",
            "-i",
            str(native),
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        check=True,
        timeout=30,
    )
    native.unlink()


def _activity(path, start):
    """First/last dry-signal threshold crossings, never phoneme or mouth keys."""
    with wave.open(str(path), "rb") as src:
        lo = hi = None
        while data := src.readframes(RATE):
            samples = np.frombuffer(data, "<i2")
            hits = np.flatnonzero((samples >= 328) | (samples <= -328))
            if hits.size:
                if lo is None:
                    lo = start + int(hits[0])
                hi = start + int(hits[-1]) + 1
            start += len(samples)
    return [lo, hi] if lo is not None else None


def _speech(work, edit, sequence, dialogue, take):
    pins, activity = {}, {}
    if take is not None:
        report = read_json(take / "voice-preview.json")
        spec = work / "dialogue.json"
        if (
            not spec.is_file()
            or report.get("status") != "ready"
            or report.get("input_sha256") != sha256(spec)
        ):
            raise ValueError("Expected a ready voice take matching this dialogue.json")
        pins = {row["id"]: row["sha256"] for row in report["lines"]}
    for line in dialogue:
        name = line["id"] + "-scratch.wav"
        path = work / "scratch" / name
        if take is None:
            voice = sequence.voices.get(line["speaker"])
            _say(voice.say if voice else None, line["text"], path)
        else:
            shutil.copyfile(take / name, path)
            if sha256(path) != pins.get(line["id"]):
                raise ValueError(f"Changed voice take for {name}")
        a, b = line["start"], line["end"]
        slot = edit.tick(b) - edit.tick(a)
        actual = conform_line(path, slot, name)
        if actual > slot:
            raise ValueError(f"{name} exceeds dialogue slot by {actual - slot} samples")
        activity[line["id"]] = _activity(path, edit.tick(a))
        edit.audio.append(
            Sound(
                stem="dialogue-preview", path=f"scratch/{name}", start=a, end=b, preview_only=True
            )
        )
    return activity


def _synthesize(note, length, offset, stop):
    """A sustained detuned fifth, struck keys and a short downward pitch sweep."""
    t = np.arange(offset, stop) / RATE
    f = 440 * 2 ** ((note.midi - 69) / 12)
    phase = 2 * np.pi * f * t
    if note.instrument == "pad":
        tone = (np.sin(phase * 0.998) + np.sin(phase * 1.002) + 0.45 * np.sin(phase * 1.5)) / 2.45
        attack, release = 0.25, 0.4
    elif note.instrument == "keys":
        overtones = 0.38 * np.sin(phase * 2.002) + 0.15 * np.sin(phase * 3.008)
        tone = (np.sin(phase) + overtones * np.exp(-5 * t)) * np.exp(-2.4 * t) / 1.53
        attack, release = 0.006, 0.12
    else:
        sweep = phase + 14 * (1 - np.exp(-65 * t))
        tone = 0.7 * np.sin(sweep) + 0.3 * np.sin(phase * 3.4) * np.exp(-17 * t)
        tone *= np.exp(-14 * t)
        attack, release = 0.001, 0.04
    ramp = np.minimum(1, np.minimum(t / attack, ((length - 1) / RATE - t) / release))
    return tone * np.sin(ramp * np.pi / 2) ** 2


def _duck(edit, dialogue, start, end):
    # One envelope in absolute samples, including notes across cuts and adjacent lines.
    samples = np.arange(start, end)
    envelope = np.ones(len(samples))
    for line in dialogue:
        a, b = edit.tick(line["start"]), edit.tick(line["end"])
        if b + 12000 <= start or a - 4800 >= end:
            continue
        ramp = np.maximum((a - samples) / 4800, (samples - b) / 12000)
        envelope = np.minimum(envelope, 0.35 + 0.65 * np.clip(ramp, 0, 1))
    return envelope


def _score(work, edit, notes, dialogue):
    for i, note in enumerate(notes):
        start, end = edit.tick(note.start), edit.tick(note.end)
        stem = "fx-preview" if note.instrument == "impact" else "music-preview"
        name = f"scratch/note-{i}.wav"
        with wave.open(str(work / name), "wb") as out:
            out.setparams((1, 2, RATE, end - start, "NONE", ""))
            for pos in range(start, end, RATE):
                stop = min(end, pos + RATE)
                signal = _synthesize(note, end - start, pos - start, stop - start)
                if stem == "music-preview" and dialogue:
                    signal *= _duck(edit, dialogue, pos, stop)
                out.writeframesraw(np.rint(signal * 32767).astype("<i2").tobytes())
        edit.audio.append(
            Sound(
                stem=stem,
                path=name,
                start=note.start,
                end=note.end,
                gain=note.gain,
                preview_only=True,
            )
        )


def preview(work, edit, sequence, dialogue, voice_take):
    if not dialogue and not sequence.score:
        raise ValueError("Supply dialogue or a score for sound preview")
    if edit.tick(edit.frames) > 600 * RATE:
        raise ValueError("Sound previews are limited to ten minutes")
    (work / "scratch").mkdir()
    # Preserve the production edit and its original relative asset bindings.
    edit = edit.model_copy(deep=True)
    try:
        activity = _speech(work, edit, sequence, dialogue, voice_take)
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid speech WAV") from exc
    _score(work, edit, sequence.score, dialogue)
    edit.proxy_size = edit.size
    edit.check()
    recipe = work / "preview-edit.json"
    write(recipe, edit.model_dump(exclude_defaults=True))
    out = work / "preview"
    out.mkdir()
    assets = ScratchAssets(work)
    paths = ["preview-edit.json", "sound.json", *(s.path for s in edit.audio)]
    pins = {name: sha256(assets.path(name)) for name in paths}
    try:
        result = mix(edit, assets)
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid WAV in sound preview") from exc
    if any(sha256(assets.path(name)) != pin for name, pin in pins.items()):
        raise ValueError("Sound inputs changed during preview")
    for stem in [*result["stems"], "mix"]:
        (work / f"{stem}.wav").rename(out / f"{stem}.wav")
    engine = ("chibi" if voice_take else "say") if dialogue else None
    write(
        out / "report.json",
        dict(
            audio=result,
            purpose="scratch only",
            engine=engine,
            dry_activity=dict(threshold_dbfs=-40, sample_ranges=activity),
            inputs=pins,
            outputs={p.name: sha256(p) for p in out.glob("*.wav")},
            review="pending",
        ),
    )
