"""Registered original master proposals. A design review cannot open the sculpt gate."""

import asyncio
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import fingerprint, read_json, sha256

from . import ai_team, art, character_standard, gateway, live_sessions, studio_character
from .board import write_once
from .gates import local
from .portrait_guard import NeutralPortrait, portrait_checks, prove

PAIRS = ("a_front", "a_three_quarter", "b_front", "b_three_quarter")
CRITERIA = ("identity", "face_and_expression", "silhouette_and_costume", "line_and_color")
NEUTRAL = (
    "For 3D construction keep the head upright and the lips gently closed at rest. "
    "Keep both mouth corners level with the middle of the lip seam in front and "
    "three-quarter views. No raised corner on either side, smile, smirk or frown. "
    "Keep expressive mouths on separate expression sheets. "
)
CHECK_MOUTH = (
    "Inspect the actual lip seam at native size in each view. Reject a candidate if "
    "either corner rises, both rise, the lips part or the landmarks are unclear. "
    "Preserve supplied originals unchanged and flag conflicts. "
)


def _draw(plan, inputs, work):
    refs = (
        [(name, local(inputs, v.reference)) for name, v in plan.views.items()]
        if plan.references
        else []
    )
    images = {}
    for name in PAIRS:
        option, angle = name.split("_", 1)
        if option == "a" and plan.references and angle in plan.views:
            src = local(inputs, plan.views[angle].reference)
            path = work / (name + src.suffix)
            shutil.copyfile(src, path)
        else:
            path = work / (name + ".png")
            guides = list(refs)
            if option == "b":
                guides.append(("Alternative A to distinguish from", images["a_front"]))
            if angle != "front":
                guides.append(("Same candidate in front view", images[option + "_front"]))
            ai_team.ask(
                "designer",
                "Draw one original professional, fully clothed full-body character illustration. "
                "Use the requested angle, plain background and consistent neutral pose and scale. "
                "Show the crown, face, neck, both shoulders, hands and feet clearly. No text, "
                "grids, proxy geometry, collages or diagrams. Preserve all supplied constraints. "
                "For B vary silhouette, gesture, hair masses and garment construction within "
                "those constraints. A recolor is insufficient. No turnaround yet. " + NEUTRAL,
                dict(
                    task=plan.task,
                    candidate=option,
                    angle=angle,
                    standard=character_standard.profiles(),
                    guides=character_standard.handoff(),
                ),
                guides,
                ai_team._object(dict(description=ai_team.TEXT)),
                illustration=path,
            )
        images[name] = path
    gateway.validate_artwork(work, [p.name for p in images.values()])
    return images, refs


def _judge(plan, work, images, refs):
    data = dict(task=plan.task, views=list(images))
    verdict = ai_team.ask(
        "art_director",
        "Compare two anonymous front and three-quarter pairs. Reject both for generic design, "
        "minor variants, anatomy or angle drift, missing visual detail, poor appeal or violation "
        "of the supplied originals. If front or three_quarter is supplied it must stay selected. "
        "Give concrete critiques and preservation reasons. For the chosen design return portrait "
        "as JSON text with native pixel landmarks according to portrait_schema, or reject. "
        "Measure mouth as three [x,y] points from the upper left in this order: image-left "
        "corner, lip seam center, image-right corner. Never round to a common height. "
        + NEUTRAL
        + CHECK_MOUTH,
        dict(**data, portrait_schema=NeutralPortrait.model_json_schema()),
        refs + list(images.items()),
        ai_team._object(
            dict(
                selected={"type": "string", "enum": ["a", "b", "reject"]},
                a=ai_team.TEXT,
                b=ai_team.TEXT,
                portrait=ai_team.TEXT,
                **dict.fromkeys(CRITERIA, ai_team.TEXT),
            )
        ),
    )
    write_once(work / "direction.json", verdict)
    if verdict["selected"] == "reject" or (
        any(k in ("front", "three_quarter") for k, _ in refs) and verdict["selected"] != "a"
    ):
        return False
    qa = ai_team.ask(
        "reviewer",
        "Independently assess both design pairs. Reject superficial variations, missing angles, "
        "cropped anatomy, generic designs, mismatched identity or poor face and garment detail. "
        "Judge each candidate against supplied originals at native resolution. Explain defects. "
        "Report neutral mouth pass or revise separately for every view. " + NEUTRAL + CHECK_MOUTH,
        data,
        refs + list(images.items()),
        ai_team._object(
            dict(
                a=ai_team.VERDICT,
                b=ai_team.VERDICT,
                observations=ai_team.TEXT,
                neutral_mouth=ai_team._object(dict.fromkeys(PAIRS, ai_team.VERDICT)),
            )
        ),
    )
    write_once(work / "qa.json", qa)
    if qa[verdict["selected"]] != "pass" or not qa["observations"].strip():
        return False
    if any(
        qa["neutral_mouth"][k] != "pass" for k in PAIRS if k.startswith(verdict["selected"] + "_")
    ):
        return False

    try:
        portrait = NeutralPortrait.model_validate_json(verdict["portrait"])
    except ValueError:
        return False

    def asset(name):
        path = images[name]
        return dict(file=path.name, sha256=sha256(path))

    master = art.Master(
        version="astrally.character-master/1",
        actor="lead",
        creator="Astrally native image designer",
        director="Independent Codex art direction",
        candidates={
            k: dict(
                front=asset(k + "_front"),
                three_quarter=asset(k + "_three_quarter"),
                critique=verdict[k],
            )
            for k in ("a", "b")
        },
        selected=verdict["selected"],
        decision="accept",
        portrait=portrait,
        **{k: verdict[k] for k in CRITERIA},
    )
    try:
        proof = prove(master, portrait_checks(master, work))
    except ValueError as exc:
        write_once(work / "portrait-rejection.json", dict(reason=str(exc)))
        return False
    write_once(work / "portrait-proof.json", proof)
    write_once(work / "master.json", master.model_dump())
    return True


