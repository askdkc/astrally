"""Automatic 3D and film workers. Blender receives bounded data, never generated code."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from PIL import Image, ImageDraw
from pydantic import Field

from astrally.blender_bridge.runner import require_blender_access
from astrally.movie.project import Name, Record, Text, read_json, sha256
from astrally.scripts.cel_law import tool_path

from . import ai_team, character_standard, studio_job, studio_movie
from .board import write_once

Number = Annotated[float, Field(ge=-100000, le=100000)]
Unit = Annotated[float, Field(ge=0, le=1)]
Vector = Annotated[list[Number], Field(min_length=3, max_length=3)]
Color = Annotated[list[Unit], Field(min_length=3, max_length=3)]


class Part(Record):
    name: Name
    shape: Literal["cube", "sphere", "cylinder", "cone", "torus"]
    position: Vector
    rotation: Vector
    size: Vector
    color: Color
    roughness: Unit
    metallic: Unit
    bevel: float = Field(ge=0, le=1000)
    emission: float = Field(default=0, ge=0, le=1000)


class Camera(Record):
    name: Name
    position: Vector
    target: Vector
    lens: float = Field(ge=1, le=1000)
    ortho: float = Field(ge=0, le=100000)


class Light(Record):
    position: Vector
    target: Vector
    color: Color
    power: float = Field(gt=0, le=10000000)
    size: float = Field(gt=0, le=10000)


class Key(Record):
    name: Text
    bone: str
    frame: int = Field(ge=1)
    position: Vector
    rotation: Vector


class Recipe(Record):
    performance: dict[Name, character_standard.Performance] | None = None
    parts: list[Part] = Field(max_length=1024)
    cameras: list[Camera] = Field(max_length=128)
    lights: list[Light] = Field(max_length=64)
    keys: list[Key] = Field(max_length=20000)
    background: Color

    def check(self, spec, inventory):
        if any(min(part.size) <= 0 for part in self.parts):
            raise ValueError("Nonpositive part size")
        if not spec.scene and not (self.parts and self.cameras):
            raise ValueError("Need scene geometry and cameras")
        if spec.kind == "character" and (self.parts or self.cameras):
            raise ValueError("Preserve approved character geometry and camera registration")
        if spec.kind == "character":
            cast = studio_job.character_board(spec.artwork.check()).board.cast
            if (
                not self.performance
                or self.performance.keys() != cast.keys()
                or len({p.rig for p in self.performance.values()}) != len(cast)
            ):
                raise ValueError("Require smile, run and wave on each character rig")
            for test in self.performance.values():
                test.validate_controls(inventory["bones"][test.rig])
        elif self.performance:
            raise ValueError("Character tests require a reviewed character board")
        for key in self.keys:
            if key.frame > spec.frames or (
                spec.kind == "character" and key.name not in inventory["bones"]
            ):
                raise ValueError("Invalid key or attempt to move a locked camera")
        if (
            not spec.scene
            and spec.kind != "film"
            and {c.name for c in self.cameras} != set(spec.timeline)
        ):
            raise ValueError("Missing named camera")
        if spec.kind == "film" and not spec.scene and len(self.cameras) != 1:
            raise ValueError("New film needs one active camera")
        return self


def blender(spec, action, out, *, source=None, recipe=None, targets=None, size=None, stage=None):
    require_blender_access()
    exe = studio_job.binary("blender")
    projections = {}
    probes = {}
    registered_face = False
    wire = []
    if spec.kind == "character" and action == "render":
        from .studio_character import cameras

        projections = cameras(spec)
        board = studio_job.character_board(spec.artwork.check()).board
        cast = board.cast
        registered_face = spec.scratch and board.character_style not in (
            "photoreal",
            "non-humanoid",
        )
        for name, sheet in cast.items():
            wire.extend([sheet.front, sheet.right, sheet.eye_shape, sheet.mouth_shape])
            if stage != "sculpt":
                probe = (
                    recipe["design"][name]["performance"]
                    if spec.scratch
                    else recipe["performance"][name]
                )
                views = {v: getattr(sheet, v) for v in ("front", "front_right", "right")}
                probes[name] = dict(
                    **probe,
                    views=views,
                    sizes={v["id"]: v["size"] for v in targets if v["id"] in views.values()},
                )
    with TemporaryDirectory(prefix="astrally-studio-") as temp:
        root = Path(temp).resolve()
        config = root / "job.json"
        write_once(
            config,
            dict(
                action=action,
                stage=stage,
                scratch=spec.scratch,
                kind=spec.kind,
                registered_face=registered_face,
                projections=projections,
                probes=probes,
                wire=wire,
                source=str(source) if source else None,
                out=str(out.resolve()),
                frames=spec.frames,
                fps=spec.fps,
                samples=spec.samples,
                tools=str(studio_job.tools()),
                recipe=recipe,
                targets=targets,
                size=size,
            ),
        )
        args = [
            exe,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            Path(__file__).with_name("studio_blender.py"),
            "--",
            config,
        ]
        result = subprocess.run(
            args,
            cwd=root,
            env={
                "HOME": str(root),
                "PATH": tool_path(),
                "TMPDIR": str(root),
                "LANG": "en_US.UTF-8",
                "BLENDER_USER_CONFIG": str(root / "config"),
            },
            capture_output=True,
            text=True,
            timeout=86400,
        )
        if result.returncode or not (root / "report.json").is_file():
            raise ValueError(f"Blender {action} failed: {(result.stdout + result.stderr)[-1400:]}")
        return read_json(root / "report.json")


def _design(spec, role, folder, packet, inventory):
    views = packet["views"]
    images = [(k, folder / "references" / v["reference"]) for k, v in views.items()]
    data = {
        k: packet[k]
        for k in ("task", "strategy", "issues", "diagnosis", "comparisons", "workflows")
        if k in packet
    }
    data.update(
        kind=spec.kind, inventory=inventory, frames=spec.frames, fps=spec.fps, targets=spec.timeline
    )
    if spec.kind == "character":
        from .studio_character import repair_feedback

        standard, details = character_standard.references(spec)
        data.update(
            standard=standard,
            feedback=repair_feedback(packet, folder, images),
            guides=character_standard.handoff(),
            exercise=character_standard.PROBES,
        )
        images.extend(details)
    answer = ai_team.ask(
        role,
        "Propose an editable Blender scene matching the supplied targets at their native sizes. "
        "Use metres, Z up, linear RGB from 0 to 1, Euler XYZ in degrees. Size is full dimensions. "
        "Cameras look at target. ortho is horizontal span or 0 for perspective with lens in mm. "
        "For new 3D scenes name one camera per view ID. For film use one camera with keyed motion "
        "and assign positions and rotations at the requested 1-based frame numbers. "
        "Key names address objects, bone is empty or the pose bone name. Retain existing cameras "
        "and objects in supplied scenes. For characters only adjust the reviewed rig with keys. "
        "For luminous objects set emission to strength and color to linear emission RGB. "
        "Use empty lists for unchanged components. Do not improvise a substitute for unsupported "
        "features, return a blocker instead. Return recipe as JSON encoded text.",
        dict(data, schema=Recipe.model_json_schema()),
        images,
        ai_team._object(dict(recipe=ai_team.TEXT, blocker=ai_team.TEXT)),
    )
    if answer["blocker"].strip():
        raise ValueError("Studio maker: " + answer["blocker"][:500])
    return Recipe.model_validate_json(answer["recipe"]).check(spec, inventory).model_dump()


def sizes(folder, views):
    result = {}
    for name, view in views.items():
        with Image.open(folder / "references" / view["reference"]) as im:
            result[name] = list(im.size)
    return result


def targets(spec, dimensions, full):
    if full:
        size = next(iter(dimensions.values()))
        return [dict(id=f"f{i:07}", frame=i, size=size) for i in range(1, spec.frames + 1)]
    return [dict(id=k, frame=n, size=dimensions[k]) for k, n in spec.timeline.items()]


def _make(spec, role, folder, packet):
    work = folder / "work"
    dims = sizes(folder, packet["views"])
    size = next(iter(dims.values()))
    if spec.kind == "film" and len(set(map(tuple, dims.values()))) != 1:
        raise ValueError("Film targets require the same canvas")
    full = packet["stage"] in ("preview", "cut")
    if packet["stage"] == "preview":
        spec = spec.model_copy(update={"samples": min(spec.samples, 16)})
    scene = work / "scene.blend"
    if spec.scratch:
        from .studio_forge import build

        build(spec, role, folder, packet, dims)
    elif full:
        if not (folder / "base/scene.blend").is_file():
            raise ValueError("A reviewed keyframe scene is required before rendering the cut")
        previous = read_json(folder / "base/studio.json")
        decision = ai_team.ask(
            role,
            "Check the prior approved stage and render specification against the brief. "
            "Authorize the next render only when the reviewed stage, edit clock, native canvas "
            "and intended action agree. State what must be preserved and what to inspect. "
            "The preview uses reduced samples. Do not alter any approved keys.",
            dict(
                task=packet["task"],
                stage=packet["stage"],
                frames=spec.frames,
                fps=spec.fps,
                samples=spec.samples,
                previous_stage=previous["stage"],
                size=size,
                recipe=read_json(folder / "base/recipe.json"),
            ),
            [
                (name, folder / "references" / view["reference"])
                for name, view in packet["views"].items()
            ],
            ai_team._object(dict(authorize={"type": "boolean"}, observations=ai_team.TEXT)),
        )
        if decision["authorize"] is not True or not decision["observations"].strip():
            raise ValueError("Render held by production AI: " + decision["observations"][:400])
        write_once(work / "render-decision.json", decision)
        for name in ("scene.blend", "recipe.json"):
            shutil.copyfile(folder / "base" / name, work / name)
    else:
        source = spec.scene.check() if spec.scene else None
        inventory = blender(spec, "inventory", work, source=source) if source else {}
        if inventory.get("bones") and not spec.artwork:
            raise ValueError("Rigged scenes require the character board and Humanoit profile")
        recipe = _design(spec, role, folder, packet, inventory)
        write_once(work / "recipe.json", recipe)
        if source and not any(recipe[k] for k in ("parts", "keys", "lights", "cameras")):
            shutil.copyfile(source, scene)
        else:
            blender(spec, "build", work, source=source, recipe=recipe, size=size)
    frames = work / "frames"
    frames.mkdir()
    audit = blender(
        spec,
        "render",
        frames,
        source=scene,
        targets=targets(spec, dims, full),
        stage=packet["stage"],
        recipe=read_json(work / "recipe.json") if spec.kind == "character" else None,
    )
    report = dict(
        dimensions=dims,
        scene_sha256=sha256(scene),
        audit=audit,
        stage=packet["stage"],
        samples=spec.samples,
    )
    if spec.original:
        report["comparison"] = studio_movie.compare_original(
            spec, frames, full, work / "comparison"
        )
    if spec.kind == "film" and bool(audit["rigs"]) != bool(spec.artwork):
        raise ValueError("A rigged film needs its approved cast board and character fit")
    if full:
        studio_movie.encode(spec, frames, work / "cut.mov")
        report["movie"] = studio_movie.verify(spec, frames, work / "cut.mov", size)
    if spec.kind == "character":
        from .studio_character import measure

        report["comparison_fab"] = character_standard.comparison(audit, packet["stage"] != "sculpt")
        verify_diagnostics(spec, frames, packet["stage"])
        report["character"] = measure(spec, scene, frames)
    write_once(work / "studio.json", report)


def _capture(spec, folder, packet):
    work = folder / "work"
    report = read_json(work / "studio.json")
    scene = work / "scene.blend"
    if report["scene_sha256"] != sha256(scene):
        raise ValueError("Stale Blender report")
    full = packet["stage"] in ("preview", "cut")
    if packet["stage"] == "preview":
        spec = spec.model_copy(update={"samples": min(spec.samples, 16)})
    dims = report["dimensions"]
    with TemporaryDirectory(prefix="astrally-reopen-") as tmp:
        out = Path(tmp).resolve()
        shots = targets(spec, dims, full)
        actual = blender(
            spec,
            "render",
            out,
            source=scene,
            targets=shots,
            stage=packet["stage"],
            recipe=read_json(work / "recipe.json") if spec.kind == "character" else None,
        )
        if spec.scratch:
            for light in ("left", "right", "rear"):
                name = "light-" + light + ".png"
                with Image.open(out / name) as a, Image.open(work / "frames" / name) as b:
                    if a.size != b.size or a.tobytes() != b.tobytes():
                        raise ValueError("Changed relighting test")
        if spec.kind == "character":
            for name in verify_diagnostics(spec, out, packet["stage"]):
                with Image.open(out / name) as a, Image.open(work / "frames" / name) as b:
                    if a.size != b.size or a.mode != b.mode or a.tobytes() != b.tobytes():
                        raise ValueError("Changed rig or wireframe diagnostic: " + name)
            if (
                character_standard.comparison(actual, packet["stage"] != "sculpt")
                != report["comparison_fab"]
            ):
                raise ValueError("Changed topology comparison")
        if actual != report["audit"]:
            raise ValueError("Changed geometry or rig on reopen")
        for item in shots:
            name = item["id"] + ".png"
            with Image.open(out / name) as a, Image.open(work / "frames" / name) as b:
                if (
                    list(a.size) != item["size"]
                    or a.size != b.size
                    or a.mode != b.mode
                    or a.tobytes() != b.tobytes()
                ):
                    raise ValueError(f"Reopened frame differs: {name}")
        if (
            spec.original
            and studio_movie.compare_original(spec, out, full, None) != report["comparison"]
        ):
            raise ValueError("Original film comparison changed")
        if full:
            check = studio_movie.verify(spec, out, work / "cut.mov", next(iter(dims.values())))
            if report["movie"] != check:
                raise ValueError("Movie replay changed")
        captures = {}
        for k, t in spec.timeline.items():
            f = work / "frames" / (f"f{t:07}.png" if full else k + ".png")
            captures[k] = base64.b64encode(f.read_bytes()).decode("ascii")
    return json.dumps(dict(evidence=packet["evidence"], captures=captures))


def verify_diagnostics(spec, frames, stage):
    from astrally.direct.shot import Asset

    from .board import inspect_still

    names = []
    for actor, sheet in studio_job.character_board(spec.artwork.check()).board.cast.items():
        names.extend(
            f"wire.{key}.png"
            for key in (sheet.front, sheet.right, sheet.eye_shape, sheet.mouth_shape)
        )
        if stage != "sculpt":
            for action in ("smile", "wave", "run"):
                for angle in ("front", "front_right", "right"):
                    previous = None
                    for i in range(3):
                        name = f"probe.{actor}.{action}.{angle}.{i}.png"
                        asset = Asset(file=name, sha256=sha256(frames / name))
                        seen = set()
                        inspect_still(asset, frames, name, seen=seen)
                        if seen == previous:
                            raise ValueError("Static character pose test " + name)
                        previous = seen
                        names.append(name)
    for name in names:
        with Image.open(frames / name) as im:
            if im.convert("L").getextrema()[0] == im.convert("L").getextrema()[1]:
                raise ValueError("Empty diagnostic " + name)
    return names


def diagnostics(folder):
    frames = folder / "work/frames"
    return [
        (p.stem, p)
        for pattern in ("wire.*.png", "probe.*.png")
        for p in sorted(frames.glob(pattern))
    ]


def comparisons(folder, views):
    review = folder / "work/scene.blend.fit/review"
    return [
        (name + " " + kind, review / name / (kind + ".png"))
        for name in views
        for kind in ("overlay-50", "difference")
    ]


def _inspect(spec, folder, packet, task):
    work = folder / "work"
    report = read_json(work / "studio.json")
    audit = report["audit"]
    views = {k: v["reference"] for k, v in packet["views"].items()}
    fields = {
        "editable": ai_team.VERDICT,
        "brief": ai_team.VERDICT,
        "diagnosis": ai_team.TEXT,
        "technical_limit": {"type": "boolean"},
    }
    standard = None
    details = []
    extra = {}
    instructions = ""
    if spec.kind == "character":
        standard, details = character_standard.references(spec)
        details += diagnostics(folder) + comparisons(folder, views)
        panel = ai_team._object(dict(verdict=ai_team.VERDICT, observation=ai_team.TEXT))
        fields["panels"] = ai_team._object(dict.fromkeys(views, panel))
        instructions = (
            " For every panel compare target, reopened CG, half overlay and difference mask. "
            "Record a specific observation and verdict for each, even on failed revisions. "
            "Identify the editable part responsible for each visible defect."
        )
        fields["construction"] = ai_team.VERDICT
        if packet["stage"] != "sculpt":
            fields.update(dict.fromkeys(("smile", "wave", "run"), ai_team.VERDICT))
    if "movie" in report:
        fields["motion"] = ai_team.VERDICT
    answer = ai_team.ask(
        "inspector",
        "Compare the reopened captures and the target artwork. Inspect the Blender recipe and "
        "audit for editability, brief compliance, silhouette, contacts and defects. For a cut "
        "also check motion and timing. Require revision for visible defects or missing evidence."
        + instructions,
        dict(
            task=task,
            stage=packet["stage"],
            recipe=read_json(work / "recipe.json"),
            audit=audit,
            standard=standard,
            comparison=report.get("comparison_fab"),
            frames=spec.frames,
            fps=spec.fps,
            timing=report.get("movie", {}).get("changes"),
            audio=report.get("movie", {}).get("audio"),
        ),
        ai_team._pairs(folder, views)
        + details
        + motion_images(folder)
        + (relit(folder) if spec.scratch else []),
        ai_team._object(fields),
    )
    scores = {k: {"pass": 1000000, "revise": 0}[answer[k]] for k in ("editable", "brief")}
    scores["geometry"] = 1000000 * int(
        audit["geometry"]["pass"] is True and all(v["pass"] for v in audit["rigs"].values())
    )
    if spec.scratch:
        samples = list(audit["fabric"].values())
        if packet["stage"] == "rig":
            stress = audit["stress"]
            samples.extend(t["fabric"] for actor in stress.values() for t in actor.values())
            scores["deformation"] = 1000000 * int(bool(stress) and all(stress.values()))
        scores["fabric"] = 1000000 * int(
            all(v["passed"] for check in samples for v in check.values())
        )
        scores["relighting"] = 1000000 * int(light_response(folder))
    if spec.artwork and packet["stage"] != "sculpt":
        scores["rig"] = 1000000 * int(
            bool(audit["rigs"]) and all(v["pass"] is True for v in audit["rigs"].values())
        )
    if spec.kind == "character":
        panels = answer["panels"]
        if panels.keys() != views.keys():
            raise ValueError("Missing or unexpected character panel observations")
        extra["panels"] = panels
        fit = read_json(work / "scene.blend.fit/review/fit.json")
        for name, panel in panels.items():
            exact = fit["panels"][name]["different_pixels"] == 0
            scores["panel." + name] = 1000000 * int(exact and panel["verdict"] == "pass")
        scores["topology"] = 1000000 * int(report["comparison_fab"]["passed"])
        scores["construction"] = 1000000 * int(answer["construction"] == "pass")
        if packet["stage"] != "sculpt":
            scores["performance"] = 1000000 * int(
                bool(audit["performance"])
                and all(answer[k] == "pass" for k in ("smile", "wave", "run"))
            )
        scores["character_fit"] = 1000000 * int(report["character"]["passed"] is True)
    if spec.original:
        scores["original_video"] = report["comparison"]["minimum"]
    if packet["stage"] == "cut":
        scores["master"] = 1000000 * int(report["samples"] == spec.samples)
    if "movie" in report:
        scores["timeline"] = 1000000 * int(report["movie"]["frames"] == spec.frames)
        scores["motion"] = 1000000 * int(
            report["movie"]["changes"] > 0 and answer["motion"] == "pass"
        )
    return json.dumps(
        dict(
            evidence=packet["evidence"],
            measurements=scores,
            diagnosis=answer["diagnosis"],
            technical_limit=answer["technical_limit"],
            **extra,
        )
    )


def light_response(folder):
    import numpy as np

    images = []
    for _, path in relit(folder):
        with Image.open(path) as image:
            images.append(np.asarray(image.convert("RGB"), dtype=np.int16))
    return len(images) == 3 and all(
        np.any(abs(images[i] - images[j]) > 4) for i, j in ((0, 1), (0, 2), (1, 2))
    )


def relit(folder):
    return [
        (f"light {name}", folder / "work/frames" / f"light-{name}.png")
        for name in ("left", "right", "rear")
    ]


def motion_images(folder):
    if not (folder / "work/cut.mov").is_file():
        return []
    frames = sorted((folder / "work/frames").glob("f*.png"))
    if len(frames) <= 16:
        return [(f"cut frame {i + 1}", frame) for i, frame in enumerate(frames)]
    # Every frame is represented chronologically. Preserve native targets separately.
    sheets = []
    for start in range(0, len(frames), 32):
        group = frames[start : start + 32]
        page = Image.new("RGB", (4 * 320, ((len(group) + 3) // 4) * 202))
        draw = ImageDraw.Draw(page)
        for i, path in enumerate(group):
            with Image.open(path) as frame:
                frame.thumbnail((320, 180))
                left = i % 4 * 320
                top = i // 4 * 202
                page.paste(frame, (left + (320 - frame.width) // 2, top))
                draw.text((left + 6, top + 181), f"FRAME {start + i + 1}", fill="white")
        dst = folder / f"sequence-{start}.png"
        page.save(dst)
        sheets.append((f"Frames {start + 1} to {start + len(group)} in row order", dst))
    return sheets


@dataclass(frozen=True)
class Worker(ai_team.Worker):
    spec: studio_job.Studio

    def run(self, folder, packet, writable):
        if writable and self.role in {"designer", "maker"}:
            if packet["stage"] == "quality_board":
                return ai_team._make(
                    self.role,
                    folder,
                    dict(
                        packet,
                        task="Create only original 2D target art for this later "
                        + self.spec.kind
                        + " production, not a model or movie. Target frame map: "
                        + str(self.spec.timeline)
                        + ". Brief: "
                        + self.task,
                    ),
                )
            return _make(self.spec, self.role, folder, packet)
        if not writable and self.role == "inspector":
            if packet["operation"] == "capture":
                return _capture(self.spec, folder, packet)
            if packet["operation"] == "measure":
                return _inspect(self.spec, folder, packet, self.task)
        if not writable and self.role == "reviewer":
            return ai_team._review(
                folder,
                packet,
                self.task,
                self.public,
                studio=self.spec.kind,
                character=self.spec if self.spec.kind == "character" else None,
            )
        raise ValueError("Unexpected studio operation")
