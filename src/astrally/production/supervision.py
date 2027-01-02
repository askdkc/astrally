"""Run a host-pinned production. Workers never choose their inspector or acceptance policy."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import Field, model_validator

from astrally.docs import astra
from astrally.docs.production import agent_context, production_root
from astrally.harness.intent import assess
from astrally.harness.runner import locked
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json, sha256
from astrally.scripts.cel_law import tool_path, verify_program

from . import (
    ai_team,
    blender_gateway,
    gateway,
    live_sessions,
    project_resources,
    resource_review,
    studio_adapter,
    studio_job,
    transitions,
    visual,
)
from .board import write_once
from .gate_evidence import discover
from .gates import local

ROLES = ai_team.ROLES

Score = Annotated[int, Field(ge=0, le=1_000_000)]


class Plan(Record):
    version: Literal["astrally.supervise/1", "astrally.gateway/1"]
    task: str
    producer: Text
    review_key: Sha
    references: dict[Text, Sha]
    views: dict[Name, gateway.View] = Field(default_factory=dict)
    programs: dict[Name, Sha]
    profile: Literal["general", "head"]
    stages: dict[Name, dict[Text, Annotated[int, Field(gt=0, le=1_000_000)]]]
    target: str | None = None
    prior_task: str | None = None
    blender: dict[Text, Sha] | None = None
    slide_track: dict | None = None
    white_background: bool | None = None
    earring_vertices: list[int] | None = None
    studio: studio_job.Studio | None = None

    @model_validator(mode="after")
    def require_references(self):
        if self.studio and self.studio.layered_mouth and self.references:
            raise ValueError("Existing artwork cannot become a mouth underdrawing")
        if self.earring_vertices is not None and (
            not self.blender or len(self.earring_vertices) != 2 or min(self.earring_vertices) < 0
        ):
            raise ValueError("Require both earlobe anchors")
        if self.white_background and not self.blender:
            raise ValueError("White comparison requires a registered portrait")
        if self.studio and (
            self.version != gateway.VERSION
            or self.blender is not None
            or self.profile != "general"
            or self.stages != self.studio.stages()
            or list(self.stages) != list(self.studio.stages())
            or self.studio.timeline.keys() != self.views.keys()
            or any(v.stage is not None for v in self.views.values())
        ):
            raise ValueError("Incomplete studio production checks")
        if self.blender is not None and (
            not self.blender
            or set(self.views) != set(blender_gateway.ANGLES)
            or any(v.minimum < 980000 for v in self.views.values())
            or self.profile != "general"
            or self.stages != blender_gateway.thresholds(self.earring_vertices)
        ):
            raise ValueError("Incomplete Blender checks")
        if self.version == gateway.VERSION:
            if not self.views:
                raise ValueError("Gateway requires visual targets")
        elif not self.references or self.views:
            raise ValueError("Legacy supervision requires references without gateway views")
        return self


class PanelReview(Record):
    verdict: Literal["pass", "revise"]
    observation: Text


class Inspection(Record):
    evidence: Sha
    measurements: dict[Text, Score]
    diagnosis: Text
    technical_limit: bool = False
    panels: dict[Name, PanelReview] | None = None


def catalog():
    return astra.read_cards(
        production_root() / ".agents/skills/astra-workflows/references/workflows.md"
    )


def route(task):
    cards = catalog()
    matches = astra.search(cards, task)
    # No matching specialist does not authorize the maker to invent a procedure.
    return astra.select(cards, list(matches)[:2] or ["iterate"])


def head_stages():
    from astrally.face.head_check import ANCHORS, PARTS, VIEWS
    from astrally.face.regions import ORBIT, VISIBLE

    return {
        "base": dict(inventory=1000000, humanoit=1000000, template=1000000, mcp=1000000),
        "skull": dict(skull_volume=1000000, neck=1000000, anatomy=1000000),
        "hair": dict(hair_volume=1000000),
        "assembly": dict(
            ear_contact=1000000, root_attachment=1000000, **{f"layers.{v}": 1000000 for v in VIEWS}
        ),
        "whole": {
            f"{v}.{k}": 950000 if v in ("front", "oblique") else 900000
            for v in VIEWS
            for k in (
                ("subject", "head", "face") if v in ("front", "oblique") else ("subject", "head")
            )
        },
        "detail": {
            "conflict_free": 1000000,
            "reopened": 1000000,
            **{f"{v}.{k}.iou": 950000 for v, parts in PARTS.items() for k in parts},
            **{
                f"{v}.{k}.landmark": 950000
                for v, parts in PARTS.items()
                for k in parts
                if k in ANCHORS
            },
        },
        "texture": dict(uv=1000000, texture=1000000, material=1000000),
        "appearance": {
            **{f"{v}.{m}": 950000 for v in VISIBLE for m in ("silhouette", "foreground_rgb")},
            **{
                f"appearance.{v}.{k}.{m}": 950000
                for v, parts in VISIBLE.items()
                for k in parts
                for m in ("iou", "rgb", "ssim")
            },
            **{f"orbit.{i:02}": 1000000 for i in range(len(ORBIT))},
        },
    }


def policy(plan):
    stages = plan.stages
    if plan.profile == "head":
        fixed = head_stages()
        if stages and list(stages) != list(fixed):
            raise ValueError("Cannot remove or reorder head stages")
        for stage, checks in stages.items():
            for name, value in checks.items():
                if value < fixed[stage].get(name, 0):
                    raise ValueError("Cannot relax a head threshold")
                fixed[stage][name] = value
        stages = fixed
    if not stages or not all(stages.values()):
        raise ValueError("Every stage needs frozen measurements")
    names = [name for checks in stages.values() for name in checks]
    if len(names) != len(set(names)):
        raise ValueError("Use distinct check names across stages")
    return gateway.requirements(plan, stages) if getattr(plan, "views", None) else stages


def prove(stage, prior, limits, scores, lost, reviewed):
    if not limits or scores.keys() != limits.keys():
        raise ValueError("Missing or unexpected measurements")
    failed = sorted(k for k in limits if scores[k] < limits[k])
    tests = " ".join(f"(>= {scores[k]} {limits[k]})" for k in sorted(limits))
    claims = f"(= (= {len(failed)} 0) (and {tests}))"
    result, proof = transitions.evaluate(
        "advance", prior, stage, 1, len(failed), len(lost), int(reviewed), claims=claims
    )
    if result not in (0, 1):
        raise ValueError("Invalid transition")
    return bool(result), proof


def files(folder):
    result = {}

    def visit(directory, prefix):
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                info = entry.stat(follow_symlinks=False)
                name = prefix + entry.name
                if stat.S_ISDIR(info.st_mode):
                    visit(entry.path, name + "/")
                elif not stat.S_ISREG(info.st_mode):
                    raise ValueError("Linked or non-regular revision file")
                elif info.st_nlink != 1:
                    raise ValueError("Shared revision file")
                else:
                    result[name] = sha256(Path(entry.path))

    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Missing or linked revision")
    visit(folder, "")
    if folder.is_symlink() or not result or not any((folder / k).stat().st_size for k in result):
        raise ValueError("Missing or empty revision")
    return result


def invoke(program, folder, packet):
    # Only host launchers are executable. They must isolate their own workers.
    result = subprocess.run(
        [str(program)],
        cwd=folder,
        env={"PATH": tool_path()},
        input=json.dumps(packet, ensure_ascii=False, allow_nan=False),
        text=True,
        capture_output=True,
        timeout=3600,
        check=True,
    )
    return result.stdout


def strategy(state):
    selected, _ = transitions.evaluate(
        "strategy",
        int(bool(state["misses"])),
        max(state["misses"].values(), default=0),
        int(state["research"]),
        state["comparison"],
    )
    if not 0 < selected < len(transitions.ACTIONS):
        raise ValueError("Lispect blocked repair")
    return transitions.ACTIONS[selected]


def grant(state, routes, inventory):
    stage = state["stage"]
    prior = len(state["passed"])
    ready = int(
        bool(routes and inventory and all(a["status"] == "proved" for a in state["passed"]))
    )
    misses = max(state["misses"].values(), default=0)
    redesign = int(state["next"] == "independent_redesign")
    comparing = int(bool(state["comparison"]))
    program = f"""
