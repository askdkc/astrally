"""Rebuild a production decision from current evidence and independent signatures."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Literal, overload

from pydantic import Field

from astrally.face.workflow_policy import FacePolicy
from astrally.harness.intent import assess
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json, sha256

from .board import write_once

# Independent of HOME, environment variables and project-controlled configuration.
TRUST_DIRECTORY = Path("/etc/astrally/productions")

STAGES = (
    "intent",
    "inventory",
    "design",
    "master",
    "turnaround",
    "reconstruction",
    "specialists",
    "rig",
    "motion",
    "cinematography",
    "review",
    "render",
    "delivery",
)
SIGNERS = (
    ("director",),
    ("artist", "art_director"),
    ("artist", "art_director", "visual"),
    ("art_director", "visual", "director"),
    ("artist", "visual", "director"),
    ("modeler", "visual"),
    ("modeler", "visual"),
    ("modeler", "animator"),
    ("animator", "playback"),
    ("cinematographer", "visual"),
    ("visual", "playback", "technical"),
    ("cinematographer", "technical"),
    ("technical", "visual", "playback", "director"),
)
ROLES = set().union(*SIGNERS)
VERDICTS = {
    "character_fidelity",
    "anatomy",
    "artistic_quality",
    "animation_quality",
    "cinematography",
    "physical_plausibility",
    "temporal_consistency",
    "technical_integrity",
}


class Actor(Record):
    hands: bool
    hair_dynamics: bool
    body: Text
    rig: Text | None = None
    hair: Text | None = None
    face: FacePolicy | None = None


class ModelBinding(Record):
    """A protected feature and the evidence the director assigned to it."""

    object: Text
    reference: Name
    origin: Literal["observed", "artwork", "generated"]
    feature: Text
    view: Text


class Intent(Record):
    version: Literal["astrally.production/1"]
    project: Name
    request: str
    method: Literal["3d", "2d"]
    workflow: Literal["japanimation-cel", "non-cel"] | None = None
    rationale: Text
    requirements: dict[Name, Text] = Field(min_length=1)
    references: dict[Name, Text]
    model_bindings: dict[Name, ModelBinding] = Field(default_factory=dict)
    cast: dict[Name, Actor]
    moving_camera: bool
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: int = Field(gt=0)
    frames: int = Field(ge=2)

    @property
    def requires_cels(self) -> bool:
        return self.method == "2d" and self.workflow != "non-cel"


class Identity(Record):
    name: Text
    public_key: Sha


class Trust(Record):
    intent_sha256: Sha
    roles: dict[Name, Identity]


class Selection(Record):
    decision: Literal["select", "reject"]
    reason: Text


class Evidence(Record):
    files: dict[Text, Text]
    observations: dict[Text, Text]
    art_approved: bool | None = None
    decisions: dict[Text, Selection] | None = None
    verdicts: dict[Name, Literal["pass"]] | None = None


def local(root: Path, name: str) -> Path:
    path = root / name
    if (
        Path(name).is_absolute()
        or ".." in Path(name).parts
        or path.resolve() != path
        or not path.is_file()
        or not path.stat().st_size
    ):
        raise ValueError(f"Missing, linked or invalid production file: {name}")
    return path


@overload
def project_root(path: Path, *, required: Literal[True] = True) -> Path: ...


@overload
def project_root(path: Path, *, required: Literal[False]) -> Path | None: ...


def project_root(path: Path, *, required: bool = True) -> Path | None:
    path = path.resolve()
    for folder in (path, *path.parents):
        if (folder / "production.json").exists() or (folder / "production.json").is_symlink():
            return folder
    if required:
        raise ValueError("Strict production requires production.json and signed stage receipts")
    return None


def contract(root: Path) -> tuple[Intent, str]:
    path = local(root, "production.json")
    plan = Intent.model_validate(read_json(path))
    disposition = assess(plan.request)
    if not disposition["dispatch"] or disposition["review_required"]:
        raise ValueError("Resolve director intent or pending review before production")
    if plan.workflow == "non-cel" and (plan.method != "2d" or plan.cast):
        raise ValueError("Invalid director intent: only cast-free 2D studies may declare non-cel")
    if plan.method != "3d" and any(actor.face for actor in plan.cast.values()):
        raise ValueError("Face creation requires 3D production")
    if plan.method == "3d":
        if plan.workflow is not None:
            raise ValueError("3D production uses the inspected mesh route")
        for actor in plan.cast.values():
            if not actor.rig or (actor.hair_dynamics and not actor.hair):
                raise ValueError("Name the actual rig and required dynamic hair")
        for attr in ("rig", "body"):
            if len({getattr(a, attr) for a in plan.cast.values()}) != len(plan.cast):
                raise ValueError("Each character needs a distinct body and rig")
    pins = {k: sha256(local(root, v)) for k, v in plan.references.items()}
    if plan.model_bindings:
        if plan.method != "3d":
            raise ValueError("Model bindings require 3D production")
        origins = {}
        grounded = set()
        for binding in plan.model_bindings.values():
            if binding.reference not in pins:
                raise ValueError(f"Unknown model reference: {binding.reference}")
            digest = pins[binding.reference]
            if origins.setdefault(digest, binding.origin) != binding.origin:
                raise ValueError("Conflicting provenance for the same model reference")
            if binding.origin != "generated":
                grounded.add(binding.object)
        if any(b.object not in grounded for b in plan.model_bindings.values()):
            raise ValueError("Generated views alone cannot establish a model binding")
    return plan, fingerprint([sha256(path), pins])


def authorities(root: Path, plan: Intent, digest: str) -> Trust:
    path = TRUST_DIRECTORY / f"{plan.project}.json"
    if path.resolve().is_relative_to(root) or path.is_symlink():
        raise ValueError("Production trust must be held outside the project")
    if not path.is_file():
        raise ValueError(f"Missing independent production trust file: {path}")
    trust = Trust.model_validate(read_json(path))
    if trust.intent_sha256 != digest:
        raise ValueError("Director intent, requirements or references changed")
    if (
        trust.roles.keys() != ROLES
        or len({v.public_key for v in trust.roles.values()}) != len(ROLES)
        or len({" ".join(v.name.casefold().split()) for v in trust.roles.values()}) != len(ROLES)
    ):
        raise ValueError("Every production role requires an independent identity and public key")
    return trust


def _messages(payload: dict) -> dict[str, str]:
    digest = fingerprint(payload)
    return {
        role: f"astrally.production/1 {role} {digest}" for role in SIGNERS[payload["stage"] - 1]
    }


def _verify(payload: dict, signatures: dict, trust: Trust) -> None:
    verify_messages(_messages(payload), signatures, trust)


def verify_messages(messages: dict[str, str], signatures: dict, trust: Trust) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(signatures, dict) or signatures.keys() != messages.keys():
        raise ValueError(f"Required independent signatures: {', '.join(messages)}")
    for role, message in messages.items():
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.roles[role].public_key))
        try:
            key.verify(bytes.fromhex(signatures[role]), message.encode("ascii"))
        except (InvalidSignature, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid or stale {role} signature") from exc


def receipt(root: Path, stage: int) -> Path:
    return root / "gates" / f"{stage:02}.receipt.json"


def check(
    root: Path, through: int = 13, *, prepare: bool = False, signatures: dict | None = None
) -> dict:
    """Never trust a cached pass. Recompute all pins, including transitive board assets."""
    from . import gate_proof
    from .gate_evidence import validate

    if not 1 <= through <= len(STAGES):
        raise ValueError("Expected a stage from 1 to 13")
    root = root.resolve(strict=True)
    plan, digest = contract(root)
    trust = authorities(root, plan, digest)
    previous = None
    prior_stage = 0
    approved_shots = None
    laws = []
    payload: dict = {}
    files: dict[int, dict[str, Path]] = {}
    pins: dict[Path, str] = {}
    faces = {name: 0 for name, actor in plan.cast.items() if actor.face}
    for number in range(1, through + 1):
        payload = dict(
            version="astrally.receipt/1",
            project=plan.project,
            stage=number,
            name=STAGES[number - 1],
            previous=previous,
            intent_sha256=digest,
            trust_sha256=fingerprint(trust.model_dump()),
        )
        evidence = None
        if number > 1:
            doc = local(root, f"gates/{number:02}.json")
            pins[doc] = sha256(doc)
            evidence = Evidence.model_validate(read_json(doc))
            files[number] = {k: local(root, name) for k, name in evidence.files.items()}
            inputs = {k: sha256(path) for k, path in files[number].items()}
            for k, path in files[number].items():
                if pins.setdefault(path, inputs[k]) != inputs[k]:
                    raise ValueError("Evidence changed between stages")
            try:
                if faces and 6 <= number <= 10:
                    from astrally.face.workflow import production_reviews

                    reviews = production_reviews(
                        root, plan, trust, previous, faces, number, inputs["source"], pins
                    )
                proof = validate(root, plan, trust, number, evidence, files)
                if faces and 6 <= number <= 10:
                    proof["faces"] = reviews
            except (KeyError, TypeError, IndexError) as exc:
                raise ValueError(f"Missing or invalid stage {number:02} evidence: {exc}") from exc
            if plan.requires_cels and number == 10:
                approved_shots = proof["cel_shots"]
            if (
                plan.requires_cels
                and number == 12
                and (not approved_shots or approved_shots != proof.get("cel_shots"))
            ):
                raise ValueError("Rendered cel scenes differ from the signed camera audit")
            payload.update(evidence_sha256=pins[doc], files=inputs, proof=proof)
        law = gate_proof.stage_law(
            number, prior_stage, SIGNERS[number - 1], plan, evidence, payload.get("proof", {})
        )
        payload["lispect"] = law
        laws.append(law)
        target = receipt(root, number)
        if number == through and (prepare or signatures is not None):
            break
        path = local(root, str(target.relative_to(root)))
        pins[path] = sha256(path)
        stored = read_json(path)
        if set(stored) != {"payload", "signatures"} or fingerprint(
            stored["payload"]
        ) != fingerprint(payload):
            raise ValueError(f"Stale or substituted {number:02} {STAGES[number - 1]} receipt")
        _verify(payload, stored["signatures"], trust)
        prior_stage = stored["payload"]["stage"]
        previous = fingerprint(stored)
    if plan.requires_cels:
        from astrally.scripts.cel_law import verify_program

        verified = verify_program("\n".join(laws), through)
    else:
        verified = gate_proof.verify("\n".join(laws), through)

    if (
        authorities(root, plan, digest) != trust
        or contract(root)[1] != digest
        or any(sha256(p) != pin for p, pin in pins.items())
    ):
        raise ValueError("Production inputs changed during validation")
    if prepare:
        return dict(payload=payload, messages=_messages(payload), lispect=verified, certified=False)
    if signatures is not None:
        _verify(payload, signatures, trust)
        record = dict(payload=payload, signatures=signatures)
        if target.parent.is_symlink():
            raise ValueError("Linked receipt directory")
        target.parent.mkdir(exist_ok=True)
        write_once(target, record)
        previous = fingerprint(record)
    return dict(
        stage=through,
        name=STAGES[through - 1],
        receipt_sha256=previous,
        certified=through == 13,
        lispect=verified,
        proof=payload.get("proof", {}),
        files={n: {k: pins[p] for k, p in group.items()} for n, group in files.items()},
    )


def guard_work(
    *paths: Path,
    stage: int,
    method: str | None = None,
    bindings: dict[tuple[int, str], str] | None = None,
) -> dict | None:
    """Standalone tools can make studies. A production input or destination binds the job."""
    roots = {root for path in paths if (root := project_root(path, required=False))}
    if len(roots) > 1:
        raise ValueError("Inputs and outputs belong to different productions")
    return require(roots.pop(), stage, method=method, bindings=bindings) if roots else None


def require(
    path: Path,
    stage: int,
    *,
    bindings: dict[tuple[int, str], str] | None = None,
    method: str | None = None,
) -> dict:
    root = project_root(path)
    result = check(root, stage)
    if method and contract(root)[0].method != method:
        raise ValueError("Production method differs from director intent")
    for (number, key), digest in (bindings or {}).items():
        if result["files"].get(number, {}).get(key) != digest:
            raise ValueError(f"Unapproved production input: {key}")
    return result


def command(args: argparse.Namespace) -> int:
    try:
        root = args.root.resolve(strict=True)
        if args.action == "inventory":
            from .gate_evidence import discover

            result = discover(root)
        elif args.action == "intent":
            plan, pin = contract(root)
            result = dict(intent=plan.model_dump(), intent_sha256=pin, roles=sorted(ROLES))
        else:
            result = check(
                root,
                args.stage,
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


def register(commands: argparse._SubParsersAction) -> None:
    group = commands.add_parser("production", help="Verify strict production stages and delivery")
    actions = group.add_subparsers(dest="action", required=True)
    for action in ("intent", "inventory", "prepare", "seal", "verify"):
        parser = actions.add_parser(action)
        parser.add_argument("root", type=Path)
        if action in {"prepare", "seal", "verify"}:
            parser.add_argument(
                "stage", type=int, **({"nargs": "?", "default": 13} if action == "verify" else {})
            )
        if action == "seal":
            parser.add_argument("signatures", type=Path)
        parser.set_defaults(func=command)
