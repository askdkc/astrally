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

from . import (
    ai_team,
    fit,
    gate_evidence,
    live_sessions,
    overlay,
    reference_score,
    registered_layers,
    retired,
    visual,
)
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


OWNED = ("view.", "region.", "line.", "rgba.", "stack.")


class View(Record):
    reference: Text
    minimum: int = Field(default=950000, ge=950000, le=1000000)
    stage: Name | None = None
    layer_index: int | None = Field(default=None, ge=0, lt=registered_layers.MAX_LAYERS)
    regional_minimum: int | None = Field(default=None, ge=900000, le=1000000)


def layer_order(plan):
    layers = {k: v.layer_index for k, v in plan.views.items() if v.layer_index is not None}
    if not layers:
        return []
    if (
        sorted(layers.values()) != list(range(len(plan.views)))
        or len(layers) < 2
        or plan.studio
        or plan.blender
        or len(plan.stages) != 1
        or any(v.regional_minimum is None for v in plan.views.values())
    ):
        raise ValueError("Require one complete ordered stack of 2–64 still layers")
    return sorted(layers, key=layers.get)


def requirements(plan, stages):
    if any(k.startswith(OWNED) for checks in stages.values() for k in checks):
        raise ValueError("View, regional, line and RGBA scores belong to the gateway")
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
    if layer_order(plan):
        result[next(iter(stages))]["stack.composite"] = 1000000
    for name, view in plan.views.items():
        stage = view.stage or next(iter(stages))
        if stage not in stages:
            raise ValueError("Unknown gateway view stage")
        result[stage]["view." + name] = view.minimum
        if view.regional_minimum is not None:
            result[stage]["region." + name] = view.regional_minimum
            result[stage]["line." + name] = view.regional_minimum
            result[stage]["rgba." + name] = (
                1000000 if view.layer_index is not None else view.regional_minimum
            )
        if plan.studio and plan.studio.kind == "character" and not plan.studio.drafting:
            result[stage]["panel." + name] = 1000000
    return result


def sources():
    from astrally.core import rules
    from astrally.direct import reference_kernel, review_pixels
    from astrally.direct.host_cache import bridge_sources
    from astrally.harness import comparison

    from . import _reference_regions, contours, line_detail, opencv_accel

    return {
        __name__: sha256(Path(__file__)),
        "opencv_accel.cpp": sha256(Path(opencv_accel.__file__).with_suffix(".cpp")),
        "reference_kernel.cpp": sha256(Path(reference_kernel.__file__).with_suffix(".cpp")),
        **{path.name: sha256(path) for path in (*bridge_sources("review_pixels"), rules.PROGRAM)},
        **{
            m.__name__: sha256(Path(m.__file__))
            for m in (
                comparison,
                fit,
                overlay,
                gate_evidence,
                reference_score,
                registered_layers,
                line_detail,
                contours,
                opencv_accel,
                _reference_regions,
                reference_kernel,
                review_pixels,
                rules,
            )
        },
    }


def _request(plan, contract, pins):
    extra = ["layer_composite"] if layer_order(plan) else []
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
    if order := layer_order(plan):
        request["layer_order"] = order
    return request


def _pins(plan, work):
    from .supervision import files

    pins = files(work)
    if set(pins) != {v.reference for v in plan.views.values()} or (
        plan.references and pins != plan.references
    ):
        raise ValueError("Incomplete or changed quality board")
    validate_artwork(work, pins)
    if order := layer_order(plan):
        registered_layers.composite(local(work, plan.views[k].reference) for k in order)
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
    stack = any(v.get("layer_index") is not None for v in expected.values())
    order = sorted(expected, key=lambda k: expected[k]["layer_index"]) if stack else list(expected)
    base = current = None
    for name in order:
        view = expected[name]
        path = local(captures, name)
        reference = local(art, view["reference"])
        capture = _image(path, seen)
        image_pin, original = sha256(path), sha256(reference)
        if image_pin == original:
            raise ValueError(f"{name}: supply an independent capture, not the reference file")
        if stack:
            ideal = registered_layers.layer(reference)
            capture = registered_layers.layer(path, ideal.size)
            base = registered_layers.over(base, ideal)
            current = registered_layers.over(current, capture)
        else:
            ideal = overlay._still(reference)
        score = fit._initial_score(ideal, capture, device="cpu")
        result[name] = dict(
            reference=original,
            capture=image_pin,
            score=int(max(0, min(1, score)) * 1_000_000),
        )
        if (minimum := view.get("regional_minimum")) is not None:
            report = reference_score.compare(ideal, capture)
            result[name]["reference_score"] = reference_score.grade(report, minimum, exact=stack)
    if stack:
        # Bind the composite once, alongside its bottom layer, without inventing a capture.
        report = reference_score.compare(base, current)
        report["layers"] = [
            dict(name=k, **result[k]["reference_score"]["registration"]) for k in order
        ]
        result[order[0]]["stack"] = reference_score.grade(
            report, reference_score.MINIMUM, layer_order=order
        )
    return result


def measurements(captures):
    scores = {}
    for name, capture in captures.items():
        scores["view." + name] = capture["score"]
        if "reference_score" in capture:
            report = capture["reference_score"]
            scores["region." + name] = report["minimum"]
            scores["line." + name] = report["registration"]["line_ppm"]
            scores["rgba." + name] = report["registration"]["same_ppm"]
        if "stack" in capture:
            scores["stack.composite"] = capture["stack"]["registration"]["same_ppm"]
    return scores


def feedback(captures, previous=None):
    """Bound the maker prompt. The signed result retains every region."""
    result = {}
    for name, capture in captures.items():
        data = capture.copy()
        if stack := data.pop("stack", None):
            data["composite"] = stack["registration"]
        if report := data.pop("reference_score", None):
            data["registration"] = report["registration"]
            weakest = sorted(report["regions"], key=lambda r: min(r["shape"], r["color"]))
            data.update(overall=report["overall"], weakest_regions=weakest[:5])
            prior = (previous or {}).get(name, {}).get("reference_score")
            if prior:
                old = {r["id"]: r for r in prior["regions"]}
                data["overall_change"] = report["overall"] - prior["overall"]
                data["weakest_regions"] = [
                    dict(
                        r,
                        shape_change=r["shape"] - old[r["id"]]["shape"],
                        color_change=r["color"] - old[r["id"]]["color"],
                    )
                    for r in weakest[:5]
                ]
        result[name] = data
    return result


def progress(history):
    """Show each measured revision independently, including trials that were rejected."""
    results = []
    for row in history:
        views = {}
        for name, capture in row["captures"].items():
            if report := capture.get("reference_score"):
                worst = min(report["regions"], key=lambda r: min(r["shape"], r["color"]))
                views[name] = dict(
                    overall=report["overall"],
                    minimum=report["minimum"],
                    weakest=worst["name"],
                    line_ppm=report["registration"]["line_ppm"],
                    same_ppm=report["registration"]["same_ppm"],
                    changed_pixels=report["registration"]["changed_pixels"],
                    passed=report["passed"],
                )
        if views:
            results.append(dict(revision=row["id"], stage=row["stage"], views=views))
    return results
