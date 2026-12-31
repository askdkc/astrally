"""Registered original master proposals. A design review cannot open the sculpt gate."""

import asyncio
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import fingerprint, read_json, sha256

from . import (
    ai_team,
    art,
    character_standard,
    gateway,
    live_sessions,
    mouth_layer,
    portrait_layout,
    studio_character,
)
from .board import write_once
from .gates import local
from .portrait_guard import NeutralPortrait, portrait_checks, prove

PAIRS = ("a_front", "a_three_quarter", "b_front", "b_three_quarter")
DETAILS = tuple(name + "_portrait" for name in PAIRS)
MAX_PROPOSALS = 4  # One baseline and at most three fresh attempts.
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


def _illustrate(plan, prompt, data, guides, target):
    layered = getattr(plan.studio, "layered_mouth", False)
    path = target
    if layered:
        path = target.parent / "layers" / target.stem / "base.png"
        path.parent.mkdir(parents=True)
    if getattr(plan.studio, "automatic_design", False):
        prompt += (
            "Compose a precise orthographic fashion drawing with a level chin, plain flat "
            "backdrop, an unobstructed neck and a clean horizontal tailoring allowance for "
            "the stand collar. Keep loose hair away from the collar join. Hair and shoulders "
            "must be inside the canvas at both angles. Keep the pose, head size, elevation, "
            "chest, shoulder line, fasteners and accessories consistent in every view. "
            "Use a clean, natural skin finish with subtle pores and no etched patterns. "
            "Preserve the width of the jaw, cheekbone line, nose, eye sockets and hairline "
            "across scales. In a full figure reproduce the portrait's apparent age and "
            "bone structure exactly. Keep hands relaxed, arms slightly clear of the waist. "
            "Where the brief leaves these decisions open, use a consistent 35-degree turn "
            "towards image left for three-quarter views, a tailored, fully fastened coat, "
            "boots and pinned or cropped hair with distinct silhouettes so the whole jaw "
            "and neck are legible. "
            "For a portrait continue the chest all the way to the bottom edge, without "
            "a floating cutout, frame, vignette or fade into the background. "
        )
    ai_team.ask(
        "designer",
        prompt + (mouth_layer.INSTRUCTION if layered else NEUTRAL),
        data,
        guides,
        ai_team._object(dict(description=ai_team.TEXT)),
        illustration=path,
    )
    if layered:
        gateway.validate_artwork(path.parent, [path.name])
        mouth_layer.draw(
            path, target, portrait=target.stem in DETAILS, oblique=data["angle"] == "three_quarter"
        )


