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

from pydantic import Field

from astrally.docs import astra
from astrally.docs.production import agent_context, production_root
from astrally.harness.intent import assess
from astrally.harness.runner import locked
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json, sha256
from astrally.scripts.cel_law import tool_path, verify_program

from . import project_resources, resource_review, transitions, visual
from .board import write_once
from .gate_evidence import discover
from .gates import local

ROLES = ("maker", "inspector", "designer", "reviewer")

Score = Annotated[int, Field(ge=0, le=1_000_000)]


class Plan(Record):
    version: Literal["astrally.supervise/1"]
    task: str
    producer: Text
    review_key: Sha
    references: dict[Text, Sha] = Field(min_length=1)
    programs: dict[Name, Sha]
    profile: Literal["general", "head"]
    stages: dict[Name, dict[Text, Annotated[int, Field(gt=0, le=1_000_000)]]]
    target: str | None = None
    prior_task: str | None = None


class Inspection(Record):
    evidence: Sha
    measurements: dict[Text, Score]
    diagnosis: Text
    technical_limit: bool = False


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
    return stages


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
    if state["comparison"]:
        state["comparison"] -= 1
    elif row["strategy"] == "independent_redesign":
        state["comparison"] = 2
    scores = row["inspection"]["measurements"]
    if accepted and (
        not state["winner"] or all(scores[k] >= state["winner"]["scores"][k] for k in scores)
    ):
        state["winner"] = dict(id=row["id"], scores=scores, proof=proof)


def decision(state, row, thresholds, count):
    """No averaging or borrowing scores. Only an intact revision can replace the base."""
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
    if not lost and not row["inspection"]["technical_limit"] and (not review or accepted):
        current = state["preferred"]
        if not current or (
            any(scores[k] > current["scores"].get(k, -1) for k in scores)
            and all(scores[k] >= current["scores"][k] for k in current["scores"])
        ):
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


def run(path, pin, root, programs, budget):
    path = path.resolve(strict=True)
    root = root.absolute()
    if root.resolve() != root or (budget is not None and budget < 1):
        raise ValueError("Invalid supervision directory or budget")
    from .host_policy import enforce

    job = (path, pin, root, transitions.POLICY_SHA256)
    isolated = enforce([path, root], job=job)
    if sha256(path) != pin:
        raise ValueError("Changed supervision plan")
    plan = Plan.model_validate(read_json(path))
    intent = assess(
        plan.task, operation="production", target=plan.target, prior_task=plan.prior_task
    )
    if not intent["dispatch"] or intent["review_required"]:
        raise ValueError("Director preflight blocked production")
    stages = policy(plan)
    if any(str(Path(k)) != k or k == "." for k in plan.references):
        raise ValueError("Noncanonical reference path")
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

    if isolated:
        from . import host_isolation

        binding["sandbox"] = sha256(Path(host_isolation.__file__))

    review = resource_review.inputs(path.parent)
    review.require_inputs(path.parent, plan.references)

    def check():
        if enforce([path, root], job=job) != isolated:
            raise ValueError("Host registration changed during supervision")
        if (
            (isolated and sha256(Path(host_isolation.__file__)) != binding["sandbox"])
            or sha256(path) != pin
            or any(sha256(local(path.parent, k)) != v for k, v in plan.references.items())
            or {k: sha256(v) for k, v in programs.items()} != plan.programs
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
        )


def limits(stages, position):
    return {k: v for checks in list(stages.values())[: position + 1] for k, v in checks.items()}


def challenge(plan, row):
    checks = ["whole", "artistic_quality", "naturalness", "reference_fidelity"]
    if plan.profile == "head":
        checks += ["identity", "anatomy"]
    # Bind the entire chain and independent measurements without revealing scores.
    receipt = fingerprint({k: v for k, v in row.items() if k != "review"})
    return visual.request(row["stage"], receipt, row["digest"], row["files"], checks)


def authenticate(plan, row):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(row["review"], dict):
        raise ValueError("Missing independent review")
    review = row["review"].copy()
    signature = review.pop("signature", None)
    visual.validate(challenge(plan, row), review, plan.producer)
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


