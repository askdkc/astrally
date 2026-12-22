"""Source-pinned, searchable scalar curves for direct-world and authored shots."""

from __future__ import annotations

from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field, FiniteFloat, model_validator

from astrally.direct import shot
from astrally.direct.pose import sample
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json

from . import director
from .inspect import Observations, load


class Curve(Record):
    version: Literal["astrally.motion-curve/1"] = "astrally.motion-curve/1"
    name: Name
    tags: list[Text] = Field(max_length=32)
    source_sha256: Sha
    evidence_sha256: Sha
    channel: Text
    start: int = Field(ge=0)
    times: list[str] = Field(min_length=2, max_length=36000)
    values: list[FiniteFloat]
    review: Literal["pending"] = "pending"

    @model_validator(mode="after")
    def valid(self) -> Curve:
        clock = list(map(Fraction, self.times))
        if (
            len(clock) != len(self.values)
            or clock[0] != 0
            or any(b <= a for a, b in pairwise(clock))
        ):
            raise ValueError("Invalid curve clock")
        if max(self.values) == min(self.values):
            raise ValueError("No movement on the selected channel")
        return self

    def summary(self) -> dict:
        ids = np.linspace(0, len(self.values) - 1, min(24, len(self.values)), dtype=int)
        return dict(
            self.model_dump(exclude={"times", "values"}),
            samples=len(self.times),
            span_s=self.times[-1],
            preview=[self.values[i] for i in ids],
            curve_sha256=fingerprint(self.model_dump()),
        )


def _field(data: dict, channel: str) -> tuple[Any, str | int]:
    keys = channel.split(".")
    if len(keys) == 3 and keys[0] == "node" and keys[1] in data["nodes"]:
        node = data["nodes"][keys[1]]
        if keys[2] == "yaw":
            return node, "yaw"
        vector = node["position"]
    elif channel == "camera.lens_mm":
        return data["camera"], "lens_mm"
    elif len(keys) == 3 and keys[0] == "camera" and keys[1] in ("position", "target"):
        vector = data["camera"][keys[1]]
    else:
        raise ValueError("Unknown world channel")
    if keys[2] not in ("x", "y", "z"):
        raise ValueError("Expected x, y or z")
    return vector, "xyz".index(keys[2])


def _native(scene: director.Scene, channel: str) -> tuple[list[float], int]:
    if isinstance(scene, shot.Recipe):
        if channel != "yaw":
            raise ValueError("Mesh shots support yaw")
        return scene.yaw, 0
    if channel.startswith("node."):
        _, name, axis = channel.split(".")
        node = scene.nodes[name]
        track = node.yaw if axis == "yaw" else node.position["xyz".index(axis)]
    elif channel == "camera.lens_mm":
        track = scene.camera.lens_mm
    else:
        _, key, axis = channel.split(".")
        track = getattr(scene.camera, key)["xyz".index(axis)]
    return [sample(track, i, scene.fps) for i in range(scene.start, scene.end)], scene.start


def _observed(obs: Observations, channel: str, a: int, b: int) -> list[float]:
    if any(a < c < b for c in obs.cut_ordinals):
        raise ValueError("Do not extract across a cut")
    if channel in ("anchor.x", "anchor.y", "anchor.scale", "anchor.angle"):
        anchors = [f.anchors for f in obs.frames[a:b]]
        if None in anchors:
            raise ValueError("Missing anchors")
        base = np.asarray(anchors)
        delta = base[:, 1] - base[:, 0]
        length = np.linalg.norm(delta, axis=1)
        if min(length) <= 1:
            raise ValueError("Collapsed anchors")
        if channel == "anchor.scale":
            return list(map(float, length))
        if channel == "anchor.angle":
            return list(map(float, np.degrees(np.unwrap(np.arctan2(delta[:, 1], delta[:, 0])))))
        return list(map(float, base.mean(axis=1)[:, "xy".index(channel[-1])]))
    name, axis = channel.split(".")
    if axis not in ("x", "y"):
        raise ValueError("Use part.x or part.y")
    values = []
    for row in obs.relative()[a:b]:
        point = row.get(name)
        if point is None:
            raise ValueError("Missing part or anchor. Reseed before extracting")
        values.append(point["xy".index(axis)])
    return values


