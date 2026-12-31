"""Pre-stage evidence for the selected front and oblique character design."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image
from pydantic import Field

from astrally.direct.shot import Asset
from astrally.movie.project import Name, Record, read_json, sha256
from astrally.scripts import cel_law

Pixel = Annotated[int, Field(ge=0, lt=24_000_000)]
KINDS = {"character", "face", "hair"}
Point = Annotated[list[Pixel], Field(min_length=2, max_length=2)]
Mouth = Annotated[list[Point], Field(min_length=3, max_length=3)]


class Marks(Record):
    top_y: Pixel
    chin_y: Pixel
    neck_base_y: Pixel
    face_x: Annotated[list[Pixel], Field(min_length=2, max_length=2)]
    shoulder_x: Annotated[list[Pixel], Field(min_length=2, max_length=2)]
    # Optional only for records predating the neutral-mouth check.
    mouth: Mouth | None = None

    def measure(self, image: Asset, root: Path):
        with Image.open(image.resolve(root)) as im:
            w, h = im.size
        if not (
            0 <= self.top_y < self.chin_y < self.neck_base_y < h
            and all(0 <= a < b < w for a, b in (self.face_x, self.shoulder_x))
        ):
            raise ValueError("Invalid face, neck or shoulder landmarks for this image")
        if self.mouth:
            left, middle, right = self.mouth
            if not (
                self.face_x[0] <= left[0] < middle[0] < right[0] <= self.face_x[1]
                and all(self.top_y < y < self.chin_y for _, y in self.mouth)
            ):
                raise ValueError("Expected ordered mouth landmarks inside the face")
        return dict(
            head=self.chin_y - self.top_y,
            neck=self.neck_base_y - self.chin_y,
            face=self.face_x[1] - self.face_x[0],
            shoulders=self.shoulder_x[1] - self.shoulder_x[0],
            **({"mouth": self.mouth} if self.mouth else {}),
        )


class Portrait(Record):
    oblique: Literal["front_left", "front_right"]
    front: Marks
    three_quarter: Marks


class NeutralMarks(Marks):
    mouth: Mouth


class NeutralPortrait(Portrait):
    front: NeutralMarks
    three_quarter: NeutralMarks


class Artwork(Record):
    board: Asset
    actors: dict[Name, Name] = Field(min_length=1)
    candidate_reviews: dict[Name, Asset] = Field(default_factory=dict)


def plan(parts):
    required = [k for k, v in parts.items() if v.kind in KINDS]
    if not required:
        return {}
    return dict(
        art_guard=dict(
            backend="Lispect",
            status="pending",
            required_parts=required,
            first="Create two or more illustrated designs. Review front and three-quarter "
            "masters showing face, neck and both shoulders with closed, level neutral mouth "
            "corners before modeling. Never use a template "
            "head, a diagnostic render or a generated orbit as the design standard.",
            master="astrally board art-check master.json",
            sheet="astrally board art-check sheet.json",
            before_blender="astrally create-3d parts.json --art-check",
            mcp="astrally_art_check",
            guide="astrally_guide(name='portrait-guard')",
            requires="Pinned v3 character_art, independent reviews, both portrait comparisons and "
            "candidate_reviews for a distinct Blender revision. Planning grants no approval.",
            art_approved=False,
        )
    )


def reviewer_id(name):
    return unicodedata.normalize("NFKC", name).strip().casefold()


def portrait_checks(master, master_root, sheet=None, sheet_root=None):
    if master.portrait is None:
        raise ValueError("Missing selected master portrait landmarks for face, neck and shoulders")
    if sheet and (not sheet.portrait or sheet.portrait.oblique != master.portrait.oblique):
        raise ValueError("Missing or mismatched sheet portrait landmarks")
    candidate = master.candidates[master.selected]
    rows = {}
    for angle in ("front", "three_quarter"):
        ref = getattr(master.portrait, angle).measure(getattr(candidate, angle), master_root)
        rows[angle] = {"reference": ref}
        if sheet:
            key = "front" if angle == "front" else sheet.portrait.oblique
            actual = getattr(sheet.portrait, angle).measure(sheet.views[key].image, sheet_root)
            rows[angle]["model"] = actual
    measured = ["mouth" in marks for row in rows.values() for marks in row.values()]
    if any(measured) and not all(measured):
        raise ValueError("Missing neutral mouth landmarks in paired portraits")
    return rows


def prove(master, rows, sheet=None):
    roles = [master.creator, master.director]
    if sheet:
        roles.append(sheet.reviewer)
    rules = [
        f"(>= {len(master.candidates)} 2)",
        f"(= {len(set(map(reviewer_id, roles)))} {len(roles)})",
        f"(= {int(master.decision == 'accept')} 1)",
    ]
    if sheet:
        rules += [
            f"(= {int(sheet.decision == 'accept')} 1)",
            f"(= {len(sheet.views)} 8)",
            f"(= {len(sheet.studies)} 5)",
        ]
    if rows:
        rules.append(f"(= {len(rows)} 2)")
    errors = []
    if rows:
        # A level orthographic yaw leaves vertical landmark distances unchanged.
        # Test whether the two allowed neck/head intervals intersect at all.
        front = rows["front"]["reference"]
        oblique = rows["three_quarter"]["reference"]
        for a, b in ((front, oblique), (oblique, front)):
            low, high = max(0, a["neck"] - 2), b["neck"] + 2
            rules.append(f"(<= (* {low} {b['head']}) (* {high} {a['head']}))")
            if low * b["head"] > high * a["head"]:
                errors.append("incompatible master neck proportions")
    for angle, row in rows.items():
        ref = row["reference"]
        for source, marks in row.items():
            if "mouth" in marks:
                left, center, right = (p[1] for p in marks["mouth"])
                # One native pixel for line sampling. Test bilateral smiles as well as tilt.
                for label, a, b in (
                    ("left", left, center),
                    ("right", right, center),
                    ("tilt", left, right),
                ):
                    rules.extend([f"(<= {a} (+ {b} 1))", f"(<= {b} (+ {a} 1))"])
                    if abs(a - b) > 1:
                        errors.append(f"{angle}.{source}.mouth.{label} {abs(a - b)}px")
        rules.extend(f"(> {v} 0)" for k, v in ref.items() if k != "mouth")
        if not sheet:
            continue
        actual = row["model"]
        rules.extend(f"(> {v} 0)" for k, v in actual.items() if k != "mouth")
        row["error_px"] = {}
        for key in ("face", "neck", "shoulders"):
            # Cross-multiply before rounding. Coordinates are bounded by image dimensions.
            diff = abs(actual[key] * ref["head"] - ref[key] * actual["head"])
            row["error_px"][key] = diff / actual["head"]
            a = f"(* {actual[key]} {ref['head']})"
            b = f"(* {ref[key]} {actual['head']})"
            bound = f"(* 2 {actual['head']})"
            rules.extend([f"(<= {a} (+ {b} {bound}))", f"(<= {b} (+ {a} {bound}))"])
            if diff > 2 * actual["head"]:
                errors.append(f"{angle}.{key} {diff / actual['head']:.3f}px")
    program = f"(defthm character-art ((n i64)) (requires (= n 1)) (and (= n 1) {' '.join(rules)}))"
    proof = cel_law.verify_program(program, 1, subject="character art " + ", ".join(errors))
    if errors or proof.get("status") != "proved" or proof.get("obligations") != 2:
        raise ValueError(f"Unproved character artwork: {errors}")
    return dict(**proof, program=program, measurements=rows, art_approved=False)


def master_evidence(asset, root):
    from .art import Master

    path = asset.resolve(root)
    master = Master.model_validate(read_json(path))
    master.check(path.parent)
    rows = portrait_checks(master, path.parent)
    return dict(
        **prove(master, rows),
        actor=master.actor,
        selected=master.selected,
        master_sha256=asset.sha256,
    )


def independent_sources(reference, candidate):
    """Compare every SHA-256 word in Lispect, including leading zeroes."""

    def words(digest):
        return [int(digest[i : i + 8], 16) for i in range(0, 64, 8)]

    equal = " ".join(
        f"(= {a} {b})" for a, b in zip(words(reference), words(candidate), strict=True)
    )
    program = (
        "(defthm independent-artwork ((n i64)) (requires (= n 1)) "
        f"(and (= n 1) (not (and {equal}))))"
    )
    proof = cel_law.verify_program(program, 1, subject="self-reference check")
    if reference == candidate or proof.get("status") != "proved" or proof.get("obligations") != 2:
        raise ValueError("Unproved separation between artwork and candidate")
    return dict(**proof, reference_sha256=reference, candidate_sha256=candidate, program=program)


def check_source(design, root, digest):
    """A board can describe a design, but that design cannot test itself."""
    from .art import Sheet

    proofs = {}
    for actor, ref in (getattr(design, "character_art", None) or {}).items():
        sheet = Sheet.model_validate(read_json(ref.resolve(root)))
        proofs[actor] = independent_sources(sheet.model.sha256, digest)
    return proofs


def candidate_evidence(state, folder, reviews, root, digest):
    from . import art, board

    separation = check_source(state.board, folder, digest)
    references = set()
    panels = {panel.id: panel for panel in state.board.panels}
    for slots in state.board.cast.values():
        for key in slots.model_dump().values():
            board.inspect_still(panels[key].image, folder, key, seen=references)

    proofs = {}
    for actor, pin in reviews.items():
        ref = state.board.character_art.get(actor)
        if ref is None:
            raise ValueError(f"Unreviewed actor: {actor}")
        design = art.Sheet.model_validate(read_json(ref.resolve(folder)))
        file = pin.resolve(root)
        sheet = art.Sheet.model_validate(read_json(file))
        sheet.model.resolve(file.parent)
        if sheet.model.sha256 != digest:
            raise ValueError(f"{actor}: different Blender master from the reviewed sheet")
        if sheet.master.sha256 != design.master.sha256:
            raise ValueError(f"{actor}: candidate uses a different artwork master")
        master = sheet.check(file.parent)
        if master.actor != actor:
            raise ValueError(f"{actor}: wrong candidate actor")
        # The neutral construction study may be shared. All rendered captures
        # must be separate, even when renamed or re-encoded with new metadata.
        seen = references.copy()
        for key, image in sheet.images().items():
            if key != "body_base":
                board.inspect_still(image, file.parent, f"{actor}.{key}", seen=seen)
        for name, view in sheet.views.items():
            source = design.views[name]
            if (view.pose, view.scale, view.target) != (source.pose, source.scale, source.target):
                raise ValueError(f"{actor}.{name}: changed pose or camera")
            if board.inspect_still(view.image, file.parent, name) != board.inspect_still(
                source.image, ref.resolve(folder).parent, name
            ):
                raise ValueError(f"{actor}.{name}: changed canvas")
        rows = portrait_checks(master, sheet.master.resolve(file.parent).parent, sheet, file.parent)
        proofs[actor] = dict(
            **prove(master, rows, sheet),
            separation=separation[actor],
            reference_sheet_sha256=ref.sha256,
            sheet_sha256=pin.sha256,
            master_sha256=sheet.master.sha256,
            selected=master.selected,
            front_sha256=master.candidates[master.selected].front.sha256,
            three_quarter_sha256=master.candidates[master.selected].three_quarter.sha256,
        )
    return proofs


def board_evidence(state, folder, actors):
    from . import art, board

    board.require_character_art(state.board)
    if not isinstance(state.board, board.TurnaroundBoard) or not state.board.character_art:
        raise ValueError("Expected a reviewed v3 character board")
    proofs = {}
    for actor in sorted(set(actors)):
        ref = state.board.character_art.get(actor)
        if not ref:
            raise ValueError(f"Unreviewed actor: {actor}")
        file = ref.resolve(folder)
        sheet = art.Sheet.model_validate(read_json(file))
        master = sheet.check(file.parent)
        rows = portrait_checks(master, sheet.master.resolve(file.parent).parent, sheet, file.parent)
        chosen = master.candidates[master.selected]
        proofs[actor] = dict(
            front_sha256=chosen.front.sha256,
            three_quarter_sha256=chosen.three_quarter.sha256,
            **prove(master, rows, sheet),
            sheet_sha256=ref.sha256,
            master_sha256=sheet.master.sha256,
            selected=master.selected,
        )
    return proofs


def verify(recipe, root):
    from astrally.creation import local

    from . import board

    required = plan(recipe.parts).get("art_guard")
    if not required:
        if recipe.character_art:
            raise ValueError("Unexpected character_art without character parts")
        return {}
    binding = recipe.character_art
    if not binding or set(binding.actors) != set(required["required_parts"]):
        raise ValueError(
            "character_art must bind every character, face and hair part before Blender"
        )
    path = binding.board.resolve(root)
    state = board.checked(path)
    if not recipe.master:
        raise ValueError("Missing reviewed Blender master")
    digest = sha256(local(root, recipe.master, ".blend"))
    board.require_character_art(state.board)
    if not isinstance(state.board, board.TurnaroundBoard) or not state.board.character_art:
        raise ValueError("Expected a reviewed v3 character board")
    if set(binding.actors.values()) - state.board.character_art.keys():
        raise ValueError("Unreviewed actor in character_art")
    if binding.candidate_reviews.keys() != set(binding.actors.values()):
        check_source(state.board, path.parent, digest)
        raise ValueError("Pin candidate_reviews separately for every actor")
    proofs = candidate_evidence(state, path.parent, binding.candidate_reviews, root, digest)
    return dict(
        art_guard={
            **required,
            "status": "proved",
            "board_sha256": binding.board.sha256,
            "model_sha256": digest,
            "bindings": binding.actors,
            "actors": proofs,
        }
    )
