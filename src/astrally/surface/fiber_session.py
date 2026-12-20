"""Author a repeatable live fabric session independently of Blender UI state."""

import shutil
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from astrally.blender_bridge.runner import blender_worker, resolve_blender
from astrally.movie.project import Record, read_json, sha256

from . import fiber_live, fiber_panel, fibers
from .fiber_panel import Pair, Point, save


class Grip(Record):
    frame: int = Field(ge=1, le=3600)
    offset_m: Point


class Brush(Record):
    start: int = Field(ge=1, le=3600)
    end: int = Field(ge=1, le=3600)
    uv: Pair
    radius_uv: float = Field(gt=0, le=2)
    axis: Literal["warp", "weft", "both"] = "both"
    cut: bool = False
    abrasion_per_s: float = Field(ge=0, le=10000, default=0)


class Session(Record):
    version: Literal["astrally.fabric-live/1"] = "astrally.fabric-live/1"
    fps: int = Field(ge=30, le=240, default=60)
    frames: int = Field(ge=1, le=3600, default=1)
    acceleration: Point = [0, 0, 0]
    response: fiber_live.Response = Field(default_factory=fiber_live.Response)
    grip_uv: Pair | None = None
    grip: list[Grip] = Field(default_factory=list, max_length=3600)
    brushes: list[Brush] = Field(default_factory=list, max_length=3600)

    @field_validator("response", mode="before")
    @classmethod
    def response_controls(cls, value):
        if not isinstance(value, dict):
            raise ValueError("expected a response object")
        try:
            return fiber_live.Response(**value)
        except TypeError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def timeline(self):
        if self.grip and self.grip_uv is None:
            raise ValueError("grip keyframes require grip_uv")
        last = 0
        for key in self.grip:
            if not last < key.frame <= self.frames:
                raise ValueError("unordered or out-of-range grip keyframe")
            last = key.frame
        last = 0
        for brush in self.brushes:
            if not last < brush.start <= brush.end <= self.frames:
                raise ValueError("overlapping or out-of-range brush interval")
            last = brush.end
        return self


def launch(
    source,
    out,
    recipe,
    lod,
    backend,
    interactive,
    sourced,
    *,
    contact=None,
    upstream=None,
    gap=None,
    search=None,
):
    from .fiber_cli import seal, worker

    job = fiber_panel.compile_panel(source, lod, strict=sourced)
    session = Session.model_validate(read_json(recipe) if recipe else {})
    fabric = fiber_live.Fabric(job, session.response, backend)
    if session.grip_uv and fabric.pins[fabric.vertex(session.grip_uv)]:
        raise ValueError("cannot grab a pinned vertex")
    fibers.textile(job)
    config = dict(**session.model_dump(), backend=backend)
    extra = ()
    artifacts = ["job.json", "session.json", "observed.json", "panel.blend", "preview.png"]
    if contact is None and any(arg is not None for arg in (upstream, gap, search)):
        raise ValueError("ThreadFit settings require --contact")
    if contact is not None:
        from .fiber_threadfit import read_binding, threadfit

        if upstream is None:
            raise ValueError("--contact requires --upstream")
        gap = 0.003 if gap is None else gap
        search = 0.03 if search is None else search
        digest = sha256(contact)
        read_binding(contact, fabric, session.frames, gap, search)
        config["contact"] = dict(sha256=digest, commit=threadfit.COMMIT, gap=gap, search=search)
        extra = (str(upstream.resolve()),)
        artifacts.append("contact.npz")
    out.mkdir(parents=True, exist_ok=False)
    if contact is not None:
        shutil.copyfile(contact, out / "contact.npz")
        if sha256(out / "contact.npz") != digest:
            raise ValueError("changed contact source")
    save(out / "job.json", job)
    save(out / "session.json", config)
    if interactive:
        script = Path(__file__).with_name("fiber_live_blender.py")
        cmd = [
            resolve_blender(),
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "31",
            *blender_worker(script, *extra, str(out.resolve())),
        ]
        with (out / "blender.log").open("xb") as log:
            subprocess.run(cmd, check=True, stdout=log, stderr=subprocess.STDOUT)
        return dict(session=str(out), interactive=True, approved=False)
    worker(out, "live_blender", timeout=600, extra=extra)
    if job != fiber_panel.compile_panel(source, lod, strict=sourced):
        raise ValueError("changed panel source")
    report = read_json(out / "observed.json")
    if contact is not None and (sha256(out / "contact.npz") != digest or sha256(contact) != digest):
        raise ValueError("changed contact source")
    pin = seal(out, "live", artifacts)
    return dict(**report, receipt_sha256=pin, scene=str(out / "panel.blend"), approved=False)