def build(root, inputs, plan, programs, header, packet, check, *, isolated):
    """Checkpoint the immutable candidate before inspection. A crash retries only open work."""
    pending = root / "pending"
    if not pending.exists():
        with TemporaryDirectory(prefix="astrally-build-") as temp:
            trial = Path(temp)
            copy_references(inputs, trial, plan.references)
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
            if isolated:
                from .host_isolation import isolated_run

                isolated_run(programs[role], trial, packet, writable=True)
            else:
                invoke(programs[role], trial, packet)
            check()
            pins = files(work)
            with TemporaryDirectory(dir=root, prefix=".commit-") as directory:
                dest = Path(directory) / "pending"
                dest.mkdir()
                shutil.copytree(work, dest / "work")
                write_once(dest / "request.json", dict(header=header, files=pins))
                dest.rename(pending)
    saved = read_json(local(pending, "request.json"))
    if saved["header"] != header or files(pending / "work") != saved["files"]:
        raise ValueError("Changed pending work")
    return pending, saved["files"]


def inspect(plan, inputs, program, folder, row, packet):
    # No prior work, producer scripts, diagnosis or intermediate notes in the review directory.
    with TemporaryDirectory(prefix="astrally-check-") as temp:
        trial = Path(temp)
        copy_references(inputs, trial, plan.references)
        shutil.copytree(folder / "work", trial / "work")
        if files(trial / "work") != row["files"]:
            raise ValueError("Changed inspection input")
        if "sandbox" in row:
            from .host_isolation import isolated_run

            result = isolated_run(program, trial, packet, writable=False)
        else:
            result = invoke(program, trial, packet)
        if files(trial / "work") != row["files"] or files(trial / "references") != plan.references:
            raise ValueError("Changed inspection evidence")
        return result


def validate_row(plan, folder, row, header, thresholds):
    if (
        folder.is_symlink()
        or any(row.get(k) != v for k, v in header.items())
        or files(folder / "work") != row["files"]
        or fingerprint(row["files"]) != row["digest"]
    ):
        raise ValueError("Changed revision evidence")
    measured = Inspection.model_validate(row["inspection"])
    if measured.evidence != row["digest"] or measured.measurements.keys() != thresholds.keys():
        raise ValueError("Stale or incomplete inspection")
    if row["review"] is not None:
        authenticate(plan, row)
    elif not measured.technical_limit and all(
        measured.measurements[k] >= v for k, v in thresholds.items()
    ):
        raise ValueError("Missing independent review")


def drive(root, plan, stages, programs, check, binding, inventory, context, inputs, budget):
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
    prior = fingerprint(binding)
    history = []
    saved = sorted(root.glob("r[0-9]*"))
    while True:
        idx = len(history)
        if state["status"] == "candidate" or (idx >= len(saved) and budget == 0):
            if idx < len(saved):
                raise ValueError("Unexpected extra revision")
            check()
            for item in history:
                revision = root / item["id"]
                if files(revision / "work") != item["files"] or fingerprint(
                    read_json(local(revision, "result.json"))
                ) != fingerprint(item):
                    raise ValueError("Changed saved revision during supervision")
            state["history_sha256"] = prior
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
            packet = dict(
                task=plan.task,
                references=plan.references,
                stage=stage,
                strategy=state["next"],
                thresholds=thresholds,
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
            pending, pins = build(
                root, inputs, plan, programs, header, packet, check, isolated="sandbox" in binding
            )
            digest = fingerprint(pins)
            row = dict(**header, files=pins, digest=digest, review=None)
            measured = Inspection.model_validate_json(
                inspect(
                    plan,
                    inputs,
                    programs["inspector"],
                    pending,
                    row,
                    dict(
                        stage=stage,
                        references=plan.references,
                        evidence=digest,
                        thresholds=thresholds,
                    ),
                )
            )
            if measured.evidence != digest or measured.measurements.keys() != thresholds.keys():
                raise ValueError("Stale or incomplete inspection")
            row["inspection"] = measured.model_dump()
            if not measured.technical_limit and all(
                measured.measurements[k] >= v for k, v in thresholds.items()
            ):
                check()
                row["review"] = json.loads(
                    inspect(plan, inputs, programs["reviewer"], pending, row, challenge(plan, row))
                )
            check()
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
            from .host_policy import status

            proof = verify_program(transitions.source(), 7, subject="workflow policy")
            print(
                json.dumps(
                    dict(
                        workflow_sha256=transitions.POLICY_SHA256,
                        lispect=proof,
                        host=status(),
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
        result = run(
            args.plan, args.pin, args.out, {k: getattr(args, k) for k in ROLES}, args.budget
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
    parser = actions.add_parser(
        "supervise", help="Resume a host-controlled production with independent inspection"
    )
    parser.add_argument("plan", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pin", required=True)
    for role in ROLES:
        parser.add_argument(f"--{role}", type=Path, required=True, help="Trusted host launcher")
    parser.add_argument("--budget", type=int, help="Yield pending work after N verified trials")
    parser.set_defaults(func=command)
