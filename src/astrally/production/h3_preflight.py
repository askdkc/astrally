"""Prepare MiniMax H3 shots and run the Lispect failure-prevention policy."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from astrally.movie.project import read_json, sha256
from astrally.scripts.cel_law import tool_path

PROGRAM = Path(__file__).with_suffix(".lisp")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Observation = Literal[
    "identity-drift", "temporal-overload", "background-redesign", "unexpected-object",
    "wrong-light", "camera-drift", "unstable-visual-fact", "stale-prompt", "mirrored-detail",
    "unexpected-speed", "simultaneous-dynamics", "artificial-character", "conflicting-scene-cues",
    "runtime-anomaly", "subtle-motion", "vertical-framing", "tiny-subject",
]
Role = Literal["first-frame", "face", "costume", "environment", "prop", "last-frame", "motion"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Motion(Record):
    subject: Text
    mode: Literal["still", "rigid", "direction", "arrival", "action"]
    action: Text
    heading: Text | None = None
    pace: Text | None = None
    destination: Text | None = None

    @model_validator(mode="after")
    def check(self):
        if self.mode == "direction" and (not self.heading or not self.pace):
            raise ValueError("Direction requires heading and pace")
        if (self.mode == "arrival") != bool(self.destination):
            raise ValueError("Supply a destination only for an intentional arrival")
        if self.mode not in ("direction", "arrival") and (self.heading or self.pace):
            raise ValueError("Heading and pace apply to travel only")
        return self

    def describe(self):
        if self.mode == "still":
            return f"{self.subject} stays still throughout the shot, {self.action}."
        if self.mode == "rigid":
            return f"{self.subject} stays rigid and moves as one unit, {self.action}."
        if self.mode == "direction":
            return f"{self.subject} {self.action}, heading {self.heading} at {self.pace}."
        if self.mode == "arrival":
            travel = "".join(
                f", {value}" for value in (
                    f"heading {self.heading}" if self.heading else "",
                    f"at {self.pace}" if self.pace else "",
                ) if value
            )
            return f"{self.subject} {self.action}{travel}, reaching {self.destination}."
        return f"{self.subject} {self.action}."


class Reference(Record):
    path: Text
    role: Role
    subject: Text | None = None
    features: Text | None = None
    reviewed_sha256: Digest | None = None
    contaminated: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.role in ("face", "costume", "motion") and not self.subject:
            raise ValueError(f"The {self.role} reference needs a subject")
        return self


class Shot(Record):
    version: Literal["astrally.h3-shot/1"]
    prompt: Text
    backend: Literal["liteca", "comfyui"] = "liteca"
    negative_prompt: Text | None = None
    motion_negatives: Annotated[list[Text], Field(max_length=24)] = Field(default_factory=list)
    motion: Annotated[list[Motion], Field(max_length=24)] = Field(default_factory=list)
    references: Annotated[list[Reference], Field(max_length=24)] = Field(default_factory=list)
    observations: Annotated[list[Observation], Field(max_length=32)] = Field(default_factory=list)
    limited_vram: bool = False
    critical_motion: bool = False
    audio_only: bool = False
    seed: int = Field(default=123, ge=0, lt=2**32)
    settings: dict[str, JsonValue] = Field(default_factory=dict)


def _motion_metadata(path):
    from astrally.reference_video.media import local_input

    result = subprocess.run(
        ["ffprobe", "-v", "error", *local_input(path), "-select_streams", "V:0",
         "-show_entries", "stream=width,height,avg_frame_rate", "-of", "json"],
        capture_output=True, text=True, check=False, timeout=15,
    )
    if not result.returncode:
        streams = json.loads(result.stdout).get("streams", [])
        if streams and streams[0].get("width", 0) > 0 and streams[0].get("height", 0) > 0:
            return streams[0]
    raise ValueError("Expected a readable local motion video")


def _reference_file(folder, name, motion, cache):
    relative = Path(name)
    path = folder / relative
    if relative.is_absolute() or ".." in relative.parts or path.resolve() != path:
        raise ValueError(f"Use a relative, unlinked reference path under {folder}: {name}")
    if (path, motion) not in cache:
        from astrally.production.host_policy import enforce

        enforce([path])
        if not path.is_file():
            raise ValueError(f"Missing reference: {name}")
        try:
            before = path.stat()
            if motion:
                media = _motion_metadata(path)
            else:
                with Image.open(path) as image:
                    if image.n_frames != 1:
                        raise ValueError("Expected one still frame")
                    media = dict(width=image.width, height=image.height)
                    image.verify()
            digest = sha256(path)
            after = path.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns,
            ):
                raise ValueError("File changed during inspection")
            cache[path, motion] = dict(**media, sha256=digest)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"Cannot inspect reference {name}: {exc}") from exc
    return cache[path, motion]


_ROLE_TEXT = {
    "first-frame": "opening composition",
    "last-frame": "required end state",
    "face": "face and identity",
    "costume": "costume and body proportions",
    "environment": "environment",
    "prop": "prop",
    "motion": "movement and timing",
}


def _references(shot, folder, facts, cache):
    images = videos = first_frames = last_frames = 0
    costume_subjects = set()
    rows = []
    for reference in shot.references:
        role = reference.role
        is_motion = role == "motion"
        if is_motion:
            videos += 1
            label = f"Video {videos}"
        else:
            images += 1
            label = f"Picture {images}"
        if role == "first-frame":
            first_frames += 1
            if images != 1 or first_frames > 1:
                facts.add("reference-order")
        if role == "last-frame":
            last_frames += 1
            if last_frames > 1:
                facts.add("reference-order")
        if role == "costume":
            costume_subjects.add(reference.subject)
        if role == "face" and reference.subject in costume_subjects:
            facts.add("reference-order")

        media = _reference_file(folder, reference.path, is_motion, cache)
        reviewed = reference.reviewed_sha256 == media["sha256"]
        if not reviewed:
            facts.add("reference-unreviewed")
        if reference.contaminated:
            facts.add("reference-contaminated")
        binding = _ROLE_TEXT[role]
        if reference.subject:
            binding = f"{reference.subject}, {binding}"
        if reference.features:
            binding = f"{binding}. Preserve {reference.features}"
        rows.append(dict(
            path=reference.path, label=label, role=role, binding=binding, reviewed=reviewed,
            contaminated=reference.contaminated, **media,
        ))
    return rows


def _prepare(shot, folder, cache, force_backend):
    if force_backend and shot.backend != force_backend:
        raise ValueError(f"Set backend to {force_backend} for local LiteCa generation")
    facts = set(shot.observations)
    rows = _references(shot, folder, facts, cache)
    modes = {entry.mode for entry in shot.motion}
    facts.update(modes & {"rigid", "direction"})
    if "still" in modes:
        facts.add("still" if modes == {"still"} else "mixed-still")
        stationary = {move.subject.casefold() for move in shot.motion if move.mode == "still"}
        if any(
            move.mode != "still" and move.subject.casefold() in stationary for move in shot.motion
        ):
            facts.add("conflicting-motion")
    motion_proxy = any(r.role == "motion" for r in shot.references) and shot.limited_vram
    if any(r.role == "motion" for r in shot.references) and shot.critical_motion:
        facts.add("critical-motion")
    negative_parts = [shot.negative_prompt] if shot.negative_prompt else []
    if modes != {"still"}:
        negative_parts += shot.motion_negatives
    if shot.audio_only:
        facts.add("audio-only")
    json.dumps(shot.settings, allow_nan=False)
    if shot.backend == "liteca" and (rows or negative_parts or shot.audio_only or shot.settings):
        facts.add("unsupported-input")
    text_prompt = "\n".join([shot.prompt, *(move.describe() for move in shot.motion)])
    prompt = "\n".join([*(f"{row['label']}: {row['binding']}." for row in rows), text_prompt])
    if "\x00" in prompt or any("\x00" in part for part in negative_parts):
        raise ValueError("Prompt and negative prompt must not contain NUL")
    if shot.backend == "liteca" and len(prompt) > 2000:
        facts.add("prompt-length")
    return facts, motion_proxy, {
        "backend": shot.backend, "seed": shot.seed, "prompt": prompt,
        "negative_prompt": ", ".join(negative_parts) or None, "references": rows,
        "audio_only": shot.audio_only, "visual_review": "pending", "text_prompt": text_prompt,
        "settings": shot.settings,
    }


def _policy(facts):
    path = tool_path()
    compiler = shutil.which("lispect", path=path)
    if not compiler or not shutil.which("z3", path=path):
        raise ValueError("Lispect and Z3 are required for MiniMax H3 preflight")
    try:
        result = subprocess.run(
            [compiler, "run", "--safe", str(PROGRAM), *sorted(facts)],
            env={"PATH": path}, capture_output=True, text=True, encoding="utf-8", timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("MiniMax H3 Lispect preflight timed out") from exc
    if result.returncode:
        raise ValueError(f"MiniMax H3 Lispect preflight failed: {result.stderr.strip()[-800:]}")
    lines = result.stdout.splitlines()
    if len(lines) < 3 or lines[-3:] != ["0", "8", "0"]:
        raise ValueError("Invalid MiniMax H3 Lispect proxy policy result")
    entries = {}
    levels = {"B": "block", "R": "review", "A": "advice"}
    for line in lines[:-3]:
        match = re.fullmatch(r"([a-z-]+) ([BRA]) (.+)", line)
        if not match or match[1] in entries or match[3] == "Unknown preflight fact.":
            raise ValueError("Invalid MiniMax H3 Lispect rule result")
        entries[match[1]] = dict(code=match[1], level=levels[match[2]], action=match[3])
    if entries.keys() != facts:
        raise ValueError("Incomplete MiniMax H3 Lispect rule result")
    return entries, dict(zip((False, True), map(int, lines[-2:]), strict=True))


def _inputs(report):
    refs = [
        tuple(row[key] for key in ("path", "label", "role", "binding", "sha256"))
        for row in report["references"]
    ]
    return {
        "references": refs,
        "prompt": (report["text_prompt"], report["negative_prompt"]),
        "settings": (report["backend"], report["seed"], report["audio_only"], report["settings"]),
    }


def preflight(source: Path, *, force_backend=None, baseline: Path | None = None):
    """Check a shot or a batch sharing the recipe's reference directory."""
    source = source.resolve(strict=True)
    if not source.is_file() or source.stat().st_size > 8 * 1024**2:
        raise ValueError("Expected an H3 shot JSON file up to 8 MiB")
    document = read_json(source)
    batch = "shots" in document
    if batch:
        if document.keys() != {"shots"} or not isinstance(document["shots"], list):
            raise ValueError("Batch H3 preflight expects a shots array")
        if not 1 <= len(document["shots"]) <= 4096 or force_backend or baseline:
            raise ValueError("Use 1–4096 shots for preflight or a single shot for generation")
        records = document["shots"]
    else:
        records = [document]
    cache = {}
    shots = [Shot.model_validate(record) for record in records]
    prepared = [_prepare(shot, source.parent, cache, force_backend) for shot in shots]
    if baseline is not None:
        previous = read_json(baseline)
        try:
            if previous["version"] != "astrally.h3-preflight/1" or previous["status"] != "ready":
                raise ValueError("Expected a ready single-shot H3 preflight report as the baseline")
            old = _inputs(previous)
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid H3 baseline report") from exc
        facts, _, candidate = prepared[0]
        changed = [key for key, value in _inputs(candidate).items() if old[key] != value]
        candidate["changed_inputs"] = changed
        if len(changed) > 1:
            facts.add("multi-change-retry")
        if changed and "runtime-anomaly" in facts:
            facts.add("changed-runtime-retry")
    flags = set().union(*(row[0] for row in prepared))
    if any(proxy for _, proxy, _ in prepared):
        flags.add("motion-proxy")
    policy, fps_by_critical = _policy(flags)
    reports = []
    for shot, (facts, proxy, report) in zip(shots, prepared, strict=True):
        proxy_fps = fps_by_critical[shot.critical_motion] if proxy else 0
        if proxy_fps:
            facts.add("motion-proxy")
        findings = [policy[name] for name in sorted(facts)]
        report.update(
            version="astrally.h3-preflight/1", engine="Lispect",
            status="blocked" if any(item["level"] == "block" for item in findings) else "ready",
            findings=findings,
        )
        if proxy_fps:
            report["motion_proxy"] = dict(height=480, fps=proxy_fps, scope="motion-reference")
        reports.append(report)
    if not batch:
        return reports[0]
    status = "blocked" if any(row["status"] == "blocked" for row in reports) else "ready"
    return dict(
        version="astrally.h3-preflight-batch/1", engine="Lispect", status=status, shots=reports,
    )


