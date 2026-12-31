"""Character-only preflight, pinned camera checks and full reopened board fit."""

import asyncio
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.creation_mcp import call, server
from astrally.movie.project import fingerprint, read_json, sha256

from . import art, fit, preflight, studio_job
from .board import write_once
from .portrait_guard import check_source


async def _connect(root, profile):
    tools = {"astrally_face_inventory", "astrally_face_workflow"}
    args = ["-I", "-m", "astrally.cli", "mcp", "--root", str(root)]
    async with server("astrally", sys.executable, args, tools) as (client, version):
        inventory = json.loads((await call(client, "astrally_face_inventory")).content[0].text)
        live = json.loads(
            (await call(client, "astrally_face_workflow", timeout=300, humanoit=profile))
            .content[0]
            .text
        )
    if (
        inventory["connected"] is not True
        or inventory["preflight"]["result"]["ok"] is not True
        or live["profile"] != profile
        or live["connected"] is not True
        or live["inventory"] != inventory["inventory"]
        or not live["humanoit"]
        or live["fit_proof"]["result"]["ok"] is not True
    ):
        raise ValueError("Character MCP, Humanoit or Lispect preflight failed")
    return dict(version=version, inventory=inventory, humanoit=live)


def prepare(spec, history):
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        evidence = asyncio.run(_connect(root, spec.humanoit))
        lock = spec.artwork.check()
        state = studio_job.character_board(lock)
        if spec.scene:
            evidence["separation"] = check_source(state.board, lock.parent, spec.scene.sha256)
        result = preflight.preflight(lock, None, root / "review")
        if result["conflicts"] or result["unmeasured"]:
            raise ValueError("Resolve every opposing character view before production")
        evidence["opposing_pairs"] = result["pairs"]
        if spec.scratch:
            from .studio_forge import reconstruct_board

            evidence["reconstruction"] = reconstruct_board(spec, history / "reconstruction")
        if spec.kind == "film":
            evidence["fit"] = fit.require_fit(state, lock.parent, spec.scene.check())
        return evidence


def cameras(spec):
    lock = spec.artwork.check()
    design = studio_job.character_board(lock).board
    result = {}
    for actor, sheets in design.cast.items():
        path = design.character_art[actor].resolve(lock.parent)
        sheet = art.Sheet.model_validate(read_json(path))
        for name, view in sheet.views.items():
            result[getattr(sheets, name)] = dict(
                azimuth=view.azimuth, target=view.target, scale=view.scale
            )
    return result


def observations(source, dest, revision):
    from .quality import Observations

    path = source.with_name(source.name + ".fit")
    doc = path / "observations.json"
    if path.is_symlink() or doc.is_symlink() or not doc.is_file():
        raise ValueError("The locked quality plan requires matching production observations")
    evidence = Observations.model_validate(read_json(doc))
    if evidence.source_sha256 != revision:
        raise ValueError("Quality observations refer to a different scene")
    for panel in evidence.panels.values():
        for item in (panel.silhouette, panel.body, panel.costume):
            if item:
                src = item.resolve(path)
                dst = dest / item.file
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists() and sha256(dst) != item.sha256:
                    raise ValueError("Conflicting mask and scene capture")
                if not dst.exists():
                    shutil.copyfile(src, dst)
    shutil.copyfile(doc, dest / doc.name)


def _registration(state, root, scene, dest):
    from PIL import Image

    from . import face_replay
    from .board import TURNAROUND

    design = state.board
    (actor,) = design.cast
    masks = design.construction[actor].face_masks
    if not masks:
        raise ValueError("Missing independent face masks")
    sheet = art.Sheet.model_validate(read_json(design.character_art[actor].resolve(root)))
    folder = dest / "faces" / actor
    folder.mkdir(parents=True)

    def copy(path, name):
        target = folder / name
        shutil.copyfile(path, target)
        return dict(file=name, sha256=sha256(target))

    parts = read_json(scene.parent / "recipe.json")["design"][actor]
    labels = {actor: "other"}
    for item in parts["garments"] + parts["components"]:
        labels[actor + "." + item["name"]] = item.get("role", "other")
    panels = {p.id: p.image for p in design.panels}
    views = {}
    for direction, azimuth in TURNAROUND.items():
        ref = masks[direction]
        panel = panels[getattr(design.cast[actor], direction)].resolve(root)
        with Image.open(panel) as image:
            w, h = image.size
        mask = copy(ref.mask.resolve(root), direction + ".mask.png")
        pin = copy(panel, direction + panel.suffix)
        if pin["sha256"] != ref.panel_sha256 or mask["sha256"] != ref.mask.sha256:
            raise ValueError("Changed independent face reference")
        views[direction] = dict(
            panel=pin,
            crop=ref.crop,
            reference_parts=dict(**mask, image_sha256=ref.panel_sha256),
            camera=dict(
                yaw=azimuth,
                pitch=0,
                roll=0,
                x=w / 2,
                y=h / 2,
                pixels_per_mm=max(w, h) / sheet.views[direction].scale / 1000,
                samples_per_pixel=1,
            ),
            hidden=ref.hidden,
            origin=ref.origin,
            reviewed=ref.reviewed,
        )
    path = folder / "registration.json"
    record = face_replay.Registration(
        version="astrally.face-registration/1",
        source=copy(scene, "scene.blend"),
        actor=actor,
        artwork_sha256=state.digest,
        frame=1,
        center=sheet.views["front"].target,
        basis=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        objects=labels,
        projection="board",
        lines="geometry",
        views=views,
    )
    write_once(path, record.model_dump(exclude_none=True))
    return path


def measure(spec, scene, frames):
    from . import face_replay

    lock = spec.artwork.check()
    state = studio_job.character_board(lock)
    scene = scene.resolve()
    dest = scene.with_name(scene.name + ".fit")
    dest.mkdir()
    if spec.scratch and state.board.character_style not in ("photoreal", "non-humanoid"):
        path = _registration(state, lock.parent, scene, dest)
        token = face_replay._gateway_registration.set((path, sha256(path)))
        try:
            face_replay.capture(path)
            return _fit(spec, scene, frames, state, lock, dest)
        finally:
            face_replay._gateway_registration.reset(token)
    return _fit(spec, scene, frames, state, lock, dest)


def _fit(spec, scene, frames, state, lock, dest):
    from .supervision import files

    for view in spec.timeline:
        shutil.copyfile(frames / (view + ".png"), dest / (view + ".png"))
    if spec.scene and state.board.character_style not in ("photoreal", "non-humanoid"):
        source = spec.scene.check()
        faces = source.with_name(source.name + ".fit") / "faces"
        if sha256(scene) != spec.scene.sha256 or not faces.is_dir():
            raise ValueError(
                "Anime candidate needs registered face-edge masks for this exact scene"
            )
        pins = files(faces)
        shutil.copytree(faces, dest / "faces")
        if files(dest / "faces") != pins:
            raise ValueError("Changed character edge evidence")
    if state.board.quality:
        if not spec.scene:
            raise ValueError("Independent quality observations are required for this new mesh")
        observations(spec.scene.check(), dest, sha256(scene))
    report = fit.measure(lock, scene, device="cpu")
    accepted = fit.passed(report) and report["initial_fit"]["passed"]
    if accepted:
        fit.require_fit(state, lock.parent, scene)
    result = dict(
        passed=accepted,
        initial=report["initial_fit"],
        exact=report["exact"],
        fit_sha256=fingerprint(report),
    )
    write_once(dest / "character.json", result)
    return result
