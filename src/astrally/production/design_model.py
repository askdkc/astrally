"""Build the editable design assembly only after the signed original artwork gate."""

from __future__ import annotations

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from PIL import Image
from pydantic import Field

from astrally.blender_bridge.runner import require_blender_access
from astrally.harness.runner import locked
from astrally.movie.project import Record, Text, fingerprint, read_json, sha256
from astrally.scripts.cel_law import tool_path, verify_program

from . import ai_team, art, fit, gateway, live_sessions, studio_job, supervision
from .board import TURNAROUND, Panel, write_once
from .gates import local


class Style(Record):
    hair: Literal["short", "bob", "long", "bun", "pony"]
    fringe: Literal["open", "swept", "straight"]
    volume: float = Field(ge=2, le=19)
    part: float = Field(ge=-22, le=22)
    skin: list[float] = Field(min_length=3, max_length=3)
    jaw: float = Field(ge=-0.025, le=0.12)
    lift: float = Field(ge=0, le=8)
    nose: float = Field(ge=0, le=7)
    eye: float = Field(ge=0, le=0.45)
    brow: float = Field(ge=-3, le=6)
    skirt: bool
    long: bool
    asymmetric: bool
    gold: bool
    dark_bottom: bool
    puff: bool
    frogs: bool
    buttons: int = Field(ge=0, le=18)
    neck_jewel: bool
    belt: bool
    overskirt: bool
    observations: Text


def _master(work):
    paths = []
    for key in ("master", "detail-master"):
        path = local(work, key + ".json")
        check = art.check_file(path)
        if not check["portrait_checked"] or check["lispect"]["status"] != "proved":
            raise ValueError("Unverified portrait pair")
        m = art.Master.model_validate(read_json(path))
        for angle in ("front", "three_quarter"):
            paths.append(
                (key + " " + angle, getattr(m.candidates[m.selected], angle).resolve(work))
            )
    return paths


def comparison_views(work, targets):
    views = {}
    for key, target in targets:
        scope, angle = key.split()
        with Image.open(target) as im:
            w, h = im.size
        pair = art.Master.model_validate(read_json(local(work, scope + ".json")))
        marks = getattr(pair.portrait, angle)
        # In the artwork "left" may refer to the face rather than the camera.
        # A camera at positive X projects the nose towards image left.
        yaw = 0
        if angle != "front":
            shift = marks.mouth[1][0] - sum(marks.face_x) / 2
            if abs(shift) < 1:
                raise ValueError("Ambiguous oblique landmark direction")
            yaw = 35 if shift < 0 else -35
        is_head = scope == "detail-master"
        # Native camera registration is computed once from the artwork, never
        # moved to improve the score of a particular render.
        height = 0.242 if is_head else 1.7
        span = height * max(w, h) / (marks.chin_y - marks.top_y if is_head else h - 2 * marks.top_y)
        center = 1.419 + (marks.chin_y - h / 2) * span / max(w, h) if is_head else 0.837
        views[key] = dict(
            size=[w, h], yaw=yaw, span=span, center=[0, -0.055 if is_head else 0, center]
        )
    return views


def compare(stage, targets):
    results = {}
    for index, (key, path) in enumerate(targets):
        panel = Panel(
            id="art" + str(index),
            role="character",
            direction=key,
            preserve=["identity"],
            image=dict(file=path.name, sha256=sha256(path)),
        )
        results[key] = fit._compare(
            path.parent,
            panel,
            local(stage, f"match-{index}.png"),
            stage / f"compare-{index}",
            device="cpu",
        )
    write_once(stage / "art-comparison.json", results)
    return results


