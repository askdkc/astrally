"""Signed face substeps inside the existing strict 3D production chain."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

from astrally.movie.project import fingerprint, read_json, sha256
from astrally.production import gates
from astrally.production.board import write_once

from . import gate
from .workflow_evidence import Evidence, measure
from .workflow_policy import GROUPS, PHASES, STAGE, plan, roles
from .workflow_proof import prove


def preflight(root, humanoit):
    args = argparse.Namespace(
        source=root / "production.json",
        output=None,
        audio=None,
        models=None,
        humanoit=None,
        workflow=dict(humanoit=humanoit),
    )
    return asyncio.run(gate.connect(args))


def messages(payload):
    return {
        role: f"astrally.face-creation/1 {role} {fingerprint(payload)}"
        for role in roles(payload["phase"])
    }


def pin(root, name, pins):
    path = gates.local(root, name)
    digest = sha256(path)
    if pins.setdefault(path, digest) != digest:
        raise ValueError(f"Changed face input: {name}")
    return path


def group(root, intent, trust, actor, parent, prior, through, pins, *, draft=False):
    """Start at a verified production receipt and replay this group's signed prefix."""
    policy = intent.cast[actor].face
    cycles = {}
    seen = set()
    inspected = set()
    previous = parent
    stage = STAGE[through]
    for n in GROUPS[stage]:
        base = f"faces/{actor}/{n:02}"
        path = pin(root, base + ".json", pins)
        doc = Evidence.model_validate(read_json(path))
        if doc.phase != PHASES[n - 1]:
            raise ValueError(f"Expected face phase {n}: {PHASES[n - 1]}")
        paths = {key: pin(root, name, pins) for key, name in doc.files.items()}
        files = {key: pins[p] for key, p in paths.items()}
        if files.get("source") != doc.source_sha256 or paths["source"].suffix != ".blend":
            raise ValueError(f"Wrong Blender revision for face phase {n}")
        if n == 1:
            recorded = read_json(paths["preflight"])
            if fingerprint(recorded) != fingerprint(preflight(root, policy.humanoit)):
                raise ValueError("Changed MCP, Humanoit or Lispect preflight")
        if n == 3:
            cycles = paths
        if n == 4 and pins[cycles["source"]] != doc.source_sha256:
            raise ValueError("Compare Metal against the same Cycles source")
        checks, worst = measure(n, doc, paths, intent, policy, cycles, seen)
        proof = prove(n, prior, len(doc.measurements), intent.frames, checks)
        # Reopen each distinct intermediate scene on replay too. A later assembled
        # cast may not yet be present in a lead character's individual study.
        inspection = (doc.source_sha256, n >= 3, n >= 6)
        if inspection not in inspected:
            from astrally.production.gate_evidence import face_inputs, inspect_scene

            geometry = face_inputs(root, actor, n)
            single = intent.model_copy(update={"cast": {actor: intent.cast[actor]}})
            inspect_scene(paths["source"], single, 6, face_landmarks={actor: geometry})
            inspected.add(inspection)
        payload = dict(
            version="astrally.face-receipt/1",
            project=intent.project,
            actor=actor,
            phase=n,
            name=doc.phase,
            previous=previous,
            intent_sha256=trust.intent_sha256,
            trust_sha256=fingerprint(trust.model_dump()),
            evidence_sha256=pins[path],
            files=files,
            checks={k: list(v) for k, v in checks.items()},
            worst_samples=worst,
            lispect=proof,
        )
        if draft and n == through:
            return dict(payload=payload, messages=messages(payload), certified=False)
        stored = read_json(pin(root, base + ".receipt.json", pins))
        if set(stored) != {"payload", "signatures"} or fingerprint(
            stored["payload"]
        ) != fingerprint(payload):
            raise ValueError(f"Stale face receipt for {actor} phase {n}")
        gates.verify_messages(messages(payload), stored["signatures"], trust)
        previous = fingerprint(stored)
        prior = n
        if n == through:
            return dict(phase=n, receipt_sha256=previous, source_sha256=files["source"])
    raise ValueError("Unreachable face phase")


def production_reviews(root, intent, trust, parent, faces, stage, source, pins):
    reviews = {}
    for actor, prior in faces.items():
        through = GROUPS[stage][-1]
        review = group(root, intent, trust, actor, parent, prior, through, pins)
        if review["source_sha256"] != source:
            raise ValueError(f"{actor}: face review differs from production scene")
        faces[actor] = review["phase"]
        reviews[actor] = review
    return reviews


