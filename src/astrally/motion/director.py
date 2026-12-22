"""Constrained, source-bound edits to native production recipes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field, FiniteFloat

from astrally.direct import shot, world
from astrally.direct.lighting import InkLight
from astrally.movie.project import Name, Record, Sha, read_json, sha256

Scene = world.World | shot.Recipe


def publish(out: Path, data: dict) -> dict:
    if out.suffix != ".json" or out.exists() or out.is_symlink():
        raise ValueError("Choose a new .json file")
    out.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=out.parent) as folder:
        temp = Path(folder) / "document"
        temp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8"
        )
        os.link(temp, out)
    return dict(out=str(out), sha256=sha256(out), approval="pending")


def validate(data: dict, folder: Path) -> Scene:
    scene: Scene
    if data.get("version") == "astrally.render/1":
        scene = shot.Recipe.model_validate(data)
        if not isinstance(scene.source, shot.Ink):
            raise ValueError("Use an astrmesh/1 recipe or Direct World")
        shot.pose_paths(scene, scene.inputs(folder))
    else:
        scene = world.World.model_validate(data)
        world._validate(scene)
        if scene.end - scene.start > 36000:
            raise ValueError("Split the shot into at most 36000 frames")
        for actor in scene.characters.values():
            world._timesheet(scene, actor)
        for frame in range(scene.start, scene.end):
            world._view(scene, frame)
    return scene


def open_recipe(path: Path) -> tuple[str, dict, Scene]:
    pin = sha256(path)
    data = read_json(path)
    scene = validate(data, path.parent)
    if sha256(path) != pin:
        raise ValueError("Recipe changed while reading")
    return pin, data, scene


def revise(path: Path, out: Path, pin: str, data: dict) -> dict:
    if out.parent.resolve() != path.parent.resolve():
        raise ValueError("Write the new recipe alongside its source to preserve asset paths")
    scene = validate(data, path.parent)
    if isinstance(scene, world.World) and (scene.contacts or scene.patches or scene.part_motion):
        rows = world._stage(scene)
        if scene.part_motion:
            for row in rows:
                camera, matrix = world._view(scene, row["frame"])
                row.update(camera=camera, projection=matrix.tolist())
            world.parts.evaluate(scene, rows, world.project)
    if sha256(path) != pin:
        raise ValueError("Stale recipe revision")
    return dict(publish(out, data), recipe_sha256=pin)


class Controls(Record):
    version: Literal["astrally.controls/1"]
    recipe_sha256: Sha
    yaw: list[shot.Angle] | None = None
    center: shot.Vec | None = None
    height_units: FiniteFloat | None = None
    lighting: InkLight | None = None
    poses: list[int] | None = None
    node_yaw: dict[Name, FiniteFloat] | None = None
    friction: dict[Name, FiniteFloat] | None = None
    wind: shot.Vec | None = None
    lens_mm: FiniteFloat | None = Field(default=None, gt=0)
    position: shot.Vec | None = None
    target: shot.Vec | None = None


def describe(path: Path) -> dict:
    pin, data, scene = open_recipe(path)
    result: dict = dict(recipe_sha256=pin, version="astrally.controls/1")
    if isinstance(scene, shot.Recipe):
        assert isinstance(scene.source, shot.Ink)
        result.update(
            yaw=scene.yaw,
            center=scene.source.center,
            height_units=scene.source.height_units,
            lighting=data["source"].get("lighting"),
            poses=list(range(len(scene.yaw))),
        )
        return dict(kind="astrmesh/1", fps=scene.fps, controls=result)
    return dict(
        kind="world",
        fps=scene.fps,
        controls=dict(result, wind=scene.wind),
        camera=scene.camera.model_dump(),
        nodes=list(scene.nodes),
        surfaces=[k for k, v in scene.characters.items() if v.surface],
    )


def apply(path: Path, patch: Path | dict, out: Path) -> dict:
    edit = Controls.model_validate(read_json(patch) if isinstance(patch, Path) else patch)
    pin, data, scene = open_recipe(path)
    if edit.recipe_sha256 != pin:
        raise ValueError("Stale controls for a different recipe revision")
    values = edit.model_dump(exclude_unset=True, exclude={"version", "recipe_sha256"})
    if not values or any(v is None and k != "lighting" for k, v in values.items()):
        raise ValueError("Supply explicit controls")
    if isinstance(scene, shot.Recipe):
        if values.keys() - {"yaw", "poses", "center", "height_units", "lighting"}:
            raise ValueError("Unsupported mesh controls")
        if "yaw" in values:
            if len(values["yaw"]) != len(scene.yaw):
                raise ValueError("Preserve frame count")
            data["yaw"] = values.pop("yaw")
        if "poses" in values:
            indices = values.pop("poses")
            n = len(scene.yaw)
            if len(indices) != n or any(i < 0 or i >= n for i in indices):
                raise ValueError("Pose controls must reference existing frames")
            original = data["source"]["poses"]
            if len(original) > 1:
                values["poses"] = [original[i] for i in indices]
        data["source"].update(values)
    else:
        if values.keys() - {"wind", "lens_mm", "position", "target", "node_yaw", "friction"}:
            raise ValueError("Unsupported world controls")
        if "wind" in values:
            data["wind"] = values.pop("wind")
        for name, yaw in values.pop("node_yaw", {}).items():
            if name not in scene.nodes or scene.nodes[name].rotation:
                raise ValueError("Expected a node without quaternion keys")
            data["nodes"][name]["yaw"] = yaw
        for name, friction in values.pop("friction", {}).items():
            if name not in scene.characters or not scene.characters[name].surface:
                raise ValueError("Expected a character with a surface")
            data["characters"][name]["surface"]["friction"] = friction
        data["camera"].update(values)
    return revise(path, out, pin, data)
