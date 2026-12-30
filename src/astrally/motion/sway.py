"""Bake NatuPy samples without mutating the source animation or rig."""

from hashlib import sha256
from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import Field, FiniteFloat

from astrally.movie.project import Record

from . import natupy
from .director import publish

Vector = tuple[FiniteFloat, FiniteFloat, FiniteFloat]


class Pose(Record):
    position: Vector
    rotation: tuple[Vector, Vector, Vector]
    arm: Annotated[FiniteFloat, Field(ge=-1, le=1)] = 0.0


class Track(Record):
    fps: Annotated[FiniteFloat, Field(ge=1)]
    loop: bool = False
    frames: list[Pose] = Field(min_length=3, max_length=36000)

    def drives(self) -> list[list[float]]:
        rotations = [frame.rotation for frame in self.frames]
        r = np.asarray(rotations)
        if not np.allclose(r.transpose(0, 2, 1) @ r, np.eye(3), atol=1e-5) or not np.allclose(
            np.linalg.det(r), 1.0, atol=1e-5
        ):
            raise ValueError("Expected right-handed orthonormal thorax rotations")
        return natupy.drive_from_poses(
            [frame.position for frame in self.frames], rotations, self.fps, self.loop
        )


def bake(
    source: Path,
    out: Path,
    *,
    volume: float,
    adult: bool,
    condition: str = "none",
    softness: float = 1.0,
    damping: float = 1.0,
) -> dict:
    models = {
        side: natupy.SwayModel(
            volume, condition, adult=adult, side=side, softness=softness, damping=damping
        )
        for side in ("L", "R")
    }
    raw = source.read_bytes()
    track = Track.model_validate_json(raw)
    drives = track.drives()
    dt = 1 / track.fps

    def cycle():
        for frame, drive in zip(track.frames, drives, strict=True):
            yield {side: model.step(dt, drive, frame.arm) for side, model in models.items()}

    # Follow the upstream character example for in-place loops.
    if track.loop:
        for _ in range(3):
            for _sample in cycle():
                pass
    pin = sha256(raw).hexdigest()
    report = publish(
        out,
        {
            "version": "astrally.natupy/1",
            "natupy": natupy.__version__,
            "source_sha256": pin,
            "fps": track.fps,
            "loop": track.loop,
            "volume_ml": volume,
            "condition": models["L"].condition,
            "softness": softness,
            "damping": damping,
            "axes": ["left", "up", "forward"],
            "rest_m": {side: model.rest for side, model in models.items()},
            "displacements_m": list(cycle()),
        },
    )
    return dict(report, frames=len(track.frames), source_sha256=pin)
