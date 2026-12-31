"""Host-owned visual baseline and replayable measurements for supervised production."""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from pydantic import Field

from astrally.movie.project import Name, Record, Text, fingerprint, read_json, sha256
from astrally.scripts.cel_law import verify_program

from . import ai_team, fit, gate_evidence, live_sessions, overlay, retired, visual
from .board import write_once
from .gates import local

VERSION = "astrally.gateway/1"
LAW = """
(defun board-ready ((required i64) (pinned i64) (review i64)) i64
  (if (and (> required 0) (= pinned required) (= review 1)) 1 0))
(defthm no-unreviewed-board ((n i64) (p i64) (r i64))
  (requires (or (<= n 0) (not (= n p)) (not (= r 1))))
  (= (board-ready n p r) 0))
"""


class View(Record):
    reference: Text
    minimum: int = Field(default=950000, ge=950000, le=1000000)
    stage: Name | None = None


def requirements(plan, stages):
    if any(k.startswith("view.") for checks in stages.values() for k in checks):
        raise ValueError("view.* scores belong to the gateway")
    required = {v.reference for v in plan.views.values()}
    if len(required) != len(plan.views) or (plan.references and required != plan.references.keys()):
        raise ValueError("Map each reference to exactly one view")
    for key in required:
        path = Path(key)
        if path.is_absolute() or ".." in path.parts or str(path) != key or key == ".":
            raise ValueError("Invalid gateway reference path")
    if "quality_board" in stages:
        raise ValueError("quality_board is reserved for pre-production")
    result = {name: checks.copy() for name, checks in stages.items()}
    for name, view in plan.views.items():
        stage = view.stage or next(iter(stages))
        if stage not in stages:
            raise ValueError("Unknown gateway view stage")
        result[stage]["view." + name] = view.minimum
        if plan.studio and plan.studio.kind == "character" and not plan.studio.drafting:
            result[stage]["panel." + name] = 1000000
    return result


def sources():
    from astrally.harness import comparison

    return {
        __name__: sha256(Path(__file__)),
        **{m.__name__: sha256(Path(m.__file__)) for m in (comparison, fit, overlay, gate_evidence)},
    }


def _request(plan, contract, pins):
    extra = []
    if plan.studio and plan.studio.kind == "character":
        extra = [
            "head_projections",
            "crown",
            "hands",
            "footwear",
            "layer_order",
            "fasteners",
            "facial_proportions",
            "omissions",
        ]
    request = visual.request(
        "quality_board",
        fingerprint(contract),
        fingerprint(pins),
        pins,
        ["brief", "artistic_quality", "coverage", *extra, *("view." + k for k in plan.views)],
    )
    request.update(task=plan.task, views=views(plan))
    return request


def _pins(plan, work):
    from .supervision import files

    pins = files(work)
    if set(pins) != {v.reference for v in plan.views.values()} or (
        plan.references and pins != plan.references
    ):
        raise ValueError("Incomplete or changed quality board")
    validate_artwork(work, pins)
    return pins


def validate_artwork(root, pins, *, seen=None):
    if seen is None:
        seen = set()
    for name in pins:
        _image(local(root, name), seen)


def _image(path, seen):
    retired.check(sha256(path))
    try:
        gate_evidence._still(path, seen)
        return overlay._still(path)
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError(f"Invalid quality image: {path.name}") from exc


def board(root, plan, contract):
    """Verify the signed lock independently of worker execution, including on resource lookup."""
    from .supervision import authenticate_review

    folder = root / "board"
    receipt = read_json(local(folder, "lock.json"))
    pins = _pins(plan, folder / "work")
    if receipt["references"] != pins or read_json(local(folder, "pins.json")) != pins:
        raise ValueError("Changed quality board")
    if live_sessions.required(plan):
        roles = (["designer"] if not plan.references else []) + ["reviewer"]
        live_sessions.verify(plan, receipt["sessions"], fingerprint(receipt["review"]), roles)
    review = receipt["review"]
    authenticate_review(plan, _request(plan, contract, pins), review)
    passed = int(all(v == "pass" for v in review["checks"].values()))
    proof = verify_program(
        LAW
        + f"""
(defthm current-board ((x i64)) (requires (= x 1))
  (= (board-ready {len(plan.views)} {len(pins)} {passed}) x))
""",
        2,
        subject="quality board",
    )
    return dict(
        origin="pinned" if plan.references else "generated",
        references=pins,
        lock_sha256=fingerprint(receipt),
        lispect=proof,
    )