def recipe(plan, images, prior):
    with live_sessions.require_images({p for _, p in images}):
        answer = ai_team.ask(
            "maker",
            "Translate the selected original art into bounded controls for an editable Blender "
            "design model. Describe the actual hairline, collar, closures and silhouette. "
            "Hair volume over the skull is in mm (8 typical), part is signed mm, positive to "
            "image right. Use diffuse linear RGB for skin (light warm skin around [.65,.35,.26]). "
            "jaw is lower face narrowing fraction, lift is chin lift in mm, nose is mm reduction "
            "of nose projection, eye is fractional enlargement of the eye opening, brow is mm "
            "elevation. Choose open for a bare forehead, swept for fine wispy bangs and straight "
            "for a full fringe. Choose values to match the art. long means the jacket or "
            "skirt falls past the knee. frogs means looped cord closures, overskirt means a red "
            "outer coat over a pleated skirt. Count visible round centre front coat buttons, "
            "excluding the collar, cuffs and frog closures. neck_jewel indicates collar hardware. "
            "Infer hidden surfaces. Correct each prior "
            "finding and preserve successful aspects. Supply the recipe encoded as JSON text.",
            dict(task=plan.task, schema=Style.model_json_schema(), last_review=prior),
            images,
            ai_team._object(dict(recipe=ai_team.TEXT)),
        )
    style = Style.model_validate_json(answer["recipe"])
    if not all(0.02 <= n <= 0.97 for n in style.skin):
        raise ValueError("Invalid skin color")
    return style.model_dump()


def _sources():
    base = Path(__file__).parent
    return {
        str(p.relative_to(base.parent)): sha256(p)
        for p in [
            Path(__file__),
            *(base / f"_design_{name}.py" for name in ("blender", "costume", "face", "hair")),
            base.parent / "surface/groom_ir.py",
            base.parent / "surface/data/atlas.v1.json",
            base.parent / "master/data/gym-fitness-ladies/master.blend",
        ]
    }


def _blender(directory, action, job):
    require_blender_access()
    path = directory / (action + "-request.json")
    write_once(path, dict(job, operation=action))
    script = Path(__file__).with_name("_design_blender.py")
    with TemporaryDirectory() as tmp, (directory / (action + ".log")).open("x") as log:
        run = subprocess.run(
            [
                studio_job.binary("blender"),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                script,
                "--",
                path,
            ],
            env=dict(
                PATH=tool_path(), HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", BLENDER_USER_CONFIG=tmp
            ),
            cwd=tmp,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=3600,
        )
    if run.returncode:
        raise ValueError(f"Blender {action} failed. Inspect {directory}/{action}.log")
    return read_json(local(directory, action + ".json"))


def evidence(folder, report):
    keys = {group + "-" + angle for group in ("head", "body") for angle in TURNAROUND}
    if keys != report["captures"].keys():
        raise ValueError("Missing head or full-length direction")
    images = {k: local(folder, k + ".png") for k in sorted(keys | {"portrait", "figure"})}
    gateway.validate_artwork(folder, [p.name for p in images.values()])
    for k, p in images.items():
        if k in keys:
            entry = report["captures"][k]
            if (
                entry["projection"] != "ORTHO"
                or entry["yaw"] != TURNAROUND[k.split("-", 1)[1]] % 360
            ):
                raise ValueError("Wrong design projection")
        with Image.open(p) as im:
            if im.format != "PNG" or im.mode != "RGBA":
                raise ValueError("Missing native design image")
    objects = report["objects"]
    fibers = report["fibers"]
    if not {"Anatomy", "Iris.L", "Iris.R", "Anatomy.eye.L", "Anatomy.eye.R"} <= objects.keys():
        raise ValueError("Incomplete editable face")
    required = {f"{lid} lashes.{side}" for lid in ("Upper", "Lower") for side in ("L", "R")}
    if not required <= fibers.keys() or not {"Locks.L.0", "Locks.R.0"} <= fibers.keys():
        raise ValueError("Missing independent lashes or hair")
    missing = sum(not f["tapered"] or not f["strands"] for f in fibers.values())
    proof = verify_program(
        f"""
(defthm reopened-design ((n i64)) (requires (= n {len(keys)}))
 (and (= n 16) (= {len(images)} 18) (>= {len(fibers)} 6)
      (= {missing} 0) (> {objects["Anatomy"]["vertices"]} 0)))
""",
        1,
        subject="reopened original design",
    )
    return images, proof


def _criteria(images):
    return ["identity", "construction", "eyes", "mouth", "hair", "garment", "whole", *images]