def _draw(plan, inputs, work, *, attempt=0):
    refs = (
        [(name, local(inputs, v.reference)) for name, v in plan.views.items()]
        if plan.references
        else []
    )
    images = {}

    # Original portraits precede the whole figure. Never upscale a tiny full-body
    # mouth or use a failed design as a reference for the next proposal.
    def portrait(name):
        option, angle = name.split("_", 1)
        guides = []
        if option == "b":
            guides.append(("Alternative A to distinguish from", images["a_front_portrait"]))
        if angle != "front":
            guides.append(("Same person, frontal portrait", images[option + "_front_portrait"]))
        path = work / (name + "_portrait.png")
        _illustrate(
            plan,
            "Draw one original, high-resolution head-and-shoulders character portrait for "
            "3D construction. Show the whole crown, both shoulders, neck and collar. "
            "Use a plain background and level camera. Preserve the same character, scale, "
            "lighting and expression across the two angles. Keep the far eye readable. "
            "Give B a distinctly different face, hair volume and clothing construction. "
            "Show individual upper and lower lashes, hair roots and eyelid thickness. "
            "Use a vertical 4:5 canvas. Reserve ten percent clear background ABOVE all hair "
            "and margins outside both shoulder tips. Use an orthographic eye-level camera, "
            "with level head and the same vertical neck length when turning. "
            "No text or composite sheets. ",
            dict(task=plan.task, angle=angle, candidate=option, trial=attempt),
            guides,
            path,
        )
        return path

    def figure(name):
        option, angle = name.split("_", 1)
        if option == "a" and plan.references and angle in plan.views:
            src = local(inputs, plan.views[angle].reference)
            path = work / (name + src.suffix)
            shutil.copyfile(src, path)
        else:
            path = work / (name + ".png")
            guides = list(refs)
            if not refs:
                guides.append(
                    ("Match this person's face, hair and collar", images[name + "_portrait"])
                )
            if option == "b":
                guides.append(("Alternative A to distinguish from", images["a_front"]))
            if angle != "front":
                guides.append(("Same candidate in front view", images[option + "_front"]))
            _illustrate(
                plan,
                "Draw one original professional, fully clothed full-body character illustration. "
                "Use the requested angle, plain background and consistent neutral pose and scale. "
                "Show the crown, face, neck, both shoulders, hands and feet clearly. No text, "
                "grids, proxy geometry, collages or diagrams. Preserve all supplied constraints. "
                "For B vary silhouette, gesture, hair masses and garment construction within "
                "those constraints. A recolor is insufficient. No turnaround yet. ",
                dict(
                    task=plan.task,
                    candidate=option,
                    angle=angle,
                    standard=character_standard.profiles(),
                    guides=character_standard.handoff(),
                ),
                guides,
                path,
            )
        return path

    if getattr(plan.studio, "automatic_design", False):
        from concurrent.futures import ThreadPoolExecutor

        # Rows depend only on prior batches. Each worker owns an independent
        # session collector so generated images cannot be assigned by finish order.
        batches = [
            ("a_front_portrait",),
            ("a_three_quarter_portrait", "b_front_portrait", "a_front"),
            ("b_three_quarter_portrait", "a_three_quarter", "b_front"),
            ("b_three_quarter",),
        ]

        def draw_one(key):
            with live_sessions.collect() as calls:
                try:
                    result = (
                        portrait(key.removesuffix("_portrait")) if key in DETAILS else figure(key)
                    )
                except mouth_layer.UnderDrawingError as exc:
                    result = exc
                return result, calls

        with ThreadPoolExecutor(max_workers=3) as pool:
            for batch in batches:
                failure = None
                for key, (result, calls) in zip(batch, pool.map(draw_one, batch), strict=True):
                    live_sessions.merge_design(calls)
                    if isinstance(result, mouth_layer.UnderDrawingError):
                        failure = result
                    else:
                        images[key] = result
                if failure:
                    raise failure
        images = {k: images[k] for k in DETAILS + PAIRS}
        portrait_layout.compose(work, images)
    else:
        if not refs:
            for name in PAIRS:
                images[name + "_portrait"] = portrait(name)
        for name in PAIRS:
            images[name] = figure(name)
    gateway.validate_artwork(work, [p.name for p in images.values()])
    if getattr(plan.studio, "layered_mouth", False):
        write_once(work / "mouth-proof.json", mouth_layer.verify(work, PAIRS + DETAILS))
    return images, refs


