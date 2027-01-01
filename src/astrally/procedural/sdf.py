"""Compile a bounded, declarative SDF recipe to a standalone WebGPU preview."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import Field, model_validator

from astrally.harness.contracts import RGB, Unit, Vec
from astrally.movie.project import Name, Record, fingerprint, sha256

Length = Annotated[float, Field(ge=0.001, le=1000, allow_inf_nan=False)]


class Material(Record):
    color: RGB
    roughness: Unit = 0.6
    emission: float = Field(default=0, ge=0, le=20, allow_inf_nan=False)


class Primitive(Record):
    center: Vec = [0, 0, 0]
    material: Name
    op: Literal["union", "subtract", "smooth_union"] = "union"
    blend_m: Length | None = None

    @model_validator(mode="after")
    def check_blend(self):
        if (self.op == "smooth_union") != (self.blend_m is not None):
            raise ValueError("blend_m is required only for smooth_union")
        return self


class Sphere(Primitive):
    type: Literal["sphere"]
    radius: Length


class Box(Primitive):
    type: Literal["box"]
    half_size: list[Length] = Field(min_length=3, max_length=3)


class Torus(Primitive):
    type: Literal["torus"]
    axis: Literal["x", "y", "z"] = "z"
    major_radius: Length
    minor_radius: Length


Shape = Annotated[Sphere | Box | Torus, Field(discriminator="type")]


def _vec(values: list[float]) -> str:
    return f"vec3f({', '.join(map(str, values))})"


def _distance(shape: Shape) -> str:
    point = f"(p - {_vec(shape.center)})"
    if isinstance(shape, Sphere):
        return f"length({point}) - {shape.radius}"
    if isinstance(shape, Box):
        return f"boxDistance({point}, {_vec(shape.half_size)})"
    axes = {"x": "yzx", "y": "xzy", "z": "xyz"}[shape.axis]
    return f"torusDistance({point}.{axes}, {shape.major_radius}, {shape.minor_radius})"


def _footprint(shapes: list[Shape]) -> float:
    """Half-width enclosing the tile's zero set in XY, including smooth blends."""
    width = 0.0
    for shape in shapes:
        if shape.op == "subtract":
            continue
        if isinstance(shape, Box):
            radii = shape.half_size[:2]
        elif isinstance(shape, Sphere):
            radii = [shape.radius] * 2
        else:
            radii = [shape.major_radius + shape.minor_radius] * 2
            if shape.axis != "z":
                radii["xy".index(shape.axis)] = shape.minor_radius
        for center, radius in zip(shape.center[:2], radii, strict=True):
            width = max(width, abs(center) + radius)
        # Polynomial smooth min lowers the smaller field by at most k/4.
        width += (shape.blend_m or 0) / 4
    return width


class Scene(Record):
    version: Literal["astrally.sdf/1"]
    position: Vec
    target: Vec
    fov_y: float = Field(default=50, ge=15, le=100)
    sun: Vec = [-0.6, -0.4, 0.7]
    repeat_m: Length | None = None
    materials: dict[Name, Material] = Field(min_length=1, max_length=64)
    shapes: list[Shape] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_scene(self):
        if math.dist(self.position, self.target) < 0.005 or math.hypot(*self.sun) < 0.001:
            raise ValueError("expected nonzero camera and sun directions")
        if self.shapes[0].op != "union":
            raise ValueError("start the field with a union")
        for shape in self.shapes:
            if shape.material not in self.materials:
                raise ValueError(f"unknown material {shape.material}")
        if self.repeat_m and self.repeat_m / 2 - _footprint(self.shapes) < 0.05:
            raise ValueError("increase repeat_m to leave 5 cm clearance inside each tile edge")
        return self

    def plan(self) -> dict:
        return dict(
            revision=fingerprint(self.model_dump()),
            shapes=len(self.shapes),
            repeat_m=self.repeat_m,
            requested_backend="webgpu",
            release=False,
        )

    def _tile(self) -> str:
        # Emit only checked numbers and fixed WGSL identifiers. Material names stay in Python.
        lines = []
        for i, shape in enumerate(self.shapes):
            mat = self.materials[shape.material]
            lines.append(
                f"  let s{i} = Surface({_distance(shape)}, {_vec(mat.color)}, "
                f"{mat.roughness}, {float(mat.emission)});"
            )
            if i == 0:
                lines.append("  var field = s0;")
            elif shape.op == "smooth_union":
                lines.append(f"  field = blend(field, s{i}, {shape.blend_m});")
            elif shape.op == "subtract":
                lines.append(f"  field = cut(field, s{i});")
            else:
                lines.append(f"  field = nearer(field, s{i});")
        return "\n".join(lines)

    def export(self, out: Path) -> dict:
        if out.suffix.lower() != ".html" or out.exists() or out.is_symlink():
            raise ValueError("expected a new .html file")
        template = Path(__file__).with_name("sdf.html").read_text(encoding="utf8")
        camera = self.model_dump(include={"position", "target", "fov_y"})
        page = (
            template.replace("/* CAMERA */", json.dumps(camera))
            .replace("/* TILE */", self._tile())
            .replace("/* SUN */", _vec(self.sun))
            .replace("/* PERIOD */", str(self.repeat_m or 0.0))
            .replace("/* EXTENT */", str(_footprint(self.shapes)))
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out.parent) as directory:
            tmp = Path(directory) / "sdf.html"
            tmp.write_text(page, encoding="utf8")
            os.link(tmp, out)
        return {**self.plan(), "preview": str(out), "sha256": sha256(out)}
