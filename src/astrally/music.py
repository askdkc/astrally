"""Plan a music cue offline and audition it through a separate local Mirli app."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

import numpy as np
from pydantic import Field, model_validator

from astrally.movie.audio import validate_wav, wav_layout
from astrally.movie.media import _FFMPEG, _input, _run
from astrally.movie.project import Record, Text, read_json, sha256


class Cue(Record):
    version: Literal["astrally.music/1"]
    model: Text
    prompt: Text = Field(max_length=2000)
    lyrics: Text | None = Field(default=None, max_length=4000)
    seed: int = Field(ge=0, le=2**31 - 1)
    frames: int = Field(gt=0)
    fps: int = Field(ge=1, le=60)
    rate: int = Field(default=48000, ge=8000, le=96000)
    extra_seconds: int = Field(default=0, ge=0)
    fade_in_frames: int = Field(default=0, ge=0)
    fade_out_frames: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_clock(self) -> Cue:
        if self.frames * self.rate % self.fps:
            raise ValueError("Cue must end on a whole audio sample")
        if self.frames > (300 - self.extra_seconds) * self.fps:
            raise ValueError("Mirli requests cannot exceed 300 seconds including extra_seconds")
        if self.fade_in_frames + self.fade_out_frames > self.frames:
            raise ValueError("Music fades cannot overlap")
        return self

    @property
    def samples(self) -> int:
        return self.frames * self.rate // self.fps

    def plan(self) -> dict[str, Any]:
        request = self.model_dump(include={"model", "prompt", "lyrics", "seed"}, exclude_none=True)
        request["duration_s"] = self.frames / self.fps + self.extra_seconds
        return {
            "request": request,
            **self.model_dump(
                include={"frames", "fps", "rate", "fade_in_frames", "fade_out_frames"}
            ),
            "samples": self.samples,
        }


def _request(route: str, body: dict | None = None) -> tuple[bytes, dict[str, str]]:
    # Direct loopback only. Never follow redirects or use a proxy for lyrics or tokens.
    client = HTTPConnection("127.0.0.1", 17494, timeout=1800 if body else 10)
    headers = {"Content-Type": "application/json"}
    token = os.getenv("MIRLI_API_TOKEN") or os.getenv("SOUNDBOX_API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        client.request(
            "POST" if body else "GET", "/api/" + route, json.dumps(body) if body else None, headers
        )
        response = client.getresponse()
        if response.status != 200:
            detail = response.read(1024).decode(errors="replace")
            raise ValueError(f"Mirli {route} returned HTTP {response.status}: {detail}")
        limit = 128 * 1024**2 if body else 4 * 1024**2
        data = response.read(limit + 1)
        if len(data) > limit or response.length:
            raise ValueError(f"Incomplete or oversized Mirli {route} response")
        if body and response.headers.get_content_type() != "audio/wav":
            raise ValueError("Expected an audio/wav response from Mirli")
        return data, {k.lower(): v for k, v in response.getheaders()}
    except (OSError, HTTPException) as exc:
        raise ValueError(f"Check Mirli (Soundbox) on 127.0.0.1:17494: {exc}") from exc
    finally:
        client.close()


def status() -> dict[str, Any]:
    health = json.loads(_request("health")[0])
    models = json.loads(_request("models")[0])
    if not isinstance(health, dict) or health.get("status") != "ok" or not isinstance(models, list):
        raise ValueError("Expected a healthy Mirli server and its model list")
    music = []
    for model in models:
        if (
            model.get("category") == "music"
            and model.get("task") == "gen"
            and model.get("provider") == "local"
            and model.get("metered") is False
        ):
            music.append(
                {
                    k: model[k]
                    for k in (
                        "id",
                        "name",
                        "status",
                        "max_duration_s",
                        "supports",
                        "license",
                        "vram_estimate_mb",
                    )
                }
            )
    return {"version": health["version"], "device": health["device"], "models": music}


def _check_model(cue: Cue, models: list[dict]) -> dict:
    model = next((m for m in models if m["id"] == cue.model), None)
    if not model:
        raise ValueError("Choose a local, unmetered music model from 'astrally music status'")
    if model["status"] not in ("installed", "loaded"):
        raise ValueError(f"{cue.model}: {model['status']}. Check Models in Mirli before rendering")
    if cue.plan()["request"]["duration_s"] > model["max_duration_s"]:
        raise ValueError(f"{cue.model} allows at most {model['max_duration_s']} seconds")
    for key in ("seed", "lyrics"):
        if getattr(cue, key) is not None and not model["supports"].get(key):
            raise ValueError(f"{cue.model} does not support {key}")
    return model


def _prepare(source: Path, target: Path, cue: Cue) -> dict:
    # Mirli writes 24-bit PCM and may trim silence. Cut on the destination
    # sample clock after resampling. Never time-stretch or pad short audio.
    with TemporaryDirectory(dir=target.parent) as folder:
        wav = Path(folder) / "music.wav"
        filters = f"aresample={cue.rate},atrim=end_sample={cue.samples}"
        if cue.fade_in_frames:
            end = cue.fade_in_frames * cue.rate // cue.fps
            filters += f",afade=t=in:ss=0:ns={end}"
        if cue.fade_out_frames:
            start = (cue.frames - cue.fade_out_frames) * cue.rate // cue.fps
            filters += f",afade=t=out:ss={start}:ns={cue.samples - 1 - start}"
        _run(
            [
                *_FFMPEG,
                *_input(source, "wav"),
                "-map",
                "0:a:0",
                "-af",
                filters,
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(wav),
            ]
        )
        layout = wav_layout(wav)
        if layout.samples < cue.samples:
            raise ValueError(
                f"{source} yielded {layout.samples} of {cue.samples} samples at {cue.rate} Hz. "
                "Increase extra_seconds or revise the prompt and render to a fresh directory."
            )
        validate_wav(wav, rate=cue.rate, samples=cue.samples)
        pcm = np.fromfile(wav, dtype="<i2", offset=layout.offset, count=layout.samples * 2)
        peak = max(-int(pcm.min()), int(pcm.max()))
        if not peak:
            raise ValueError("Silent music take")
        digest = sha256(wav)
        wav.rename(target)
    return {"path": str(target), "sha256": digest, "peak_pcm": peak}


def render(cue: Cue, out: Path) -> dict:
    if out.exists():
        raise ValueError(f"Choose a fresh take directory: {out}")
    if not shutil.which("ffmpeg"):
        raise ValueError("Install FFmpeg before rendering music")
    server = status()
    model = _check_model(cue, server["models"])
    plan = cue.plan()
    out.mkdir(parents=True, exist_ok=False)
    with (out / "cue.json").open("x", encoding="utf-8") as f:
        f.write(cue.model_dump_json(indent=2, exclude_none=True) + "\n")
    data, headers = _request("render", plan["request"])
    source = out / "source.wav"
    with source.open("xb") as f:
        f.write(data)
    report = {
        **plan,
        "mirli_version": server["version"],
        "device": server["device"],
        "license": model["license"],
        "job_id": headers.get("x-soundbox-job-id"),
        "sound_id": headers.get("x-soundbox-sound-id"),
        "source_sha256": sha256(source),
    }
    try:
        report["music"] = _prepare(source, out / "music.wav", cue)
    except (OSError, ValueError) as exc:
        with (out / "failure.json").open("x", encoding="utf-8") as f:
            json.dump({**report, "error": str(exc)}, f, indent=2, ensure_ascii=False)
        raise
    report["review"] = "pending"
    with (out / "take.json").open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return report


def command(args: argparse.Namespace) -> int:
    try:
        if args.action == "status":
            report = status()
        else:
            cue = Cue.model_validate(read_json(args.cue))
            report = cue.plan() if args.action == "plan" else render(cue, args.out)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False))
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("music", help="Plan and render music with local Mirli (Soundbox)")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="List local Mirli music models and licenses")
    plan = actions.add_parser("plan", help="Check a music cue and its sample clock offline")
    plan.add_argument("cue", type=Path)
    take = actions.add_parser("render", help="Generate one music take with an installed model")
    take.add_argument("cue", type=Path)
    take.add_argument("-o", "--out", type=Path, required=True, help="New take directory")