def prepare(root, inputs, plan, binding, review, check):
    from .supervision import files

    dest = root / "master"
    if dest.is_symlink():
        raise ValueError("Linked master evidence")
    if not dest.exists():
        check()
        with TemporaryDirectory(dir=root) as tmp, live_sessions.collect() as calls:
            stage = Path(tmp) / "proposal"
            work = stage / "work"
            work.mkdir(parents=True)
            # The inventory server reads only its installed library, never the protected project.
            with TemporaryDirectory() as inventory:
                connection = asyncio.run(
                    studio_character._connect(Path(inventory).resolve(), plan.studio.humanoit)
                )
            write_once(work / "preflight.json", connection)
            images, refs = _draw(plan, inputs, work)
            review.require_inputs(work, files(work))
            accepted = _judge(plan, work, images, refs)
            check()
            evidence = fingerprint([binding, files(work), accepted])
            write_once(
                stage / "receipt.json",
                dict(accepted=accepted, sessions=live_sessions.seal(plan, evidence, calls)),
            )
            stage.rename(dest)
    work = dest / "work"
    receipt = read_json(local(dest, "receipt.json"))
    accepted = receipt["accepted"] is True
    pins = files(work)
    review.require_inputs(work, pins)
    supplied = set(plan.views) & {"front", "three_quarter"} if plan.references else set()
    roles = ["designer"] * (4 - len(supplied)) + ["art_director"]
    if "qa.json" in pins:
        roles.append("reviewer")
    live_sessions.verify(plan, receipt["sessions"], fingerprint([binding, pins, accepted]), roles)
    check()
    if not accepted or "qa.json" not in pins:
        raise ValueError("Rejected character master. Preserve evidence and start a new design")
    verification = art.check_file(local(work, "master.json"))
    return dict(
        status="awaiting_sheet",
        next="review_master_then_project_one_design_model",
        master=str(work / "master.json"),
        master_sha256=pins["master.json"],
        verification=verification,
        required_studies=character_standard.Construction.model_json_schema(),
        accepted_base=None,
        certified=False,
        art_approved=False,
    )


def assemble(path, task):
    """Compile reviewed sheets into a v3 lock next to the input, preserving relative pins."""
    from . import board, studio_job

    asset = studio_job.Input.pin(path)
    path = asset.check()
    data = read_json(path)
    if data.get("version") != "astrally.character-board-input/1":
        return path
    sheets = data.pop("sheets")
    if data.get("request") != task or not sheets:
        raise ValueError("Board input needs the original task and reviewed sheets")
    data.update(version="astrally.image-board/3")
    data["character_art"] = sheets
    data["cast"] = {}
    for actor, pin in sheets.items():
        sheet_path = art.Asset.model_validate(pin).resolve(path.parent)
        sheet = art.Sheet.model_validate(read_json(sheet_path))
        review = art.check_file(sheet_path)
        if review["actor"] != actor or review["scope"] != "design_sheet":
            raise ValueError("Wrong actor or unreviewed design sheet")
        slots = {}
        for role, image in sheet.images().items():
            name = actor + "-" + role
            relative = image.resolve(sheet_path.parent).relative_to(path.parent)
            slots[role] = name
            data["panels"].append(
                dict(
                    id=name,
                    role="character"
                    if role in board.TURNAROUND or role == "body_base"
                    else "detail",
                    image=dict(file=str(relative), sha256=image.sha256),
                    direction=role,
                    preserve=[
                        sheet.identity_and_appeal,
                        sheet.face_consistency,
                        sheet.hair_construction,
                        sheet.garment_construction,
                    ],
                )
            )
        data["cast"][actor] = slots
    design = board.TurnaroundBoard.model_validate(data)
    design.check(path.parent, new_lock=True)
    if not design.construction:
        raise ValueError("Missing construction studies")
    digest = fingerprint(design.model_dump(exclude_none=True))
    lock = path.with_name(path.stem + "-" + digest[:16] + ".lock.json")
    asset.check()
    if not lock.exists():
        write_once(lock, board.Lock(board=design, digest=digest).model_dump(exclude_none=True))
    if lock.is_symlink() or board.checked(lock).digest != digest:
        raise ValueError("Changed compiled character board")
    return lock