(defthm authorize ((n i64)) (requires (= n {stage + 1}))
  (and (= (+ {prior} 1) n) (= {ready} 1)
       (or (= {comparing} 1) (< {misses} 3) (= {redesign} 1))))
"""
    return verify_program(program, 1, subject="supervised dispatch")


def choose_trial(state, row, accepted, proof):
    """Share comparison timing and the winning revision with read-only history review."""
    from astrally.core.rules import decide

    state["comparison"] = decide("comparison_trials_left", state["comparison"],
                                 row["strategy"] == "independent_redesign")
    scores = row["inspection"]["measurements"]
    if accepted and (
        not state["winner"] or all(scores[k] >= state["winner"]["scores"][k] for k in scores)
    ):
        state["winner"] = dict(id=row["id"], scores=scores, proof=proof)


def decision(state, row, thresholds, count):
    """No averaging or borrowing scores. Only an intact revision can replace the base."""
    from astrally.core.rules import decide

    scores = row["inspection"]["measurements"]
    if scores.keys() != thresholds.keys():
        raise ValueError("Incomplete inspection coverage")
    failed = {k for k in scores if scores[k] < thresholds[k]}
    best = state["scores"]
    lost = sorted(k for k in best if best[k] >= thresholds[k] > scores[k])
    review = row["review"]
    if review:
        failed.update("visual." + k for k, v in review["checks"].items() if v != "pass")
    accepted = not failed and review is not None and not row["inspection"]["technical_limit"]
    accepted, proof = prove(
        state["stage"] + 1, len(state["passed"]), thresholds, scores, lost, accepted
    )
    if row["digest"] in state["seen"]:
        raise ValueError("Duplicate revision cannot count as a repair")
    state["seen"].append(row["digest"])
    previous = state["misses"]
    if row["inspection"]["technical_limit"]:
        failed.add("technical_limit")
    if not review:
        failed.update(k for k in previous if k.startswith("visual."))
    # Losing another protected view is a failed repair, not a way to reset the issue.
    if lost:
        failed = set(previous) or failed
    state["misses"] = {k: previous.get(k, -1) + 1 for k in sorted(failed)}
    state["lost"] = lost
    state["lispect"] = proof
    state["research"] = row["inspection"]["technical_limit"]
    choose_trial(state, row, accepted, proof)
    # Compare the independent design, targeted fix and alternative from the same base.
    # Keep the diagnosis, but do not let a visual veto promote a higher-scoring
    # revision to the next maker's base.
    current = state["preferred"]
    improved = bool(current and any(scores[k] > current["scores"].get(k, -1) for k in scores))
    preserved = bool(
        current and all(scores.get(k, -1) >= value for k, value in current["scores"].items())
    )
    if decide("promote_repair", bool(lost), row["inspection"]["technical_limit"], bool(review),
              accepted, bool(current), improved, preserved):
        state["preferred"] = dict(id=row["id"], scores=scores)
    if not state["comparison"] and state["preferred"]:
        state.update(best=state["preferred"]["id"], scores=state["preferred"]["scores"])
    if state["winner"] and not state["comparison"]:
        winner = state["winner"]
        state["passed"].append(winner["proof"])
        state.update(
            best=winner["id"],
            accepted_base=winner["id"],
            scores=winner["scores"],
            lispect=winner["proof"],
            stage=state["stage"] + 1,
            misses={},
            research=False,
            winner=None,
            preferred=dict(id=winner["id"], scores=winner["scores"]),
            seen=[],
            lost=[],
        )
        done, state["finish_proof"] = transitions.evaluate(
            "finish", len(state["passed"]), count, state["comparison"]
        )
        if done == 1:
            state.update(status="candidate", next="director_review")
            return
    state["next"] = strategy(state)


def run(
    path,
    pin,
    root,
    programs,
    budget,
    *,
    require_gateway=False,
    portrait_edits=None,
    director_go=None,
    rig_go=None,
):
    path = path.resolve(strict=True)
    root = root.absolute()
    if root.resolve() != root or (budget is not None and budget < 1):
        raise ValueError("Invalid supervision directory or budget")
    from .host_policy import enforce, gateway_required

    job = (path, pin, root, transitions.POLICY_SHA256)
    isolated = enforce([path, root], job=job)
    if sha256(path) != pin:
        raise ValueError("Changed supervision plan")
    plan = Plan.model_validate(read_json(path))
    if (require_gateway or gateway_required()) and not plan.views:
        raise ValueError("agent gateway requires an astrally.gateway/1 plan")
    if plan.views and not isolated:
        raise ValueError("Register the gateway plan with astrally init before production")

    def authorize():
        if enforce([path, root], job=job) != isolated:
            raise ValueError("Host registration changed during supervision")

    return _run_pinned(
        path,
        pin,
        root,
        plan,
        programs,
        budget,
        authorize,
        isolated=isolated,
        portrait_edits=portrait_edits,
        director_go=director_go,
        rig_go=rig_go,
    )


def _run_pinned(
    path,
    pin,
    root,
    plan,
    programs,
    budget,
    authorize,
    *,
    isolated,
    portrait_edits=None,
    director_go=None,
    rig_go=None,
):
    authorize()
    intent = assess(
        plan.task, operation="production", target=plan.target, prior_task=plan.prior_task
    )
    if not intent["dispatch"] or intent["review_required"]:
        raise ValueError("Director preflight blocked production")
    stages = policy(plan)
    if any(str(Path(k)) != k or k == "." for k in plan.references):
        raise ValueError("Noncanonical reference path")
    if programs is None:
        if not plan.views:
            raise ValueError("Automatic roles require a gateway plan")
        worker = blender_gateway.Worker if plan.blender else ai_team.Worker
        programs = {k: worker(k, plan.task, plan.review_key) for k in ROLES}
        if plan.studio:
            programs = {
                k: studio_adapter.Worker(k, plan.task, plan.review_key, plan.studio) for k in ROLES
            }
    else:
        if plan.blender or plan.studio:
            raise ValueError("Use registered Blender team")
        programs = {k: p.resolve(strict=True) for k, p in programs.items()}
    if set(programs) != set(ROLES) or len(set(plan.programs.values())) != len(ROLES):
        raise ValueError("Require distinct host workers")
    routes = route(plan.task)
    context = agent_context()
    inventory = discover(path.parent)
    binding = dict(
        plan=pin,
        workflows=routes,
        order=list(stages),
        stages=stages,
        guidance=fingerprint(context),
        inventory=fingerprint(inventory),
        resources=sha256(Path(project_resources.__file__)),
        resource_review=sha256(Path(resource_review.__file__)),
        policy=sha256(Path(__file__)),
        transitions=sha256(Path(transitions.__file__)),
        visual=sha256(Path(visual.__file__)),
        workflow_sha256=transitions.POLICY_SHA256,
    )

    if plan.views:
        binding["gateway"] = gateway.sources()
    if plan.studio:
        binding["studio"] = studio_job.sources(plan.studio)
        binding["signed_production"] = studio_job.signed_inputs(path.parent, plan)

    if isolated:
        from . import host_isolation

        binding["sandbox"] = sha256(Path(host_isolation.__file__))

    review = resource_review.inputs(path.parent)
    review.require_inputs(path.parent, plan.references)
    if plan.studio and plan.studio.kind == "character" and plan.studio.artwork:
        lock = plan.studio.artwork.check()
        design = studio_job.character_board(lock).board
        panels = {p.id: p for p in design.panels}
        expected = {plan.views[key].reference: panels[key].image.sha256 for key in plan.views}
        if expected != plan.references:
            raise ValueError("Gateway targets must match the approved sheet")
        review.require_inputs(lock.parent, {p.image.file: p.image.sha256 for p in design.panels})

    baseline = None
    decision_pin = None

    def check():
        if plan.studio:
            plan.studio.check()
            if decision_pin and sha256(local(root, "director-go.json")) != decision_pin:
                raise ValueError("Changed director decision")
        if plan.blender:
            blender_gateway.check_inputs(path.parent, plan)
        authorize()
        if (
            (isolated and sha256(Path(host_isolation.__file__)) != binding["sandbox"])
            or (plan.views and gateway.sources() != binding["gateway"])
            or (
                baseline
                and (
                    files(root / "board/work") != baseline["references"]
                    or read_json(local(root / "board", "pins.json")) != baseline["references"]
                    or fingerprint(read_json(local(root / "board", "lock.json")))
                    != baseline["lock_sha256"]
                )
            )
            or sha256(path) != pin
            or any(sha256(local(path.parent, k)) != v for k, v in plan.references.items())
            or ai_team.program_pins(programs) != plan.programs
            or fingerprint(agent_context()) != binding["guidance"]
            or discover(path.parent) != inventory
            or sha256(Path(project_resources.__file__)) != binding["resources"]
            or sha256(Path(resource_review.__file__)) != binding["resource_review"]
            or resource_review.inputs(path.parent) != review
            or route(plan.task) != routes
            or sha256(transitions.POLICY) != binding["workflow_sha256"]
            or sha256(Path(transitions.__file__)) != binding["transitions"]
            or sha256(Path(__file__)) != binding["policy"]
            or sha256(Path(visual.__file__)) != binding["visual"]
        ):
            raise ValueError("Changed contract, references, inventory, worker or guard")

    check()
    root.parent.mkdir(parents=True, exist_ok=True)
    with locked(root):
        contract = root / "contract.json"
        if not contract.exists():
            if set(root.iterdir()) != {root / "lock"}:
                raise ValueError("Missing supervision contract")
            write_once(contract, binding)
        if read_json(contract) != binding or contract.is_symlink():
            raise ValueError("Changed supervision contract")
        if plan.studio and plan.studio.drafting:
            from .studio_master import prepare

            if director_go or rig_go:
                raise ValueError("Design drafts cannot authorize production")
            return prepare(root, path.parent, plan, binding, review, check, budget=budget)
        if plan.views:
            baseline = gateway.prepare(
                root, path.parent, plan, binding, programs, check, review, context
            )
        if plan.studio and plan.studio.kind in ("character", "film"):
            decision_pin = studio_job.approval(root, plan, baseline, director_go)
            if not decision_pin:
                return dict(
                    status="awaiting_go",
                    next="director_board_review",
                    quality_board=baseline,
                    accepted_base=None,
                    certified=False,
                    art_approved=False,
                )
            if plan.studio.artwork:
                from .studio_character import prepare

                evidence = prepare(plan.studio, root)
                pre = root / "character-preflight.json"
                if not pre.exists():
                    write_once(pre, evidence)
                if read_json(local(root, pre.name)) != evidence:
                    raise ValueError("Changed live character preflight")
        # Bind the full catalog, but expose project files only through the
        # verified reference copy and the last winning stage.
        rejected = review.rejected
        worker_inventory = {
            k: v for k, v in inventory.items() if not k.startswith("project/") and v not in rejected
        }
        return drive(
            root,
            plan,
            stages,
            programs,
            check,
            binding,
            worker_inventory,
            context,
            path.parent,
            budget,
            baseline,
            portrait_edits,
            rig_go,
        )


def limits(stages, position):
    return {k: v for checks in list(stages.values())[: position + 1] for k, v in checks.items()}


def challenge(plan, row):
    checks = ["whole", "artistic_quality", "naturalness", "reference_fidelity"]
    if plan.profile == "head":
        checks += ["identity", "anatomy"]
    if plan.studio and row["stage"] in ("preview", "cut"):
        checks += ["motion", "cinematography", "temporal_consistency"]
    if plan.studio and plan.studio.artwork:
        checks += ["identity", "anatomy"]
        if row["stage"] != "sculpt":
            checks.append("rig")
        if plan.studio.kind == "character":
            checks += ["construction", "topology_readability"]
            if row["stage"] != "sculpt":
                checks += ["smile", "run", "wave"]
        if plan.studio.scratch:
            checks += ["cel_readability", "surface_flow", "relighting", "costume_fit"]
    if plan.views:
        checks += ["reopened", *("view." + name for name in row["captures"])]
        if gateway.layer_order(plan):
            checks.append("layer_composite")
    # Bind the entire chain and independent measurements without revealing scores.
    receipt = fingerprint(
        {k: v for k, v in row.items() if k not in ("review", "sessions", "execution")}
    )
    request = visual.request(row["stage"], receipt, row["digest"], row["files"], checks)
    if plan.views:
        request["views"] = {name: plan.views[name].reference for name in row["captures"]}
        if order := gateway.layer_order(plan):
            request["layer_order"] = order
    return request


def authenticate_review(plan, request, answer):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(answer, dict):
        raise ValueError("Missing independent review")
    review = answer.copy()
    signature = review.pop("signature", None)
    visual.validate(request, review, plan.producer)
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(plan.review_key))
    try:
        key.verify(bytes.fromhex(signature), ("astrally.visual/1 " + fingerprint(review)).encode())
    except (TypeError, ValueError, InvalidSignature) as exc:
        raise ValueError("Invalid independent review signature") from exc


def copy_references(inputs, folder, refs):
    for key in refs:
        dest = folder / "references" / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local(inputs, key), dest)
    if files(folder / "references") != refs:
        raise ValueError("Changed copied references")


def build(root, inputs, plan, programs, header, packet, check, *, isolated, previous=None):
    """Checkpoint the immutable candidate before inspection. A crash retries only open work."""
    pending = root / "pending"
    if not pending.exists():
        with TemporaryDirectory(prefix="astrally-build-") as temp:
            # macOS can return /var/... for a directory under /private/var.
            # Canonicalize only our own root before checking individual inputs.
            trial = Path(temp).resolve(strict=True)
            copy_references(root / "board/work" if plan.views else inputs, trial, plan.references)
            # Point both creators at their actual, verified copies. Never scan the host
            # project or send unselected filenames to the independent designer.
            review = resource_review.inputs(inputs)
            review.require_inputs(trial / "references", plan.references)
            packet["project_resources"] = dict(
                root="references",
                **project_resources.inventory(
                    trial / "references", review=review, pinned=plan.references
                ),
            )
            for key, pin in packet["project_resources"]["linked_references"].items():
                stage = review.decisions[pin].stage
                by_stage = packet["project_resources"].setdefault("reviewed_by_stage", {})
                by_stage.setdefault(stage, []).append(key)
            work = trial / "work"
            work.mkdir()
            role = "designer" if header["strategy"] == "independent_redesign" else "maker"
            if role == "maker" and header["base"]:
                base = root / header["base"] / "work"
                if review.rejected:
                    review.require_inputs(base, files(base))
                shutil.copytree(base, trial / "base")
            if "repair_from" in header:
                from .studio_character import copy_comparison

                if role != "maker" or previous["id"] != header["repair_from"]:
                    raise ValueError("Changed character repair source")
                copy_comparison(root, trial, previous)
                packet["repair"] = dict(
                    revision=previous["id"],
                    differences=previous["character_check"]["panels"],
                    observations=previous["inspection"]["panels"],
                )
            if isolated:
                ai_team.worker_run(programs[role], trial, packet, writable=True)
            else:
                invoke(programs[role], trial, packet)
            check()
            pins = files(work)
            with TemporaryDirectory(dir=root, prefix=".commit-") as directory:
                dest = Path(directory) / "pending"
                dest.mkdir()
                shutil.copytree(work, dest / "work")
                request = dict(header=header, files=pins)
                if live_sessions.required(plan):
                    request["sessions"] = live_sessions.seal(
                        plan, fingerprint(pins), packet["_sessions"]
                    )
                write_once(dest / "request.json", request)
                dest.rename(pending)
    saved = read_json(local(pending, "request.json"))
    if saved["header"] != header or files(pending / "work") != saved["files"]:
        raise ValueError("Changed pending work")
    return pending, saved["files"]


def inspect(plan, inputs, program, folder, row, packet):
    # No prior work, producer scripts, diagnosis or intermediate notes in the review directory.
    with TemporaryDirectory(prefix="astrally-check-") as temp:
        trial = Path(temp).resolve(strict=True)
        if inputs is not None:
            copy_references(inputs, trial, plan.references)
        shutil.copytree(folder / "work", trial / "work")
        if files(trial / "work") != row["files"]:
            raise ValueError("Changed inspection input")
        if "captures" in row:
            shutil.copytree(folder / "captures", trial / "captures")
            if row["captures"] and files(trial / "captures") != {
                k: v["capture"] for k, v in row["captures"].items()
            }:
                raise ValueError("Changed inspection captures")
        if "sandbox" in row:
            result = ai_team.worker_run(program, trial, packet, writable=False)
        else:
            result = invoke(program, trial, packet)
        if live_sessions.required(plan) and "_sessions" in packet:
            row["sessions"].extend(packet["_sessions"])
        if files(trial / "work") != row["files"] or (
            inputs is not None and files(trial / "references") != plan.references
        ):
            raise ValueError("Changed inspection evidence")
        return result


def inspect_revision(plan, references, inspector, folder, row, thresholds, check):
    if plan.blender:
        check()
        return blender_gateway.inspect(folder, plan, row)
    request = dict(
        stage=row["stage"],
        references=plan.references,
        evidence=row["digest"],
        thresholds=thresholds,
    )
    if plan.views:
        views = gateway.views(plan, thresholds)
        # Reopen the work in a separate process without the reference pixels.
        capture = dict(
            operation="capture", stage=row["stage"], evidence=row["digest"], views=list(views)
        )
        images = read_captures(plan, inspector, folder, row, capture) if views else {}
        check()
        row["captures"] = gateway.save_captures(folder, images, views)
        request.update(
            operation="measure",
            views=views,
            thresholds={k: v for k, v in thresholds.items() if not k.startswith(gateway.OWNED)},
        )
    measured = Inspection.model_validate_json(
        inspect(plan, references, inspector, folder, row, request)
    )
    if (
        measured.evidence != row["digest"]
        or measured.measurements.keys() != request["thresholds"].keys()
    ):
        raise ValueError("Stale or incomplete inspection, or gateway score override")
    measured.measurements.update(gateway.measurements(row.get("captures", {})))
    if plan.studio and plan.studio.kind == "character":
        from .studio_character import prove_panels

        row["character_check"] = prove_panels(plan, folder, row["captures"], measured)
    return measured


def read_captures(plan, inspector, folder, row, request):
    data = json.loads(inspect(plan, None, inspector, folder, row, request))
    if (
        not isinstance(data, dict)
        or set(data) != {"captures", "evidence"}
        or data["evidence"] != row["digest"]
    ):
        raise ValueError("Stale or missing inspector captures")
    return data["captures"]


def validate_row(plan, folder, row, header, thresholds):
    if (
        folder.is_symlink()
        or any(row.get(k) != v for k, v in header.items())
        or files(folder / "work") != row["files"]
        or fingerprint(row["files"]) != row["digest"]
    ):
        raise ValueError("Changed revision evidence")
    if plan.blender:
        if fingerprint(files(folder / "measurement")) != row["measurement"]:
            raise ValueError("Changed Blender evidence")
        report = read_json(local(folder / "measurement", "scores.json"))
        if report["evidence"] != row["digest"] or any(
            row["inspection"]["measurements"][k] != v for k, v in report["scores"].items()
        ):
            raise ValueError("Changed Blender scores")
    if live_sessions.required(plan):
        calls = row["sessions"]
        expected = [
            "designer" if row["strategy"] == "independent_redesign" else "maker",
            "inspector",
        ]
        if row["review"] is not None:
            expected.append("reviewer")
        if row["execution"]["calls"] != calls:
            raise ValueError("Changed live sessions")
        if plan.studio.kind == "character" and any(
            call.get("panel_inputs", {}).get("status") != "proved" for call in calls
        ):
            raise ValueError("Missing Lispect character session coverage")
        live_sessions.verify(
            plan,
            row["execution"],
            fingerprint({k: v for k, v in row.items() if k not in ("execution", "sessions")}),
            expected,
        )
    measured = Inspection.model_validate(row["inspection"])
    if measured.evidence != row["digest"] or measured.measurements.keys() != thresholds.keys():
        raise ValueError("Stale or incomplete inspection")
    if plan.views:
        captures = gateway.measure(folder, gateway.views(plan, thresholds))
        if captures != row["captures"] or any(
            measured.measurements[k] != v for k, v in gateway.measurements(captures).items()
        ):
            raise ValueError("Changed gateway comparison")
        if plan.studio and plan.studio.kind == "character":
            from .studio_character import prove_panels

            if prove_panels(plan, folder, captures, measured) != row.get("character_check"):
                raise ValueError("Changed character inspection proof")
    if row["review"] is not None:
        authenticate_review(plan, challenge(plan, row), row["review"])
    elif not measured.technical_limit and all(
        measured.measurements[k] >= v for k, v in thresholds.items()
    ):
        raise ValueError("Missing independent review")


def drive(
    root,
    plan,
    stages,
    programs,
    check,
    binding,
    inventory,
    context,
    inputs,
    budget,
    baseline,
    portrait_edits=None,
    rig_go=None,
):
    original_plan = plan
    references = inputs
    if baseline:
        references = root / "board/work"
        plan = plan.model_copy(update={"references": baseline["references"]})
    state = dict(
        stage=0,
        passed=[],
        best=None,
        accepted_base=None,
        scores={},
        misses={},
        seen=[],
        lost=[],
        comparison=0,
        research=False,
        winner=None,
        preferred=None,
        status="pending",
        next="baseline",
        certified=False,
        art_approved=False,
    )
    if baseline:
        state["quality_board"] = baseline
    prior = fingerprint(binding)
    history = []
    saved = sorted(root.glob("r[0-9]*"))
    while True:
        idx = len(history)
        if state["status"] == "candidate" or (idx >= len(saved) and budget == 0):
            if idx < len(saved):
                raise ValueError("Unexpected extra revision")
            check()
            if baseline and gateway.board(root, original_plan, binding) != baseline:
                raise ValueError("Changed quality board")
            for item in history:
                revision = root / item["id"]
                if (
                    baseline
                    and item["captures"]
                    and files(revision / "captures")
                    != {k: v["capture"] for k, v in item["captures"].items()}
                ):
                    raise ValueError("Changed saved captures")
                if files(revision / "work") != item["files"] or fingerprint(
                    read_json(local(revision, "result.json"))
                ) != fingerprint(item):
                    raise ValueError("Changed saved revision during supervision")
            state["history_sha256"] = prior
            if baseline and (progress := gateway.progress(history)):
                state["reference_scores"] = progress
            if state["status"] == "candidate":
                review = resource_review.inputs(inputs)
                if review.rejected:
                    best = root / state["best"] / "work"
                    review.require_inputs(best, files(best))
            return state
        name = f"r{idx:06}"
        if not history:
            state["next"] = strategy(state)
        position = state["stage"]
        if plan.profile == "head":
            selected, _ = transitions.evaluate("head-stage", len(state["passed"]))
            if selected != position + 1:
                raise ValueError("Lispect blocked head stage")
            position = selected - 1
        stage = list(stages)[position]
        thresholds = limits(stages, state["stage"])
        folder = root / name
        header = dict(
            id=name,
            stage=stage,
            strategy=state["next"],
            previous=prior,
            # A partial score protects measurements but never supplies artwork.
            base=state["accepted_base"],
            dispatch=grant(state, binding["workflows"], inventory),
        )
        if (
            plan.studio
            and plan.studio.kind == "character"
            and history
            and history[-1]["stage"] == stage
            and state["next"] != "independent_redesign"
        ):
            header["repair_from"] = history[-1]["id"]
        if baseline:
            header["quality_board"] = fingerprint(baseline)
            if plan.studio and plan.studio.kind in ("film", "character"):
                header["director_go"] = sha256(local(root, "director-go.json"))
                if plan.studio.artwork:
                    header["character_preflight"] = sha256(local(root, "character-preflight.json"))
        if plan.studio and plan.studio.scratch and stage == "rig":
            base = root / header["base"] / "work"
            pin = fingerprint(files(base))
            receipt = studio_job.approval(root, plan, dict(lock_sha256=pin), rig_go, rig=True)
            if not receipt:
                if idx < len(saved) or (root / "pending").exists():
                    raise ValueError("Missing approval of the sculpt and rig limits")
                return dict(
                    **{**state, "status": "awaiting_rig_go", "next": "review_rig_limits"},
                    rig_go_sha256=pin,
                    rig_plan=str(base / "recipe.json"),
                )
            header["rig_go"] = receipt
        if "sandbox" in binding:
            header["sandbox"] = binding["sandbox"]
        if idx < len(saved):
            if saved[idx] != folder:
                raise ValueError("Changed supervision history")
            row = read_json(local(folder, "result.json"))
            validate_row(plan, folder, row, header, thresholds)
            decision(state, row, thresholds, len(stages))
        else:
            check()
            if (
                plan.studio
                and stage in ("preview", "cut")
                and history
                and history[-1]["stage"] == stage
            ):
                # The approved base is immutable. A new scene must pass the keyframe review again.
                state.update(next="revise_scene", history_sha256=prior)
                return state
            packet = dict(
                task=plan.task,
                references=plan.references,
                stage=stage,
                strategy=state["next"],
                thresholds=thresholds,
            )
            if baseline:
                packet["views"] = gateway.views(plan, thresholds)
                if history and state["next"] != "independent_redesign":
                    packet["comparisons"] = gateway.feedback(
                        history[-1]["captures"],
                        history[-2]["captures"] if len(history) > 1 else None,
                    )
            if state["next"] != "independent_redesign":
                packet.update(
                    trial=idx,
                    agent_context=context,
                    inventory=inventory,
                    workflows=binding["workflows"],
                    issues=state["misses"],
                    diagnosis=history[-1]["inspection"]["diagnosis"] if history else None,
                    findings=history[-1]["review"] if history else None,
                )
                if "repair_from" in header:
                    packet["regressions"] = state["lost"]
            if plan.studio and plan.studio.scratch:
                packet["reconstruction"] = read_json(local(root, "character-preflight.json"))[
                    "reconstruction"
                ]
            if plan.blender:
                if idx and not portrait_edits and not (root / "pending").exists():
                    state["history_sha256"] = prior
                    return state
                if not idx and portrait_edits:
                    raise ValueError("Measure bound baseline first")
                source = read_json(inputs / "portrait/registration.json")["source"]
                packet["blender_model"] = local(inputs / "portrait", source["file"])
                packet["blender_edits"] = portrait_edits
            pending, pins = build(
                root,
                inputs,
                plan,
                programs,
                header,
                packet,
                check,
                isolated="sandbox" in binding,
                previous=history[-1] if history else None,
            )
            digest = fingerprint(pins)
            row = dict(**header, files=pins, digest=digest, review=None)
            if live_sessions.required(plan):
                saved_calls = read_json(local(pending, "request.json"))["sessions"]
                role = "designer" if header["strategy"] == "independent_redesign" else "maker"
                live_sessions.verify(plan, saved_calls, digest, [role])
                row["sessions"] = list(saved_calls["calls"])
            measured = inspect_revision(
                plan, references, programs["inspector"], pending, row, thresholds, check
            )
            row["inspection"] = measured.model_dump(exclude_none=True)
            if not measured.technical_limit and all(
                measured.measurements[k] >= v for k, v in thresholds.items()
            ):
                check()
                row["review"] = json.loads(
                    inspect(
                        plan, references, programs["reviewer"], pending, row, challenge(plan, row)
                    )
                )
            check()
            if live_sessions.required(plan):
                row["execution"] = live_sessions.seal(
                    plan,
                    fingerprint({k: v for k, v in row.items() if k != "sessions"}),
                    row["sessions"],
                )
            validate_row(plan, pending, row, header, thresholds)
            decision(state, row, thresholds, len(stages))
            with TemporaryDirectory(dir=root) as tmp:
                file = Path(tmp) / "result.json"
                write_once(file, row)
                file.replace(pending / "result.json")
            pending.rename(folder)
            if budget is not None:
                budget -= 1
        prior = fingerprint(row)
        history.append(row)


def command(args):
    try:
        if args.action == "policy":
            from .host_policy import gateway_required, status

            proof = verify_program(transitions.source(), 7, subject="workflow policy")
            print(
                json.dumps(
                    dict(
                        workflow_sha256=transitions.POLICY_SHA256,
                        lispect=proof,
                        host=status(),
                        gateway_required=gateway_required(),
                        automatic_roles=list(ROLES),
                        automatic_engines=["still", "blender", "character", "film"],
                        gateway=verify_program(gateway.LAW, 1, subject="quality board"),
                        tools=transitions.TOOLS,
                        actions=transitions.ACTIONS,
                        workflows=list(catalog()),
                        head_stages=head_stages(),
                        certified=False,
                    ),
                    indent=2,
                )
            )
            return 0
        programs = {k: getattr(args, k) for k in ROLES if getattr(args, k) is not None}
        if programs and set(programs) != set(ROLES):
            raise ValueError("Supply all four adapters together or use the automatic team")
        result = run(
            args.plan,
            args.pin,
            args.out,
            programs or None,
            args.budget,
            require_gateway=args.action == "gateway",
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "candidate" else 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="blocked", certified=False, error=str(exc))), file=sys.stderr)
        return 2


def register(actions: argparse._SubParsersAction):
    actions.add_parser(
        "policy", help="Verify and inspect the installed Lispect workflow"
    ).set_defaults(func=command)
    for name, help_text in (
        ("supervise", "Resume a host-controlled production with independent inspection"),
        ("gateway", "Enforce a reviewed visual baseline on a registered production"),
    ):
        _register_job(actions.add_parser(name, help=help_text), manual=name == "supervise")


def _register_job(parser, *, manual):
    parser.add_argument("plan", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pin", required=True)
    for role in ROLES:
        parser.add_argument(f"--{role}", type=Path, required=manual, help="Trusted host launcher")
    parser.add_argument("--budget", type=int, help="Yield pending work after N verified trials")
    parser.set_defaults(func=command)
