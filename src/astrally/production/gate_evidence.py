"""Production evidence is measured from the pinned inputs, never from a pass flag."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image

from astrally.blender_bridge.runner import run_blender_script
from astrally.movie.diagnostics import diagnose
from astrally.movie.project import fingerprint, read_json, sha256

from . import art, board, fit
from .gates import VERDICTS, Evidence, Intent, Trust

RESOURCES = {
    "body": ["body/forge.py", "body/presets.py", "master/data/*/master.blend"],
    "hands": ["hand/geometry.py", "scripts/humanoit_hands.py", "hand/proof.py"],
    "rigs": ["rigs/weights.py", "rigs/verify.py", "rigs/spring_bones.py"],
    "contact": ["rigs/gait_audit.py", "surface/fiber_contact.py", "costume/threadfit.py"],
    "hair": ["hair/mesh.py", "hair/data/*/*/*.blend", "surface/hair_cloth.py"],
    "eyes": ["eyes/data/templates.v1.json", "eyes/retarget.py", "eyes/blender.py"],
    "face": ["face/expressions.py", "face/templates/data/*.blend"],
    "costume": ["costume/craft.py", "clothing/mesh.py", "surface/hair_cloth_blender.py"],
    "materials": ["materials/*.py", "production/appearance.py"],
    "lighting": ["production/shot_lighting.py", "production/lighting_review.py"],
}
NOTES = {
    2: {"reuse"},
    3: {"alternatives"},
    4: {"composition", "lighting", "color", "materials"},
    5: {"registration"},
    6: {"editability", "reference_comparison"},
    7: {"surface_detail"},
    8: {"deformation"},
    9: {"contact", "weight_transfer", "secondary_motion"},
    10: {"camera", "lens", "lighting", "parallax"},
    11: {"visual", "playback"},
    12: {"render", "technical_integrity"},
    13: {"director", "visual", "playback"},
}


def discover(root: Path) -> dict:
    package = Path(__file__).resolve().parents[1]
    result = {}
    for kind, patterns in RESOURCES.items():
        for pattern in patterns:
            for path in sorted(package.glob(pattern)):
                if path.name != "__init__.py":
                    result[f"{kind}/{path.relative_to(package)}"] = sha256(path)
    # Include unregistered prototypes as well as the studio's reusable character library.
    for folder in (
        root / "assets",
        root / "prototypes",
        root / "characters",
        Path.home() / ".local/share/astrally/characters",
    ):
        if folder.is_symlink():
            raise ValueError("Expected a local production library")
        if folder.exists():
            for path in sorted(folder.rglob("*")):
                if path.is_symlink():
                    raise ValueError(f"Linked production resource: {path}")
                if path.is_file():
                    scope = "project" if folder.parent == root else "studio"
                    result[f"{scope}/{folder.name}/{path.relative_to(folder)}"] = sha256(path)
    return result


def _still(path: Path, seen: set) -> None:
    with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as image:
        if getattr(image, "n_frames", 1) != 1 or image.width * image.height > 24_000_000:
            raise ValueError("Expected a single production still")
        pixels = image.convert("RGBA").convert("RGBa")
        if not pixels.getbbox() or all(a == b for a, b in pixels.getextrema()):
            raise ValueError(f"Blank artwork: {path.name}")
        key = (pixels.size, hashlib.sha256(pixels.tobytes()).digest())
        if key in seen:
            raise ValueError(f"Repeated visible artwork: {path.name}")
        seen.add(key)


def _design(plan: Intent, trust: Trust, paths: dict[str, Path]) -> None:
    seen: set = set()
    if not plan.cast:
        for name in ("concept_a", "concept_b"):
            _still(paths[name], seen)
    for name in plan.cast:
        path = paths[name]
        master = art.Master.model_validate(read_json(path))
        master.check(path.parent)
        if (master.actor, master.creator, master.director) != (
            name,
            trust.roles["artist"].name,
            trust.roles["art_director"].name,
        ):
            raise ValueError(f"{name}: wrong master or unsigned design identities")
        for image in master.images():
            _still(image.resolve(path.parent), seen)


def _board(plan: Intent, trust: Trust, files: dict[int, dict[str, Path]]) -> board.Lock:
    path = files[5]["board"]
    state = board.checked(path)
    design = state.board
    board.require_character_art(design)
    if (
        not isinstance(design, board.TurnaroundBoard)
        or design.cast.keys() != plan.cast.keys()
        or design.request != plan.request.strip()
    ):
        raise ValueError("Expected the exact director request and complete cast on a v3 board")
    if plan.cast and plan.method == "3d" and not design.quality:
        raise ValueError("Missing character quality plan")
    seen: set = set()
    for panel in design.panels:
        _still(panel.image.resolve(path.parent), seen)
    for role in ("shot", "lighting", "environment"):
        if not any(
            p.role == role and p.image.sha256 == sha256(files[4][role]) for p in design.panels
        ):
            raise ValueError(f"Approved {role} missing from locked board")
    for actor in plan.cast:
        if not design.character_art:
            raise ValueError("Missing reviewed character sheets")
        sheet_path = design.character_art[actor].resolve(path.parent)
        sheet = art.Sheet.model_validate(read_json(sheet_path))
        if (
            sheet.master.sha256 != sha256(files[3][actor])
            or sheet.reviewer != trust.roles["visual"].name
        ):
            raise ValueError("Unapproved character master or visual reviewer")
        costume = sha256(files[4][f"{actor}.costume"])
        if not any(p.role == "costume" and p.image.sha256 == costume for p in design.panels):
            raise ValueError(f"{actor}: approved costume missing from board")
    return state


def _layers(path: Path) -> dict:
    try:
        with ZipFile(path) as archive:
            tree = ElementTree.fromstring(archive.read("stack.xml"))
            layers = {node.attrib["src"] for node in tree.iter("layer")}
            if len(layers) < 2 or archive.read("mimetype") != b"image/openraster":
                raise ValueError("Expected an editable layered OpenRaster source")
            for name in layers:
                with archive.open(name) as f, Image.open(f, formats=["PNG"]) as image:
                    image.load()
    except (BadZipFile, ElementTree.ParseError, KeyError) as exc:
        raise ValueError("Invalid editable OpenRaster source") from exc
    return dict(layers=len(layers))


def face_inputs(root, actor, phase):
    from .gates import local

    def document(number):
        return read_json(local(root, f"faces/{actor}/{number:02}.json"))

    geometry = document(1)["geometry"]
    if phase >= 3:
        geometry["skin_material"] = document(3)["skin_material"]
    if phase >= 6:
        geometry["controls"] = document(6)["controls"]
    return geometry


def inspect_scene(
    scene: Path, plan: Intent, stage: int, contacts: dict | None = None, *, face_landmarks=None
) -> dict:
    if scene.suffix.lower() != ".blend":
        raise ValueError("Production 3D requires a saved Blender scene")
    with TemporaryDirectory() as tmp:
        request = Path(tmp) / "request.json"
        out = Path(tmp) / "report.json"
        request.write_text(
            json.dumps(
                dict(
                    intent=plan.model_dump(),
                    stage=stage,
                    contacts=contacts,
                    face_landmarks=face_landmarks or {},
                )
            )
        )
        result = run_blender_script(
            Path(__file__).with_name("gate_blender.py"),
            [str(request), str(out)],
            blender_args=["--factory-startup", "--disable-autoexec", str(scene.resolve())],
        )
        if not result.success or not out.is_file():
            raise ValueError(
                f"Blender production audit failed: {(result.stdout + result.stderr)[-1400:]}"
            )
        return read_json(out)


def _media(path: Path, plan: Intent, *, final: bool) -> dict:
    report = diagnose(path)
    audio = report["audio"]
    tolerance = 1 / plan.fps
    if (
        report["decoded_frames"] != plan.frames
        or report["fps"] != str(plan.fps)
        or report["audio_streams"] != 1
        or audio["timestamp_discontinuities"]
        or abs(audio["start_offset_s"]) > tolerance
        or abs(audio["end_offset_s"]) > tolerance
        or (final and (report["width"], report["height"]) != (plan.width, plan.height))
    ):
        raise ValueError("Decoded picture, cadence or sound differs from the director's clock")
    return dict(sha256=report["sha256"], frames=report["decoded_frames"], flags=report["flags"])


def _rendered_picture(plan: Intent, files: dict[int, dict[str, Path]]) -> str:
    """Resolve the actual engine output for the stage 10 scene, not a user-supplied clip."""
    from astrally.direct import shot
    from astrally.harness import runner
    from astrally.harness.comparison import compare

    assets = files[10]
    render = assets.get("render_recipe", assets["recipe"])
    raw = read_json(render)
    source_hash = sha256(assets["source"])
    receipt = files[12]["render_receipt"]
    if receipt.name != "receipt.json":
        raise ValueError("Expected original engine receipt.json")
    if raw.get("version") == "astrally.world/1":
        result = runner.execute(render, receipt.parent.parent, False, assets["go"], verify=True)
        picture = Path(result["cut"])
        if (
            picture.parent != receipt.parent
            or sha256(Path(result["editable_scene"])) != source_hash
            or raw["board"]["sha256"] != sha256(files[5]["board"])
        ):
            raise ValueError("World render differs from the approved scene or board")
    else:
        recipe, report = shot.verify(receipt.parent)
        if (
            not isinstance(recipe.source, shot.Blend)
            or recipe.source.scene.sha256 != source_hash
            or read_json(receipt.parent / "job.json")["sha256"] != sha256(render)
            or len(recipe.yaw) != plan.frames
            or recipe.fps != plan.fps
            or (recipe.width, recipe.height) != (plan.width, plan.height)
        ):
            raise ValueError("Render does not match the approved Blender scene and clock")
        picture = receipt.parent / "movie.mp4"
        if sha256(picture) != report["files"]["movie.mp4"]:
            raise ValueError("Changed render during verification")
    with TemporaryDirectory() as temp:
        comparison = compare(picture, files[12]["cut"], Path(temp), "render")
    return str(comparison["original_sha256"])


def _notes(stage: int, evidence: Evidence, plan: Intent) -> None:
    expected = NOTES[stage].copy()
    if stage in (6, 7):
        expected.update(f"model.{name}" for name in plan.model_bindings)
    if stage == 7:
        for actor, spec in plan.cast.items():
            parts = ["hair", "eyes", "face", "clothing", "accessories"]
            if spec.hands:
                parts.append("hands")
            expected.update(f"{actor}.{part}" for part in parts)
    if stage == 8 and plan.method == "3d" and plan.cast:
        expected.update({"skeleton", "facial_controls"})
    if stage in (11, 13):
        categories = VERDICTS if plan.cast else VERDICTS - {"anatomy", "character_fidelity"}
        if not evidence.verdicts or evidence.verdicts.keys() != categories:
            raise ValueError("Require separate passing technical and artistic verdicts")
        expected.update(categories)
        expected.update("requirement." + name for name in plan.requirements)
    notes = evidence.observations
    if missing := expected - notes.keys():
        raise ValueError(f"Missing production observations: {sorted(missing)}")
    for value in notes.values():
        if value.casefold().strip(".! ") in {"ok", "approved", "pass", "none", "pending", "n/a"}:
            raise ValueError("Record observations, not approval labels")
    if stage in (4, 5, 11, 13) and evidence.art_approved is not True:
        raise ValueError("Independent art_approved must be true")


def validate(
    root: Path,
    plan: Intent,
    trust: Trust,
    stage: int,
    evidence: Evidence,
    files: dict[int, dict[str, Path]],
) -> dict:
    if evidence.art_approved is False:
        raise ValueError("art_approved is false")
    _notes(stage, evidence, plan)
    paths = files[stage]
    if stage == 2:
        inventory = discover(root)
        if not evidence.decisions or evidence.decisions.keys() != inventory.keys():
            raise ValueError("Select or reject every discovered resource with a reason")
        return dict(inventory_sha256=fingerprint(inventory), resources=len(inventory))
    if stage == 3:
        _design(plan, trust, paths)
    elif stage == 4:
        seen: set = set()
        for key in ("shot", "environment", "lighting", "palette", "materials"):
            _still(paths[key], seen)
        for actor, spec in plan.cast.items():
            _still(paths[f"{actor}.costume"], seen)
            if spec.hands:
                _still(paths[f"{actor}.hands"], seen)
                _still(paths[f"{actor}.fingers"], seen)
    elif stage == 5:
        state = _board(plan, trust, files)
        if plan.cast and plan.method == "3d":
            from .preflight import preflight

            with TemporaryDirectory() as tmp:
                result = preflight(paths["board"], paths.get("cameras"), Path(tmp) / "review")
            if result["conflicts"] or result["unmeasured"]:
                raise ValueError("Resolve all opposing reference pairs before production")
        return dict(board_sha256=state.digest)
    elif stage in range(6, 11):
        source = paths["source"]
        first_frame = None
        if stage == 10:
            read_json(paths["recipe"])
            if plan.method == "3d":
                recipe = read_json(paths.get("render_recipe", paths["recipe"]))
                if recipe.get("version") == "astrally.world/1":
                    if (
                        recipe["board"]["sha256"] != sha256(files[5]["board"])
                        or read_json(paths["go"])["user"] != trust.roles["director"].name
                    ):
                        raise ValueError("World board or director differs from production")
                else:
                    from astrally.direct.shot import Blend, Recipe

                    shot = Recipe.model_validate(recipe)
                    shot.inputs(paths.get("render_recipe", paths["recipe"]).parent)
                    if (
                        shot.reference.sha256 != sha256(files[4]["shot"])
                        or len(shot.yaw) != plan.frames
                        or shot.fps != plan.fps
                        or (shot.width, shot.height) != (plan.width, plan.height)
                    ):
                        raise ValueError("Render reference or clock differs from intent")
                    if not isinstance(shot.source, Blend) or shot.source.scene.sha256 != sha256(
                        source
                    ):
                        raise ValueError("Expected the inspected scene in the render recipe")
                    first_frame = shot.source.first_frame
        if plan.method == "2d":
            proof = _layers(source)
            if plan.requires_cels and stage >= 8:
                from .cel_evidence import audit_edit, inventory

                artwork = inventory(files[8])
                proof["cel_inventory"] = sorted(artwork)
                if stage >= 9:
                    proof["cel_shots"] = audit_edit(plan, paths, artwork)
            return proof
        contacts = {}
        if stage >= 9 and plan.cast:
            contacts = read_json(paths["contacts"])
            if contacts.keys() != plan.cast.keys() or any(
                not isinstance(rows, list) or len(rows) != plan.frames for rows in contacts.values()
            ):
                raise ValueError("Contact witnesses must cover every actor and frame")
        from astrally.face.workflow_policy import GROUPS

        landmarks = {
            actor: face_inputs(root, actor, GROUPS[stage][-1])
            for actor, spec in plan.cast.items()
            if spec.face
        }
        proof = inspect_scene(source, plan, stage, contacts, face_landmarks=landmarks)
        if first_frame is not None and first_frame != proof["first_frame"]:
            raise ValueError("Render frame range differs from assessed scene")
        if plan.cast and stage in (6, 8, 10):
            lock = files[5]["board"]
            proof.update(fit.require_fit(board.checked(lock), lock.parent, source))
        return proof
    elif stage in (11, 12):
        key = "cut" if stage == 12 else "preview"
        if stage == 12 and (plan.requires_cels or "master" in paths or "package" in paths):
            from astrally.finish.delivery import approved_master, verify_candidate

            master, package = paths["master"], paths["package"]
            if master.name != "report.json" or package.name != "report.json":
                raise ValueError("Use the original master and candidate reports")
            approved_master(master.parent, {k: sha256(v) for k, v in files[10].items()})
            outputs = verify_candidate(master.parent, package.parent)["profiles"]
            if sha256(paths[key]) not in {o["sha256"] for o in outputs.values()}:
                raise ValueError("Cut does not belong to the verified master")
        proof = _media(paths[key], plan, final=stage == 12)
        if stage == 12 and plan.requires_cels:
            from astrally.finish.cel_guard import check_delivery

            take = paths["master"].parent
            proof["cel_shots"] = check_delivery(
                take, read_json(take / "source.json"), read_json(paths["master"])
            )
        if stage == 12 and plan.method == "3d":
            proof["render_sha256"] = _rendered_picture(plan, files)
        for index, flag in enumerate(proof["flags"]):
            if f"flag.{index}" not in evidence.observations:
                raise ValueError(f"Review flag.{index} on {key}: {flag}")
        return proof
    elif stage == 13:
        if sha256(paths["cut"]) != sha256(files[12]["cut"]):
            raise ValueError("Final approval must cover the exact rendered cut")
        if "playback_review" in paths:
            from astrally.movie.release import Review

            review = Review.model_validate(read_json(paths["playback_review"]))
            if (
                review.cut_sha256 != sha256(paths["cut"])
                or review.decision != "APPROVE"
                or review.reviewer != trust.roles["playback"].name
                or review.unreviewed_requirements
                or any(f.status == "open" for s in review.shots for f in s.findings)
            ):
                raise ValueError("Pending or mismatched playback review")
            return dict(playback_review=fingerprint(review.model_dump()))
    return {}