def _verdict(review, geometry, images):
    required = set(_criteria(images))
    checks = review["checks"]
    if (
        checks.keys() != required
        or not review["observations"].strip()
        or any(v not in ("pass", "revise") for v in checks.values())
    ):
        raise ValueError("Incomplete independent model review")
    passed = sum(value == "pass" for value in checks.values())
    defects = len(geometry["errors"]) + len(geometry["skipped"])
    clean = int(geometry["pass"] is True)
    accept = clean == 1 and defects == 0 and passed == len(required)
    proof = verify_program(
        f"""
(defthm supervised-model ((n i64)) (requires (= n {len(required)}))
 (and (>= n 25) (= n {len(checks)})
      (= (= 1 {int(accept)}) (and (= 1 {clean}) (= 0 {defects}) (= n {passed})))))
""",
        1,
        subject="independent model review",
    )
    return dict(accepted=accept, lispect=proof)


def _review(plan, targets, images):
    requests = targets + list(images.items())
    criteria = _criteria(images)
    with live_sessions.require_images({p for _, p in requests}):
        return ai_team.ask(
            "reviewer",
            "Independently inspect the same reopened editable character across every view. "
            "Compare against the original front and oblique full and portrait drawings. "
            "Judge identity, depth, occlusion, lash roots and tips, contacts, garment details, "
            "skin, hair clumps, anatomy and appeal. Reject defects with concrete repair findings. "
            "This is design review only. Do not infer fit certification or director approval.",
            dict(task=plan.task, checks=criteria),
            requests,
            ai_team._object(
                dict(
                    checks=ai_team._object(dict.fromkeys(criteria, ai_team.VERDICT)),
                    observations=ai_team.TEXT,
                )
            ),
        )


def reconstruction(plan, targets, work):
    """Commission a source-only redesign in an independent ephemeral session."""
    with live_sessions.require_images({p for _, p in targets}):
        row = ai_team.ask(
            "designer",
            "Design a new proportional construction using only this original art. "
            "Compare a local correction, a rebuild of the head and costume, and an "
            "alternative guide construction. Describe preservation tests, never approval. "
            "Use native pixels on the FULL FRONT figure only. Measure sole_y at the ground, "
            "waist as the width of the fitted torso excluding arms at its narrowest, "
            "hem as the width of the bottom of the jacket excluding arms. Measure part_x "
            "at the hair parting on the dedicated frontal portrait in its native pixels. "
            "Give an independent redesign brief for the maker.",
            dict(task=plan.task),
            targets,
            ai_team._object(
                dict(
                    local=ai_team.TEXT,
                    rebuild=ai_team.TEXT,
                    alternative=ai_team.TEXT,
                    preservation=ai_team.TEXT,
                    brief=ai_team.TEXT,
                    **dict.fromkeys(("sole_y", "waist", "hem", "part_x"), {"type": "integer"}),
                )
            ),
        )
    front, detail = [
        art.Master.model_validate(read_json(local(work, key + ".json"))).portrait.front
        for key in ("master", "detail-master")
    ]
    with Image.open(targets[0][1]) as im:
        w, h = im.size
    if not (
        front.neck_base_y < row["sole_y"] < h
        and 0 < row["waist"] < w
        and 0 < row["hem"] < w
        and detail.face_x[0] <= row["part_x"] <= detail.face_x[1]
    ):
        raise ValueError("Invalid independent construction measurements")
    if not all(
        row[k].strip() for k in ("local", "rebuild", "alternative", "preservation", "brief")
    ):
        raise ValueError("Incomplete independent redesign")
    height = row["sole_y"] - front.top_y
    return dict(
        proposal=row,
        head=(front.chin_y - front.top_y) / height,
        waist=row["waist"] / height,
        hem=row["hem"] / height,
        part=(row["part_x"] - sum(detail.face_x) / 2) / (detail.face_x[1] - detail.face_x[0]),
    )


def _new_geometry(old, new):
    """Only a changed geometry implementation can repair an exhausted reconstruction."""
    return any(
        old.get(k) != new.get(k)
        for k in (
            "production/_design_blender.py",
            "production/_design_costume.py",
            "production/_design_hair.py",
            "production/_design_face.py",
        )
    )


