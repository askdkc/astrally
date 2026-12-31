"""Unseeded board reconstruction, sculpt corrections and editable rig planning."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, model_validator

from astrally.harness.runner import _mesh
from astrally.movie.project import Name, Record, Text, read_json, sha256

from . import ai_team, character_standard, reconstruct, registration, studio_character, studio_job
from .board import write_once
from .turnaround import Assembly

Coord = Annotated[float, Field(ge=0, le=1)]
Point = Annotated[list[Coord], Field(min_length=3, max_length=3)]


class Joint(Record):
    name: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,43}$")]
    parent: str
    head: Point
    tail: Point
    radius: float = Field(gt=0, le=0.5)
    axis: Literal["X", "Y", "Z"]
    flex: float = Field(ge=1, le=155)


class Brush(Record):
    center: Point
    radius: float = Field(gt=0, le=0.4)
    offset: Annotated[
        list[Annotated[float, Field(ge=-0.1, le=0.1)]], Field(min_length=3, max_length=3)
    ]


class Pattern(Record):
    name: Name
    flat_m: list[
        Annotated[list[Annotated[float, Field(ge=-10, le=10)]], Field(min_length=2, max_length=2)]
    ] = Field(min_length=3, max_length=4096)
    draped: list[Point]
    triangles: list[Annotated[list[int], Field(min_length=3, max_length=3)]] = Field(
        min_length=1, max_length=8192
    )
    color: Point
    strain_limit: float = Field(gt=0, le=1)
    max_strained_fraction: Coord
    clearance_m: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def topology(self):
        if len(self.flat_m) != len(self.draped) or {
            i for triangle in self.triangles for i in triangle
        } != set(range(len(self.flat_m))):
            raise ValueError("Pattern and draped vertices must correspond")
        flat = np.asarray(self.flat_m)
        for face in self.triangles:
            a, b, c = flat[face]
            if abs(np.linalg.det([b - a, c - a])) < 1e-10:
                raise ValueError("Collapsed sewing pattern")
        return self


class Component(Record):
    name: Name
    role: Literal[
        "face", "hair", "xl", "xr", "il", "ir", "bl", "br", "el", "er", "lip", "nose", "other"
    ]
    vertices: list[Point] = Field(min_length=4, max_length=16384)
    faces: list[Annotated[list[int], Field(min_length=3, max_length=4)]] = Field(
        min_length=2, max_length=32768
    )
    color: Point

    @model_validator(mode="after")
    def check_mesh(self):
        if (
            any(len(set(f)) != len(f) for f in self.faces)
            or {i for f in self.faces for i in f} != set(range(len(self.vertices)))
            or np.linalg.matrix_rank(np.diff(self.vertices, axis=0)) != 3
        ):
            raise ValueError("Require indexed, non-flat editable components")
        return self


class Design(Record):
    neck_cut_z: Coord | None = None
    components: list[Component] = Field(default_factory=list, max_length=256)
    actor: Name
    performance: character_standard.Performance | None = None
    silhouette: Text
    expression: Text
    test_action: Text
    brushes: list[Brush] = Field(max_length=128)
    joints: list[Joint] = Field(min_length=2, max_length=150)
    garments: list[Pattern] = Field(max_length=32)

    @model_validator(mode="after")
    def hierarchy(self):
        names = {bone.name for bone in self.joints}
        if "ROOT" in names or len(names) != len(self.joints):
            raise ValueError("ROOT already exists. Specify only distinct deform bones")
        ordered = []
        ready = {"ROOT"}
        while len(ordered) < len(self.joints):
            remaining = [
                bone for bone in self.joints if bone.name not in ready and bone.parent in ready
            ]
            if not remaining:
                raise ValueError("Missing parent or cycle in skeleton")
            for bone in remaining:
                if math.dist(bone.head, bone.tail) < 0.001:
                    raise ValueError("Zero-length deform bone: " + bone.name)
                ready.add(bone.name)
                ordered.append(bone)
        self.joints = ordered
        if self.performance:
            if self.performance.rig != self.actor + "-armature":
                raise ValueError("Wrong rig for character test")
            self.performance.validate_controls({b.name: b for b in self.joints})
        faces = [m for m in self.components if m.role == "face"]
        if faces and (
            len(faces) != 1
            or self.neck_cut_z is None
            or not min(v[2] for v in faces[0].vertices)
            < self.neck_cut_z
            < max(v[2] for v in faces[0].vertices)
        ):
            raise ValueError("Fit the head base across the normalized neck cut")
        if not faces and self.neck_cut_z is not None:
            raise ValueError("Cannot remove head without replacement")
        layers = [g.name for g in self.garments + self.components]
        if len(set(layers)) != len(layers) or any(len(self.actor + "." + n) > 63 for n in layers):
            raise ValueError("Duplicate garment")
        return self


class Plan(Record):
    actors: list[Design] = Field(min_length=1, max_length=32)


def reconstruct_board(spec, folder):
    lock = spec.artwork.check()
    state = studio_job.character_board(lock)
    folder.mkdir(exist_ok=True)
    setup, _ = registration.automatic(state, lock.parent, folder)
    data = reconstruct.Setup.model_validate(read_json(setup))
    if any(s.seed for s in data.subjects.values()):
        raise ValueError("A new character may not import an existing base mesh")
    result = reconstruct.reconstruct(lock, setup, folder / "geometry", contour_device="cpu")
    path = Path(result["assembly"])
    if result["turnaround"]["passed"] is not True:
        raise ValueError("Initial reconstruction did not pass all eight directions")
    return dict(
        assembly=str(path),
        sha256=sha256(path),
        registration=sha256(setup),
        turnaround=sha256(Path(result["turnaround"]["report"])),
    )


def geometry(spec, packet, dimensions):
    evidence = packet["reconstruction"]
    path = Path(evidence["assembly"])
    if sha256(path) != evidence["sha256"]:
        raise ValueError("Changed character assembly")
    assembly = Assembly.model_validate(read_json(path))
    lock = studio_job.character_board(spec.artwork.check())
    if assembly.board_sha256 != lock.digest or assembly.subjects.keys() != lock.board.cast.keys():
        raise ValueError("Different cast or artwork")
    projections = studio_character.cameras(spec)
    actors = {}
    for name, part in assembly.subjects.items():
        src = part.mesh.resolve(path.parent)
        _mesh(src)
        obj = read_json(src)
        panel = lock.board.cast[name].front
        canonical = projections[panel]
        ratio = (
            canonical["scale"]
            * dimensions[panel][0]
            / max(dimensions[panel])
            / part.views[panel].width
        )

        def transform(
            points, ratio=ratio, center=part.views[panel].target, target=canonical["target"]
        ):
            return ((np.asarray(points) - center) * ratio + target).tolist()

        obj["vertices"] = transform(obj["vertices"])
        views = {}
        for key in lock.board.cast[name].model_dump().values():
            v = part.views[key]
            view = projections.get(
                key,
                dict(
                    target=transform(v.target),
                    scale=v.width * ratio * max(dimensions[key]) / dimensions[key][0],
                    azimuth=v.azimuth,
                ),
            )
            views[key] = dict(**view, elevation=0 if key in projections else v.elevation)
        actors[name] = dict(mesh=obj, color=part.color, views=views)
    return actors


def propose(role, task, images, actors, feedback, standard=None):
    answer = ai_team.ask(
        role,
        "Plan real geometry changes and an articulated skeleton for each reconstructed subject. "
        "Use normalized body bounds, X horizontal, Y depth with front at low Y, Z up. "
        "Plan face first: socket depth, cheeks and jaw across angles. Use a small number of "
        "smooth brushes only when supported by several views. Keep the cel silhouette "
        "and line hierarchy. Never paint fixed shadows or patch a single view. "
        "Propose local stress axes and angles as inferences, never as verified results. "
        "Blender will measure both directions of each proposed axis after binding. "
        "ROOT is an existing non-deforming world control. Do NOT emit ROOT in joints. "
        "Start joints with pelvis, parent='ROOT', head and tail distinct, then list its "
        "descendants. Each parent must be ROOT or a declared joint, names case-sensitive. "
        "Build anatomical chains, "
        "including spine, clavicles, upper arms, forearms, wrists, articulated hands, thighs, "
        "knees, ankles and facial controls as applicable. Give each bone a binding radius in units "
        "of body height and a test angle in local degrees. Specify anticipation, action, recovery, "
        "a hard contact and occlusion test. Give garments separate flat patterns in metres "
        "and matching draped vertices; use supplied fabric limits, never guess missing tolerances. "
        "Use separate editable components for the actual head, both eye openings (xl,xr), "
        "irises (il,ir), brows (bl,br), ears (el,er), nose, lip and separate hair locks. "
        "Use the same normalized coordinates, indexed triangle/quad loops and linear RGB. "
        "For a separate head, supply neck_cut_z in normalized coordinates. The shared hull "
        "above this plane is removed. Include the neck join at the lower end of the head. "
        "If other anatomical parts cross the plane or geometry is uncertain report a blocker. "
        "If an essential observation, garment pattern or limit is missing, report the blocker. "
        "Return the proposal as JSON text satisfying the given schema.",
        dict(
            task=task,
            actors=actors,
            feedback=feedback,
            schema=Plan.model_json_schema(),
            standard=standard,
            guides=character_standard.handoff(),
            exercise=character_standard.PROBES if standard else None,
        ),
        images,
        ai_team._object(dict(proposal=ai_team.TEXT, blocker=ai_team.TEXT)),
    )
    if answer["blocker"].strip():
        raise ValueError("Sculpt held: " + answer["blocker"][:500])
    result = Plan.model_validate_json(answer["proposal"])
    if standard and any(not a.performance for a in result.actors):
        raise ValueError("Missing action tests before rig approval")
    by_name = {a.actor: a.model_dump() for a in result.actors}
    if set(by_name) != set(actors) or len(by_name) != len(result.actors):
        raise ValueError("Require exactly one proposal per character")
    return by_name


def build(spec, role, folder, packet, dims):
    from .studio_adapter import blender

    work = folder / "work"
    images = [(name, folder / "references" / v["reference"]) for name, v in packet["views"].items()]
    standard, details = character_standard.references(spec)
    images.extend(details)
    feedback = studio_character.repair_feedback(packet, folder, images)
    if packet["stage"] == "sculpt":
        actors = geometry(spec, packet, dims)
        summary = {}
        for key, actor in actors.items():
            vertices = np.asarray(actor["mesh"]["vertices"])
            summary[key] = dict(
                bounds=[vertices.min(0).tolist(), vertices.max(0).tolist()],
                vertices=len(vertices),
                views=list(actor["views"]),
            )
        design = propose(role, packet["task"], images, summary, feedback, standard)
        if studio_job.character_board(spec.artwork.check()).board.character_style not in (
            "photoreal",
            "non-humanoid",
        ):
            from .face_edges import PARTS

            for actor in design.values():
                if (
                    set(PARTS)
                    - {"jaw", "texture", "head"}
                    - {m["role"] for m in actor["components"]}
                ):
                    raise ValueError("Incomplete editable anime head and feature components")
        recipe = dict(design=design, assembly=packet["reconstruction"]["sha256"])
        write_once(work / "recipe.json", recipe)
        blender(
            spec,
            "sculpt",
            work,
            recipe=dict(actors=actors, design=design),
            size=next(iter(dims.values())),
        )
    else:
        base = folder / "base"
        recipe = read_json(base / "recipe.json")
        response = ai_team.ask(
            role,
            "Check the approved joint chains and flex limits against the character views. "
            "Identify axis, contact or binding problems, and refuse binding if not suitable. "
            "Do not change signed limits.",
            dict(
                task=packet["task"],
                design=recipe["design"],
                feedback=feedback,
                standard=standard,
                guides=character_standard.handoff(),
            ),
            images,
            ai_team._object(dict(bind={"type": "boolean"}, reason=ai_team.TEXT)),
        )
        if response["bind"] is not True or not response["reason"].strip():
            raise ValueError("Rig held: " + response["reason"][:500])
        write_once(work / "recipe.json", recipe)
        write_once(work / "binding.json", response)
        blender(spec, "bind", work, source=base / "scene.blend", recipe=recipe)