def extract(
    source: Path,
    library: Path,
    name: str,
    channel: str,
    parts: Path | None = None,
    tags: list[str] | None = None,
    start: int = 0,
    end: int | None = None,
) -> dict:
    if (
        source.suffix.lower() == ".json"
        and read_json(source).get("version") != "astrally.muse-observations/1"
    ):
        if parts:
            raise ValueError("Parts only apply to a video")
        pin, data, scene = director.open_recipe(source)
        if not isinstance(scene, shot.Recipe):
            _field(data, channel)
        series, _ = _native(scene, channel)
        clock = [Fraction(i, scene.fps) for i in range(len(series))]
        evidence = pin
    else:
        obs = load(source, parts)
        pin = obs.source_sha256
        evidence = fingerprint(obs.model_dump())
        clock = obs.clock[:-1]
        series = None
    end = len(clock) if end is None else end
    if not 0 <= start < end <= len(clock):
        raise ValueError("Invalid extraction window")
    values = series[start:end] if series is not None else _observed(obs, channel, start, end)
    curve = Curve(
        name=name,
        tags=tags or [],
        source_sha256=pin,
        evidence_sha256=evidence,
        channel=channel,
        start=start,
        times=[str(t - clock[start]) for t in clock[start:end]],
        values=values,
    )
    out = library / (curve.name + ".motion.json")
    summary = curve.summary()
    return dict(
        director.publish(out, dict(curve=curve.model_dump(), sha256=summary["curve_sha256"])),
        entry=summary,
    )


def read(path: Path) -> Curve:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a local motion entry")
    doc = read_json(path)
    curve = Curve.model_validate(doc["curve"])
    if doc["sha256"] != fingerprint(curve.model_dump()):
        raise ValueError("Motion entry changed")
    return curve


def search(library: Path, query: str = "") -> dict:
    if not library.is_dir():
        raise ValueError("Missing motion library")
    matches = []
    for path in sorted(library.glob("*.motion.json")):
        curve = read(path)
        words = " ".join([curve.name, curve.channel, *curve.tags]).casefold().replace("-", " ")
        if all(term in words for term in query.casefold().replace("-", " ").split()):
            matches.append(dict(file=path.name, **curve.summary()))
    return dict(total=len(matches), matches=matches[:100])


def apply(
    entry: Path,
    recipe: Path,
    out: Path,
    target: str = "yaw",
    amplitude: float | None = None,
    offset: float | None = None,
) -> dict:
    curve = read(entry)
    pin, data, scene = director.open_recipe(recipe)
    if not isinstance(scene, shot.Recipe):
        container, key = _field(data, target)
    original, start = _native(scene, target)
    if len(original) < 2:
        raise ValueError("Target needs at least two frames")
    times = np.array([float(Fraction(t)) for t in curve.times])
    values = np.asarray(curve.values) - curve.values[0]
    if amplitude is not None:
        values = values / max(abs(values)) * amplitude
    elif target != curve.channel or curve.evidence_sha256 != curve.source_sha256:
        raise ValueError("Choose an explicit amplitude in target units for motion transfer")
    baseline = original[0] if offset is None else offset
    track = baseline + np.interp(np.linspace(0, times[-1], len(original)), times, values)
    if isinstance(scene, shot.Recipe):
        data["yaw"] = track.tolist()
    else:
        container[key] = [dict(frame=start + i, value=v) for i, v in enumerate(track.tolist())]
    return dict(director.revise(recipe, out, pin, data), target=target, curve=curve.summary())