def review(root, actor, phase, *, prepare=False, signatures=None):
    root = root.resolve(strict=True)
    intent, digest = gates.contract(root)
    if actor not in intent.cast or not intent.cast[actor].face:
        raise ValueError("Director intent must require face creation for this actor")
    trust = gates.authorities(root, intent, digest)
    stage = STAGE[phase]
    parent = gates.check(root, stage - 1)
    prior = 0 if stage == 6 else parent["proof"]["faces"][actor]["phase"]
    pins = {}
    result = group(
        root,
        intent,
        trust,
        actor,
        parent["receipt_sha256"],
        prior,
        phase,
        pins,
        draft=prepare or signatures is not None,
    )
    if (
        gates.contract(root)[1] != digest
        or gates.authorities(root, intent, digest) != trust
        or any(sha256(gates.local(root, str(p.relative_to(root)))) != v for p, v in pins.items())
    ):
        raise ValueError("Face review inputs changed during verification")
    if prepare:
        return result
    if signatures is not None:
        gates.verify_messages(result["messages"], signatures, trust)
        record = dict(payload=result["payload"], signatures=signatures)
        target = root / "faces" / actor / f"{phase:02}.receipt.json"
        if target.resolve() != target:
            raise ValueError("Linked face receipt")
        write_once(target, record)
        result = dict(phase=phase, receipt_sha256=fingerprint(record))
    return dict(**result, actor=actor, certified=False, production_stage=stage)


def command(args):
    try:
        if args.action == "calibrate-head":
            from .head_camera import propose

            print(json.dumps(propose(args.lock, args.pin, args.out, args.base), indent=2))
            return 0
        if args.action == "fit-head":
            from .head_fit import fit

            result = fit(
                args.lock,
                args.pin,
                args.out,
                args.start,
                args.iterations,
                args.base,
                args.primary_from,
                contour_device=args.contour_device,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result["shape_passed"] else 1
        if args.action == "match":
            from .match import match

            result = match(args.lock, args.pin, args.scene, args.out)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result["matched"] else 1
        if args.action == "plan":
            result = plan()
        elif args.action == "preflight":
            result = preflight(args.root.resolve(strict=True), args.humanoit)
        else:
            result = review(
                args.root,
                args.actor,
                args.phase,
                prepare=args.action == "prepare",
                signatures=read_json(args.signatures) if args.action == "seal" else None,
            )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (
        OSError,
        ValueError,
        ImportError,
        KeyError,
        TypeError,
        RuntimeError,
        IndexError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        print(json.dumps(dict(certified=False, error=str(exc))), file=sys.stderr)
        return 2


def register(commands):
    group_parser = commands.add_parser(
        "face-workflow", help="Plan and verify realistic 3D face creation with Lispect"
    )
    actions = group_parser.add_subparsers(dest="action", required=True)
    camera = actions.add_parser("calibrate-head", help="Propose a separate eight-camera lock")
    camera.add_argument("lock", type=Path)
    camera.add_argument("out", type=Path)
    camera.add_argument("--pin", required=True)
    camera.add_argument("--base", choices=("studio", "custom"), default="studio")
    camera.set_defaults(func=command)
    shape = actions.add_parser("fit-head", help="Fit one untextured head and bob to eight views")
    shape.add_argument("lock", type=Path)
    shape.add_argument("out", type=Path)
    shape.add_argument("--pin", required=True)
    shape.add_argument(
        "--primary-from",
        type=Path,
        help="Audit a saved Studio fit and refit to the two original views",
    )
    shape.add_argument("--start", type=Path, help="Previous template parameters in millimetres")
    shape.add_argument(
        "--base",
        choices=("studio", "custom"),
        default="studio",
        help="Studio v1.4.1 female sculpt or legacy custom head",
    )
    shape.add_argument("--iterations", type=int, default=10)
    shape.add_argument(
        "--contour-device",
        choices=("auto", "cpu", "metal"),
        default="auto",
        help="Use the installed OpenCV Metal bridge automatically, or require it with metal",
    )
    shape.set_defaults(func=command)
    local = actions.add_parser("match", help="Compare five fixed views of a local Blender portrait")
    local.add_argument("lock", type=Path)
    local.add_argument("scene", type=Path)
    local.add_argument("out", type=Path)
    local.add_argument("--pin", required=True, help="SHA-256 of the fixed portrait JSON")
    local.set_defaults(func=command)
    for action in ("plan", "preflight", "prepare", "seal", "verify"):
        parser = actions.add_parser(action)
        if action != "plan":
            parser.add_argument("root", type=Path)
        if action == "preflight":
            parser.add_argument("humanoit", choices=("portrait", "female-bob"))
        elif action != "plan":
            parser.add_argument("actor")
            parser.add_argument("phase", type=int, choices=range(1, 11))
            if action == "seal":
                parser.add_argument("signatures", type=Path)
        parser.set_defaults(func=command)