def _judge(plan, work, images, refs):
    data = dict(task=plan.task, views=list(images))
    portraits = any(k in images for k in DETAILS)
    if set(images) != (set(PAIRS + DETAILS) if portraits else set(PAIRS)):
        raise ValueError("Incomplete character design pair")
    compare = (
        " Check full figures AND dedicated portraits. Reject identity, expression, collar "
        "or hair drift. Inspect the far eye, both lash lines and cheek contour. "
        "Measure each image at its own native scale. "
        if portraits
        else ""
    )
    if getattr(getattr(plan, "studio", None), "layered_mouth", False):
        compare += (
            "Reject any residual drafting marks, duplicate contours, pasted appearance, "
            "misplacement or poor integration of lips with skin. Judge all final panels."
        )
    supporting = []
    registration = {}
    if getattr(getattr(plan, "studio", None), "layered_mouth", False):
        from PIL import Image

        for name, path in images.items():
            folder = work / "layers" / name
            facts = read_json(local(folder, "measurement.json"))
            registration[name] = facts["points"]
            with Image.open(path) as original:
                box = facts["box"]
                crop = original.crop(box)
                scale = 2 if name in DETAILS else 6
                close = folder / "contact-review.png"
                crop.resize(
                    (crop.width * scale, crop.height * scale), Image.Resampling.NEAREST
                ).save(close)
                supporting.append(
                    (f"Inspection of {name}, native rectangle {box}, {scale}x", close)
                )
        compare += (
            " Inspect the full originals and enlarged pixel crops of the same drawings. "
            "The crops are only for local inspection. Report visible defects or unreadable views."
        )
    if getattr(getattr(plan, "studio", None), "automatic_design", False):
        data["drawing_layers"] = read_json(local(work, "layout.json"))
        compare += (
            " Inspect the head/neck to garment join carefully. Reject visible discontinuities. "
            "Verify the drawing layer placements against the actual composed panels. "
            "Locate the middle of the neck base at the shoulder line, not the collar top. "
            "Report your own native landmarks and correct any misleading guides."
        )
    director_data = data.copy()
    data.pop("drawing_layers", None)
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
        + CHECK_MOUTH
        + compare
        + (
            "Use portrait for figures, detail_portrait for portraits, each per portrait_schema."
            if portraits
            else ""
        ),
        dict(
            **director_data,
            portrait_schema=NeutralPortrait.model_json_schema(),
            measured_native_contact_points=registration,
        ),
        refs + list(images.items()) + supporting,
        ai_team._object(
            dict(
                selected={"type": "string", "enum": ["a", "b", "reject"]},
                a=ai_team.TEXT,
                b=ai_team.TEXT,
                portrait=ai_team.TEXT,
                **({"detail_portrait": ai_team.TEXT} if portraits else {}),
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
        "Report neutral mouth pass or revise separately for every view. "
        + NEUTRAL
        + CHECK_MOUTH
        + compare,
        data,
        refs + list(images.items()) + supporting,
        ai_team._object(
            dict(
                a=ai_team.VERDICT,
                b=ai_team.VERDICT,
                observations=ai_team.TEXT,
                neutral_mouth=ai_team._object(dict.fromkeys(images, ai_team.VERDICT)),
            )
        ),
    )
    write_once(work / "qa.json", qa)
    if qa[verdict["selected"]] != "pass" or not qa["observations"].strip():
        return False
    if any(
        qa["neutral_mouth"].get(k) != "pass"
        for k in images
        if k.startswith(verdict["selected"] + "_")
    ):
        return False

    try:
        portrait = NeutralPortrait.model_validate_json(verdict["portrait"])
        if portraits:
            detail = NeutralPortrait.model_validate_json(verdict["detail_portrait"])
            if detail.oblique != portrait.oblique:
                return False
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
    records = {"master": master}
    if portraits:
        records["detail-master"] = master.model_copy(
            update=dict(
                portrait=detail,
                candidates={
                    k: art.Candidate(
                        front=asset(k + "_front_portrait"),
                        three_quarter=asset(k + "_three_quarter_portrait"),
                        critique=verdict[k],
                    )
                    for k in ("a", "b")
                },
            )
        )
    try:
        proofs = {k: prove(v, portrait_checks(v, work)) for k, v in records.items()}
    except ValueError as exc:
        write_once(work / "portrait-rejection.json", dict(reason=str(exc)))
        return False
    for name, record in records.items():
        prefix = "" if name == "master" else "detail-"
        write_once(work / (prefix + "portrait-proof.json"), proofs[name])
        write_once(work / (name + ".json"), record.model_dump())
    return True


def _verify_proposal(dest, plan, binding, review, prior, seen):
    from .supervision import files

    work = dest / "work"
    receipt = read_json(local(dest, "receipt.json"))
    accepted = receipt["accepted"] is True
    pins = files(work)
    review.require_inputs(work, pins)
    supplied = set(plan.views) & {"front", "three_quarter"} if plan.references else set()
    names = PAIRS if plan.references else PAIRS + DETAILS
    if "underdrawing-rejection.json" in pins:
        if accepted or dest.name == "master" or not plan.studio.layered_mouth:
            raise ValueError("Invalid underdrawing disposition")
        originals = sorted(k for k in pins if k.startswith("layers/") and k.endswith("/base.png"))
        if not 1 <= len(originals) <= len(names):
            raise ValueError("Incomplete underdrawing evidence")
        live_sessions.verify(
            plan,
            receipt["sessions"],
            fingerprint([binding, prior, pins, False]),
            ["designer"] * (len(originals) + int("draft-landmarks.json" in pins)),
        )
        gateway.validate_artwork(work, originals, seen=seen)
        return fingerprint(receipt)
    layout = getattr(plan.studio, "automatic_design", False)
    roles = ["designer"] * (len(names) - len(supplied) + int(layout)) + ["art_director"]
    if "qa.json" in pins:
        roles.append("reviewer")
    live_sessions.verify(
        plan, receipt["sessions"], fingerprint([binding, prior, pins, accepted]), roles
    )
    if layout:
        portrait_layout.verify(work, names)
    if getattr(plan.studio, "layered_mouth", False):
        if mouth_layer.verify(work, names) != read_json(local(work, "mouth-proof.json")):
            raise ValueError("Changed layered mouth proof")
        gateway.validate_artwork(work, [f"layers/{k}/base.png" for k in names], seen=seen)
    if not plan.references:
        gateway.validate_artwork(work, [k + ".png" for k in names], seen=seen)
        for call in receipt["sessions"]["calls"]:
            if call["role"] in ("art_director", "reviewer") and (
                call["images"]
                != len(names) * (2 if getattr(plan.studio, "layered_mouth", False) else 1)
                or call.get("panel_inputs", {}).get("status") != "proved"
            ):
                raise ValueError("Incomplete independent review image coverage")
    if accepted != (dest.name == "master"):
        raise ValueError("Changed master disposition")
    if not accepted:
        if "portrait-rejection.json" in pins:
            raise ValueError("Lispect or portrait measurement failed. Inspect the saved evidence")
        return fingerprint(receipt)
    if "qa.json" not in pins:
        raise ValueError("Missing independent master review")
    verification = art.check_file(local(work, "master.json"))
    if not plan.references:
        detail = art.check_file(local(work, "detail-master.json"))
        if detail["selected"] != verification["selected"]:
            raise ValueError("Different portrait and full figure selections")
        verification["detail"] = detail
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


def prepare(root, inputs, plan, binding, review, check, *, budget=None):
    """New designs after visual vetoes stay in the registered job and retain signed evidence."""
    from .supervision import files

    master = root / "master"
    if master.is_symlink():
        raise ValueError("Linked master evidence")
    prior = None
    seen = set()
    rejected = sorted(root.glob("rejected-master-*"))
    limit = 1 if plan.references else MAX_PROPOSALS
    if len(rejected) > limit:
        raise ValueError("Unexpected extra master attempt")
    for index, dest in enumerate(rejected):
        if dest.is_symlink() or dest.name != f"rejected-master-{index:03}":
            raise ValueError("Changed master history")
        prior = _verify_proposal(dest, plan, binding, review, prior, seen)
    attempt = len(rejected)
    while not master.exists() and attempt < limit and budget != 0:
        check()
        with TemporaryDirectory(dir=root) as tmp, live_sessions.collect() as calls:
            stage = Path(tmp) / "proposal"
            work = stage / "work"
            work.mkdir(parents=True)
            with TemporaryDirectory() as inventory:
                connection = asyncio.run(
                    studio_character._connect(Path(inventory).resolve(), plan.studio.humanoit)
                )
            write_once(work / "preflight.json", connection)
            try:
                images, refs = _draw(plan, inputs, work, attempt=attempt)
            except mouth_layer.UnderDrawingError as exc:
                write_once(work / "underdrawing-rejection.json", dict(reason=str(exc)))
                accepted = False
            else:
                if seen and not plan.references:
                    gateway.validate_artwork(
                        work, [p.name for p in images.values()], seen=seen.copy()
                    )
                review.require_inputs(work, files(work))
                expected = set(images.values())
                if getattr(plan.studio, "layered_mouth", False):
                    expected.update(
                        work / "layers" / name / "contact-review.png" for name in images
                    )
                with live_sessions.require_images(expected):
                    accepted = _judge(plan, work, images, refs)
            check()
            evidence = fingerprint([binding, prior, files(work), accepted])
            write_once(
                stage / "receipt.json",
                dict(accepted=accepted, sessions=live_sessions.seal(plan, evidence, calls)),
            )
            dest = master if accepted else root / f"rejected-master-{attempt:03}"
            if dest.exists() or dest.is_symlink():
                raise ValueError("Refuse to overwrite master evidence")
            stage.rename(dest)
        if accepted:
            break
        prior = _verify_proposal(dest, plan, binding, review, prior, seen)
        attempt += 1
        if budget is not None:
            budget -= 1
    check()
    if attempt >= limit:
        raise ValueError(
            "Rejected supplied master. Resolve the pinned artwork with the director"
            if plan.references
            else "Three failed master revisions. Independent redesign required"
        )
    if master.exists():
        return _verify_proposal(master, plan, binding, review, prior, seen)
    return dict(
        status="pending",
        next="fresh_master",
        rejected_proposals=attempt,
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