def _display_shape(video):
    width, height = video["width"], video["height"]
    ratio = video.get("sample_aspect_ratio", "1:1")
    aspect = Fraction(1) if ratio in {"N/A", "0:1"} else Fraction(ratio.replace(":", "/"))
    if any(side.get("rotation", 0) % 180 for side in video.get("side_data_list", ())):
        return height, width, Fraction(height, width) / aspect
    return width, height, Fraction(width, height) * aspect


def motion_proxy(source: Path, out: Path):
    """Build a silent, lower-rate motion reference without changing the shot's output clock."""
    from astrally.reference_video.media import local_input, probe

    if out.suffix.lower() != ".mp4" or out.exists() or out.is_symlink():
        raise ValueError("Choose a new .mp4 path for the H3 motion reference")
    _, profiles = _policy({"motion-proxy"})
    fps_limit = profiles[False]
    locator = local_input(source)
    source_info, source_clock = probe(locator)
    video = source_info["video"]
    _, display_height, source_aspect = _display_shape(video)
    height = min(480, display_height) // 2 * 2
    if height < 2 or source_aspect <= 0:
        raise ValueError("Invalid H3 source display size")
    duration = source_clock.seconds(-1)
    if duration < 2 / fps_limit or source_info["decoded_frames"] < 2:
        raise ValueError("The H3 motion reference is too short for an 8 fps comparison")
    frame_interval = Fraction(1, fps_limit)
    limit_clock = any(
        (b - a) * source_clock.tick < frame_interval
        for a, b in zip(source_clock.pts, source_clock.pts[1:-1], strict=False)
    )
    filters = ["setpts=PTS-STARTPTS"]
    if limit_clock:
        filters.append(f"fps={fps_limit}")
    filters.append(f"scale=-2:{height}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        target = Path(folder) / "motion.mp4"
        result = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", *locator,
                "-map", f"0:{video['index']}", "-vf", ",".join(filters),
                "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-an", "-sn", "-dn", str(target),
            ],
            capture_output=True, text=True, check=False, timeout=600,
        )
        if result.returncode:
            raise ValueError(f"H3 motion proxy failed: {result.stderr.strip()[-800:]}")
        output_info, output_clock = probe(local_input(target))
        width, saved_height, saved_aspect = _display_shape(output_info["video"])
        if (
            abs(output_clock.seconds(-1) - duration) > 1 / fps_limit
            or saved_height != height
            or abs(saved_aspect / source_aspect - 1) > Fraction(1, 100)
            or output_info["audio_streams"]
            or output_info["decoded_frames"] < 2
            or (limit_clock and any(
                (b - a) * output_clock.tick != frame_interval
                for a, b in zip(output_clock.pts, output_clock.pts[1:], strict=False)
            ))
        ):
            raise ValueError("H3 motion proxy failed display geometry or timing verification")
        os.link(target, out)
    return dict(
        out=str(out), scope="motion-reference", width=width, height=saved_height,
        fps=output_info["video"].get("avg_frame_rate"), duration_seconds=output_clock.seconds(-1),
        source_duration_seconds=duration, frames=output_info["decoded_frames"],
        source_frames=source_info["decoded_frames"], visual_review="pending",
    )