def prepare(root, inputs, plan, contract, programs, check, review, context):
    """Checkpoint the designer's output before requesting a blind signature."""
    from .supervision import authenticate_review

    verify_program(LAW, 1, subject="quality board")
    folder = root / "board"
    if folder.is_symlink() or folder.exists() and not folder.is_dir():
        raise ValueError("Invalid board directory")
    lock = folder / "lock.json"
    if (folder / "rejected.json").exists():
        raise ValueError("Rejected quality board requires a new plan")
    if not lock.exists():
        if (root / "pending").exists() or any(root.glob("r[0-9]*")):
            raise ValueError("Missing quality lock for existing production")
        if not folder.exists():
            check()
            with TemporaryDirectory(dir=root) as temp:
                trial = Path(temp).resolve()
                work = trial / "work"
                work.mkdir()
                if plan.references:
                    for key in plan.references:
                        dest = work / key
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(local(inputs, key), dest)
                else:
                    packet = dict(
                        stage="quality_board",
                        task=plan.task,
                        agent_context=context,
                        workflows=contract["workflows"],
                        views=views(plan),
                        instruction="Create original stills in work/ at each reference path.",
                    )
                    ai_team.worker_run(programs["designer"], trial, packet, writable=True)
                check()
                pins = _pins(plan, work)
                review.require_inputs(work, pins)
                token = _request(plan, contract, pins)["review_id"]
                if (root / ("rejected-board-" + token)).exists():
                    raise ValueError("Cannot resubmit a rejected quality board")
                # Move only the validated work and pins into the history.
                saved = trial / "saved"
                saved.mkdir()
                work.rename(saved / "work")
                write_once(saved / "pins.json", pins)
                if live_sessions.required(plan) and not plan.references:
                    write_once(
                        saved / "design.json",
                        live_sessions.seal(plan, fingerprint(pins), packet["_sessions"]),
                    )
                saved.rename(folder)
        pins = _pins(plan, folder / "work")
        if read_json(local(folder, "pins.json")) != pins:
            raise ValueError("Changed pending quality board")
        review.require_inputs(folder / "work", pins)
        request = _request(plan, contract, pins)
        if (root / ("rejected-board-" + request["review_id"])).exists():
            raise ValueError("Cannot resubmit a rejected quality board")
        check()
        with TemporaryDirectory() as temp:
            trial = Path(temp).resolve()
            shutil.copytree(folder / "work", trial / "work")
            if _pins(plan, trial / "work") != pins:
                raise ValueError("Changed board review input")
            answer = json.loads(
                ai_team.worker_run(programs["reviewer"], trial, request, writable=False)
            )
        check()
        authenticate_review(plan, request, answer)
        with TemporaryDirectory(dir=root) as temp:
            path = Path(temp) / "review.json"
            result = dict(references=pins, review=answer)
            if live_sessions.required(plan):
                calls = []
                if not plan.references:
                    design = read_json(local(folder, "design.json"))
                    live_sessions.verify(plan, design, fingerprint(pins), ["designer"])
                    calls += design["calls"]
                calls += request["_sessions"]
                result["sessions"] = live_sessions.seal(plan, fingerprint(answer), calls)
            write_once(path, result)
            if "revise" in answer["checks"].values():
                path.rename(folder / "rejected.json")
                if not plan.references:
                    folder.rename(root / ("rejected-board-" + request["review_id"]))
                raise ValueError("Independent reviewer rejected the quality board")
            path.rename(lock)
    baseline = board(root, plan, contract)
    review.require_inputs(folder / "work", baseline["references"])
    return baseline


def views(plan, thresholds=None):
    return {
        name: view.model_dump()
        for name, view in plan.views.items()
        if thresholds is None or "view." + name in thresholds
    }


def save_captures(folder, data, expected):
    """Only the isolated inspector returns pixels, never the maker or a host path."""
    if not isinstance(data, dict) or data.keys() != expected.keys():
        raise ValueError("Incomplete inspector captures")
    with TemporaryDirectory(dir=folder) as temp:
        target = Path(temp) / "captures"
        target.mkdir()
        for name, encoded in data.items():
            if not isinstance(encoded, str):
                raise ValueError("Expected base64 inspector captures")
            (target / name).write_bytes(base64.b64decode(encoded, validate=True))
        result = measure(folder, expected, target)
        destination = folder / "captures"
        if destination.exists():
            # A crash can leave captures from an incomplete review.
            if measure(folder, expected, destination) != result:
                raise ValueError("Changed pending inspector captures")
        else:
            target.rename(destination)
        return result


def measure(folder, expected, captures=None):
    captures = captures or folder / "captures"
    if captures.is_symlink() or {p.name for p in captures.iterdir()} != expected.keys():
        raise ValueError("Changed inspector capture set")
    art = folder.parent / "board/work"
    result = {}
    seen = set()
    for name, view in expected.items():
        path = local(captures, name)
        reference = local(art, view["reference"])
        capture = _image(path, seen)
        image_pin, original = sha256(path), sha256(reference)
        if image_pin == original:
            raise ValueError(f"{name}: supply an independent capture, not the reference file")
        score = fit._initial_score(overlay._still(reference), capture, device="cpu")
        result[name] = dict(
            reference=original,
            capture=image_pin,
            score=int(max(0, min(1, score)) * 1_000_000),
        )
    return result
