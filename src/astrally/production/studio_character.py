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
        if spec.scratch and state.board.character_style not in ("photoreal", "non-humanoid"):
            _require_face_references(state.board, lock.parent)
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


def _require_face_references(design, root):
    from .face_edges import ANGLES, _image, reference_coverage, visible_bits

    for actor in design.cast:
        pack = (design.construction or {}).get(actor)
        if not pack or not pack.face_masks or pack.face_masks.keys() != set(ANGLES):
            raise ValueError(f"{actor}: pin all eight face references before reconstruction")
        for direction in ANGLES:
            mask = pack.face_masks[direction]
            bits = _image(root, mask.mask.model_dump(), True)
            reference_coverage(direction, mask.model_dump(), visible_bits(bits))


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


PANEL_LAW = """
(defun panel-score ((pixels i64) (visual i64)) i64
  (if (and (= pixels 0) (= visual 1)) 1000000 0))
(defthm reject-unfinished-panel ((pixels i64) (visual i64))
  (requires (or (not (= pixels 0)) (not (= visual 1))))
  (= (panel-score pixels visual) 0))
"""


def _panel_difference(folder, name, view, capture, panel):
    from PIL import Image

    from .gates import local
    from .overlay import _still

    review = folder / "work/scene.blend.fit"
    reference = local(folder.parent / "board/work", view.reference)
    reopened = local(folder / "captures", name)
    if (
        sha256(reference) != capture["reference"]
        or sha256(reopened) != capture["capture"]
        or sha256(local(review, name + ".png")) != capture["capture"]
        or panel["capture_sha256"] != capture["capture"]
    ):
        raise ValueError(f"{name}: character fit and reopened capture differ")
    art, cg = _still(reference), _still(reopened)
    mask, count = fit._difference(art, cg)
    bounds = list(mask.getbbox()) if count else None
    if count != panel["different_pixels"] or bounds != panel["bounds"]:
        raise ValueError(f"{name}: stale character difference")
    for file, expected in (("difference.png", mask), ("overlay-50.png", fit.half_overlay(art, cg))):
        with Image.open(local(review / "review" / name, file), formats=("PNG",)) as actual:
            if (
                actual.size != expected.size
                or actual.mode != expected.mode
                or actual.tobytes() != expected.tobytes()
            ):
                raise ValueError(f"{name}: changed {file}")
    return dict(different_pixels=count, bounds=bounds)


def prove_panels(plan, folder, captures, inspection):
    """Rebuild the panel facts from the registered captures, including on history replay."""
    from astrally.direct.event_proof import conjunction
    from astrally.scripts.cel_law import verify_program

    from .gates import local

    work = folder / "work"
    report = read_json(local(work, "scene.blend.fit/review/fit.json"))
    studio = read_json(local(work, "studio.json"))
    lock = read_json(plan.studio.artwork.check())
    names = plan.studio.timeline.keys()
    if (
        not names
        or not inspection.panels
        or inspection.panels.keys() != names
        or captures.keys() != names
        or report["panels"].keys() != names
        or plan.views.keys() != names
    ):
        raise ValueError("Incomplete character panel coverage")
    if (
        report["board_sha256"] != lock["digest"]
        or report["source_sha256"] != sha256(local(work, "scene.blend"))
        or report["source_sha256"] != studio["scene_sha256"]
        or fingerprint(report) != studio["character"]["fit_sha256"]
    ):
        raise ValueError("Stale character fit evidence")
    required = ["initial_fit"]
    if lock["board"].get("quality"):
        required.append("quality")
    if lock["board"].get("character_style") not in ("photoreal", "non-humanoid"):
        required.append("face_edges")
    scores = inspection.measurements
    panels = {}
    claims = []
    exact = []
    for name in sorted(names):
        view = plan.views[name]
        if captures[name]["reference"] != plan.references[view.reference]:
            raise ValueError(f"{name}: changed character target")
        panel = _panel_difference(folder, name, view, captures[name], report["panels"][name])
        panels[name] = panel
        count = panel["different_pixels"]
        visual = int(inspection.panels[name].verdict == "pass")
        score = scores["panel." + name]
        claims.append(f"(= (panel-score {count} {visual}) {score})")
        exact.append(f"(= {count} 0)")
    gates = [f"(= {int(report[k]['passed'] is True)} 1)" for k in required]
    claims.append(f"(= {int(report['exact'] is True)} (if {conjunction(exact)} 1 0))")
    claims.append(f"(= {scores['character_fit']} (if {conjunction(exact + gates)} 1000000 0))")
    proof = verify_program(
        PANEL_LAW
        + f"""
(defthm measured-character ((n i64)) (requires (= n {len(names)}))
  (and (> n 0) (= n {len(panels)}) (= n {len(inspection.panels)}) {conjunction(claims)}))
""",
        2,
        subject="reopened character panels",
    )
    failed = [name for name in panels if scores["panel." + name] != 1000000]
    return dict(panels=panels, failed=failed, lispect=proof)


def copy_comparison(root, trial, previous):
    """Only diagnostic pixels cross into the repair session. Never supply a rejected base."""
    from .gates import local

    folder = root / previous["id"]
    for name, capture in previous["captures"].items():
        target = trial / "comparison" / name
        target.mkdir(parents=True)
        paths = {"reopened": ("captures/" + name, capture["capture"])}
        for kind in ("overlay-50", "difference"):
            key = f"scene.blend.fit/review/{name}/{kind}.png"
            paths[kind] = ("work/" + key, previous["files"][key])
        for label, (path, pin) in paths.items():
            out = target / (label + ".png")
            shutil.copyfile(local(folder, path), out)
            if sha256(out) != pin:
                raise ValueError(f"{name}: changed repair comparison")


def repair_feedback(packet, folder, images):
    feedback = {
        key: packet[key]
        for key in ("strategy", "issues", "diagnosis", "findings", "repair", "regressions")
        if key in packet
    }
    if "repair" in feedback:
        for name in packet["views"]:
            for kind in ("reopened", "overlay-50", "difference"):
                image = folder / "comparison" / name / (kind + ".png")
                images.append((f"Previous trial for diagnosis only: {name} {kind}", image))
    return feedback


def required_images(worker, folder, packet):
    """Derive coverage separately from the adapter that assembles the Codex command."""
    stage = packet.get("stage") or packet["payload"]["kind"]
    if worker.spec.kind != "character" or stage == "quality_board":
        return None
    expected = set()
    for name in worker.spec.timeline:
        view = packet["views"][name]
        ref = view if worker.role == "reviewer" else view["reference"]
        expected.add(folder / "references" / ref)
        if worker.role in ("inspector", "reviewer"):
            expected.add(folder / "captures" / name)
            review = folder / "work/scene.blend.fit/review" / name
            expected.update([review / "difference.png", review / "overlay-50.png"])
        elif worker.role == "maker" and "repair" in packet:
            comparison = folder / "comparison" / name
            for kind in ("reopened", "difference", "overlay-50"):
                expected.add(comparison / (kind + ".png"))
    return expected
