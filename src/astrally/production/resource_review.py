"""Derive media choices from verified workflow evidence and operator decisions."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile, ZipFile

from pydantic import Field

from astrally.movie.project import Record, Sha, Text, fingerprint, read_json, sha256

from . import gateway, retired
from . import host_policy as host
from .gates import local


class Decision(Record):
    decision: Literal["select", "reject", "hold"]
    reason: Text
    path: Text
    size: int
    stage: str | None = None
    source: str | None = None


class Source(Record):
    plan: Sha
    revision: Text
    receipt: Sha


class Review(Record):
    root: str
    decisions: dict[Sha, Decision]
    links: dict[Text, Source] = Field(default_factory=dict)

    @property
    def selected(self):
        return {k for k, v in self.decisions.items() if v.decision == "select"}

    @property
    def rejected(self):
        return {k for k, v in self.decisions.items() if v.decision != "select"}

    def archive_conflict(self, archive: ZipFile) -> bool:
        sizes = {v.size for v in self.decisions.values() if v.decision != "select"}
        sizes.update(retired.SIZES)
        for entry in archive.infolist():
            if entry.file_size in sizes and not entry.is_dir():
                with archive.open(entry) as member:
                    if digest(member) in (self.rejected | retired.REJECTED):
                        return True
        return False

    def require_inputs(self, root: Path, files: dict[str, str]):
        for pin in files.values():
            retired.check(pin)
        rejected = self.rejected
        for name, pin in files.items():
            if pin in rejected:
                raise ValueError(f"Rejected resource in inputs: {name}")
            if name.lower().endswith(".zip"):
                try:
                    with ZipFile(local(root, name)) as archive:
                        if self.archive_conflict(archive):
                            raise ValueError(f"Rejected resource inside archive: {name}")
                except (BadZipFile, RuntimeError, OSError) as exc:
                    raise ValueError(
                        f"Cannot check archive for rejected resources: {name}"
                    ) from exc


def digest(stream):
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(block)
    return result.hexdigest()


def _path(root):
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    return host.USER_REGISTRY.parent / f"resources-{key}.json"


def load(root: Path) -> Review:
    path = _path(root)
    if path.is_symlink():
        raise ValueError("Linked resource decisions")
    if not path.exists():
        return Review(root=str(root), decisions={})
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022 or not path.is_file():
        raise ValueError("Unsafe resource decisions")
    review = Review.model_validate(read_json(path))
    if review.root != str(root):
        raise ValueError("Wrong resource decision scope")
    return review


def _outcome(row, thresholds):
    inspection = row["inspection"]
    scores = inspection["measurements"]
    failed = sorted(k for k, minimum in thresholds.items() if scores[k] < minimum)
    if inspection["technical_limit"]:
        failed.append("technical_limit")
    if failed:
        return "quality: " + ", ".join(failed)
    checks = row["review"]["checks"]
    revised = sorted(k for k, value in checks.items() if value != "pass")
    return "visual: " + ", ".join(revised) if revised else None


def _history(job, plan):
    """Read verified evidence without running workers or modifying a frozen contract."""
    from . import supervision as supervisor

    out = Path(job.out)
    pins = plan.references
    if plan.views and any(sha256(local(Path(job.root), k)) != v for k, v in pins.items()):
        raise ValueError("Changed gateway reference")
    if not out.exists():
        return [], pins
    if out.resolve() != out or not out.is_dir():
        raise ValueError("Invalid supervision history path")
    folders = sorted(out.glob("r[0-9]*"))
    pending = out / "pending"
    if (
        not folders
        and not pending.exists()
        and not (plan.views and (out / "board/lock.json").exists())
    ):
        return [], pins
    contract = read_json(local(out, "contract.json"))
    stages = supervisor.policy(plan)
    if (
        contract["plan"] != job.pin
        or contract["workflow_sha256"] != job.workflow_sha256
        or contract["stages"] != stages
        or contract["order"] != list(stages)
    ):
        raise ValueError("Changed supervision contract")
    baseline = None
    if plan.views:
        if contract["gateway"] != gateway.sources():
            raise ValueError("Changed gateway implementation")
        baseline = gateway.board(out, plan, contract)
        if not pins and out.is_relative_to(Path(job.root)):
            board = out.relative_to(Path(job.root)) / "board/work"
            pins = {str(board / k): v for k, v in baseline["references"].items()}
    required = {}
    if plan.studio:
        from . import studio_job

        plan.studio.check()
        if contract["studio"] != studio_job.sources(plan.studio):
            raise ValueError("Changed studio implementation")
        if plan.studio.kind in ("film", "character") and (pending.exists() or folders):
            required["director_go"] = studio_job.approval(out, plan, baseline, None)
            if plan.studio.artwork:
                required["character_preflight"] = sha256(local(out, "character-preflight.json"))
    prior = fingerprint(contract)
    position = 0
    trials = dict(winner=None, comparison=0)
    results = []
    for i, folder in enumerate(folders):
        name = f"r{i:06}"
        if folder.name != name or position >= len(stages):
            raise ValueError("Unexpected supervision revision")
        stage = list(stages)[position]
        row = read_json(local(folder, "result.json"))
        thresholds = supervisor.limits(stages, position)
        header = dict(id=name, stage=stage, previous=prior, **required)
        if baseline:
            header["quality_board"] = fingerprint(baseline)
        supervisor.validate_row(plan, folder, row, header, thresholds)
        if row["dispatch"]["status"] != "proved":
            raise ValueError("Unverified supervision dispatch")
        reason = _outcome(row, thresholds)
        results.append(dict(row=row, outcome="reject" if reason else "hold", reason=reason))
        supervisor.choose_trial(trials, row, reason is None, None)
        if trials["winner"] and not trials["comparison"]:
            winner = results[int(trials["winner"]["id"][1:])]
            winner.update(outcome="select", reason="quality and independent review passed")
            trials["winner"] = None
            position += 1
        prior = fingerprint(row)
    if pending.exists():
        request = read_json(local(pending, "request.json"))
        if (
            request["header"]["previous"] != prior
            or any(request["header"][k] != v for k, v in required.items())
            or (baseline and request["header"]["quality_board"] != fingerprint(baseline))
            or supervisor.files(pending / "work") != request["files"]
        ):
            raise ValueError("Changed pending work")
        results.append(
            dict(
                row=dict(id="pending", stage=request["header"]["stage"], files=request["files"]),
                outcome="hold",
                reason="awaiting inspection or verified review",
            )
        )
    return results, pins


def _local_review(root, job):
    """Rebuild automatic decisions from the job. Never write them into operator settings."""
    from . import supervision as supervisor
    from .project_resources import IMAGES, MEDIA

    review = load(root)
    if not job:
        return review, {}, []
    raw = Path(job.plan).read_bytes()
    if hashlib.sha256(raw).hexdigest() != job.pin:
        raise ValueError("Changed supervision plan")
    plan = supervisor.Plan.model_validate_json(raw)
    try:
        receipts, pins = _history(job, plan)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Invalid resource review history") from exc
    original = set(pins.values())
    automatic = {}
    history = []
    for result in receipts:
        row = result["row"]
        outcome = result["outcome"]
        reason = result["reason"] or "comparison pending or another trial won"
        work = Path(job.out) / row["id"] / "work"
        names = []
        for name, pin in row["files"].items():
            if pin in original or Path(name).suffix.lower() not in IMAGES | MEDIA | {".zip"}:
                continue
            path = work / name
            key = str(path.relative_to(root))
            names.append(key)
            # A failed assembly cannot invalidate unchanged files from a verified
            # winner. A later verified win can qualify previously held bytes.
            if pin not in automatic or outcome == "select":
                automatic[pin] = Decision(
                    path=key,
                    size=path.stat().st_size,
                    decision=outcome,
                    stage=row["stage"],
                    reason=f"{row['id']} {row['stage']}: {reason}",
                )
        if names:
            history.append(
                dict(
                    revision=row["id"],
                    stage=row["stage"],
                    outcome=outcome,
                    reason=reason,
                    files=sorted(names),
                )
            )
    # Operator rejections remain binding. A manual selection alone cannot
    # confer a missing technical or independent pass.
    vetoes = review.rejected
    for pin, choice in automatic.items():
        if pin not in vetoes:
            review.decisions[pin] = choice
    return review, pins, history


def _source(root, source):
    from .project_resources import registration

    scope = registration(source)
    if source == root or not scope or scope[0] != source or not scope[1]:
        raise ValueError(f"Expected a different registered project with a pinned job: {source}")
    job = scope[1]
    if (
        job.workflow_sha256 != host.POLICY_SHA256
        or not Path(job.out).is_relative_to(source)
        or Path(job.plan).parent != source
    ):
        raise ValueError("Linked job must keep its plan and history inside its root")
    return job


def _inherit(root, review):
    """Follow only explicit, one-way account links. Never grant access to other roots."""
    for name, link in sorted(review.links.items()):
        source = Path(name)
        job = _source(root, source)
        checkpoint = local(Path(job.out), f"{link.revision}/result.json")
        if job.pin != link.plan or sha256(checkpoint) != link.receipt:
            raise ValueError(f"Changed linked project or review history: {source}")
        # Read new revisions as they arrive, without traversing the source's links.
        other, _, _ = _local_review(source, job)
        for pin, decision in other.decisions.items():
            # An operator may veto, but a manual selection alone is not evidence.
            if decision.decision == "select" and not decision.stage:
                continue
            prior = review.decisions.get(pin)
            if prior and (
                prior.decision == "reject"
                or (decision.decision == "select" and (prior.stage or prior.decision == "hold"))
            ):
                continue
            review.decisions[pin] = decision.model_copy(update={"source": name})
    return review


def inputs(root):
    return _inherit(root, load(root))


def effective(root, job):
    review, pins, history = _local_review(root, job)
    return _inherit(root, review), pins, history


def _links(root, review, args):
    for value in args.projects:
        source = Path(value).resolve()
        if args.action == "unlink":
            if review.links.pop(str(source), None) is None:
                raise ValueError(f"Project is not linked: {source}")
            continue
        job = _source(root, source)
        if str(source) in review.links:
            continue
        revisions = sorted(Path(job.out).glob("r[0-9]*"))
        if not revisions:
            raise ValueError(f"No completed inspections in {source}")
        latest = revisions[-1]
        review.links[str(source)] = Source(
            plan=job.pin,
            revision=latest.name,
            receipt=sha256(local(latest, "result.json")),
        )
    if args.action == "link":
        _inherit(root, review.model_copy(deep=True))


def edit(args):
    from .initialization import _save
    from .project_resources import IMAGES, MEDIA, inventory, registration

    scope = registration(Path.cwd())
    if scope is None:
        raise ValueError("Run inside a registered astrally init project")
    root, job = scope
    if args.action == "list":
        effective_review, pins, history = effective(root, job)
        out = Path(job.out) if job else None
        linked = {}
        if effective_review.links:
            matches = inventory(root, out=out, review=effective_review, pinned=pins)
            linked = matches["linked_references"]
        return dict(
            **effective_review.model_dump(),
            workflow=history,
            linked_references=linked,
            manual=load(root).model_dump()["decisions"],
            candidates=inventory(root, out=out),
        )
    settings = host.USER_REGISTRY.parent
    info = settings.stat()
    if settings.resolve() != settings or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Unsafe host settings")
    fd = os.open(settings / "supervision.lock", os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if registration(Path.cwd()) != scope:
            raise ValueError("Registration changed")
        review = load(root)
        if args.action in {"link", "unlink"}:
            _links(root, review, args)
            _save(_path(root), review.model_dump())
            return review.model_dump()
        withheld = set()
        if args.action == "select" and (job or review.links):
            combined, _, _ = effective(root, job)
            withheld = combined.rejected
        for name in args.files:
            if args.action == "reset" and name in review.decisions:
                del review.decisions[name]
                continue
            path = local(root, name)
            if path.suffix.lower() not in IMAGES | MEDIA | {".zip"} or path.stat().st_nlink != 1:
                raise ValueError(f"Expected a private media file or ZIP: {name}")
            pin = sha256(path)
            if args.action == "select":
                retired.check(pin)
            if pin in withheld:
                raise ValueError(f"File has not passed workflow review: {name}")
            if args.action == "reset":
                if pin not in review.decisions:
                    raise ValueError(f"No decision for this version of {name}")
                del review.decisions[pin]
            else:
                review.decisions[pin] = Decision(
                    path=name, size=path.stat().st_size, decision=args.action, reason=args.reason
                )
        _save(_path(root), review.model_dump())
    return review.model_dump()


def command(args):
    try:
        print(json.dumps(edit(args), indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, BadZipFile, KeyError, TypeError) as exc:
        print(f"astrally resources: {exc}", file=sys.stderr)
        return 2


def register(commands):
    parser = commands.add_parser("resources", help="Review media in an initialized project")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("link", "unlink"):
        sub = actions.add_parser(action, help=f"{action.capitalize()} registered review sources")
        sub.add_argument("projects", nargs="+", help="Source project roots")
        sub.set_defaults(func=command)
    for action in ("list", "select", "reject", "reset"):
        sub = actions.add_parser(action)
        if action != "list":
            sub.add_argument("files", nargs="+", help="Root-relative paths or SHA-256 for reset")
        if action in {"select", "reject"}:
            sub.add_argument("--reason", required=True)
        sub.set_defaults(func=command)