def build(project, plan, result, check):
    work = Path(result["master"]).parent
    proof = fingerprint(supervision.files(work))
    targets = _master(work)
    views = comparison_views(work, targets)
    sources = _sources()
    root = project / "model"
    if root.is_symlink():
        raise ValueError("Linked model history")

    def guard():
        check()
        if _sources() != sources or fingerprint(supervision.files(work)) != proof:
            raise ValueError("Changed authoring sources or selected art")

    previous = None
    with locked(root):
        # The baseline and three repairs exhaust the original method. A single
        # independent reconstruction must use new measurements and distinct roles.
        for trial in range(8):
            redesign = trial == 4
            roles = (["designer"] if redesign else []) + ["maker", "reviewer"]
            guard()
            folder = root / f"r{trial:03}"
            if folder.is_symlink():
                raise ValueError("Linked design revision")
            if folder.exists() and not (folder / "decision.json").exists():
                from uuid import uuid4

                folder.rename(root / ("interrupted-" + uuid4().hex))
            if folder.exists():
                record = read_json(local(folder, "decision.json"))
                receipt = record.pop("sessions")
                live_sessions.verify(plan, receipt, fingerprint(record), roles)
                if (trial >= 4) != ("construction" in record["style"]):
                    raise ValueError("Missing or misplaced independent reconstruction")
                if (
                    record["artwork"] != proof
                    or (record["sources"] != sources and record["verdict"]["accepted"])
                    or supervision.files(folder / "work") != record["files"]
                    or record["prior"] != previous
                ):
                    raise ValueError("Stale design review")
                images, proof_check = evidence(
                    folder / "work", read_json(local(folder / "work", "inspect.json"))
                )
                if proof_check != record["lispect"]:
                    raise ValueError("Changed design proof")
                for index in range(len(targets)):
                    images[f"match_{index}"] = local(folder / "work", f"match-{index}.png")
                    images[f"overlay_{index}"] = local(
                        folder / "work", f"compare-{index}/overlay-50.png"
                    )
            else:
                folder.mkdir()
                stage = folder / "work"
                stage.mkdir()
                with live_sessions.collect() as calls:
                    if redesign:
                        construction = reconstruction(plan, targets, work)
                        style = recipe(plan, targets, dict(independent_design=construction))
                        style["construction"] = construction
                    else:
                        style = recipe(plan, targets, previous)
                        if trial > 4:
                            style["construction"] = previous["style"]["construction"]
                    job = dict(
                        style=style,
                        artwork=proof,
                        angles=TURNAROUND,
                        tools=str(studio_job.tools()),
                        views=views,
                    )
                    guard()
                    _blender(stage, "build", job)
                    source = local(stage, "character.blend")
                    pin = sha256(source)
                    guard()
                    report = _blender(stage, "inspect", job)
                    if sha256(source) != pin:
                        raise ValueError("Changed Blender revision during replay")
                    images, lispect = evidence(stage, report)
                    comparison = compare(stage, targets)
                    for index in range(len(targets)):
                        images[f"match_{index}"] = stage / f"match-{index}.png"
                        images[f"overlay_{index}"] = stage / f"compare-{index}" / "overlay-50.png"
                    files = supervision.files(stage)
                    review = _review(plan, targets, images)
                    guard()
                    if supervision.files(stage) != files:
                        raise ValueError("Changed design during review")
                    record = dict(
                        verdict=_verdict(review, report["geometry"], images),
                        sources=sources,
                        artwork=proof,
                        files=files,
                        lispect=lispect,
                        comparison=comparison,
                        review=review,
                        prior=previous,
                        style=style,
                        geometry=report["geometry"],
                    )
                    live_sessions.check(calls, roles)
                    receipt = live_sessions.seal(plan, fingerprint(record), calls)
                    write_once(folder / "decision.json", dict(**record, sessions=receipt))
            guard()
            review = record["review"]
            geometry = record["geometry"]
            verdict = _verdict(review, geometry, images)
            if verdict != record["verdict"]:
                raise ValueError("Changed design decision")
            passed = verdict["accepted"]
            # The independent design stays blocked on unchanged tools. An
            # implementation repair reuses its signed dimensions and counts as
            # one of at most three new, independently inspected revisions.
            exhausted = trial >= 4 and not _new_geometry(record["sources"], sources)
            if passed or exhausted or trial == 7:
                return dict(
                    result,
                    status="design_reviewed" if passed else "blocked",
                    next="independent_sheet_review" if passed else "independent_redesign",
                    design=str(folder / "work/character.blend"),
                    inspection=str(folder / "decision.json"),
                    design_lispect=record["lispect"],
                    design_accepted=passed,
                )
            # Retain the signed chain and the same attempt count when a rejected
            # authoring tool is repaired. Never transfer a previous acceptance.
            previous = dict(style=record["style"], findings=review, errors=geometry["errors"])
