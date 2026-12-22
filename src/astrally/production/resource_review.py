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

from astrally.movie.project import Record, Sha, Text, fingerprint, read_json, sha256

from . import host_policy as host
from .gates import local


class Decision(Record):
    decision: Literal["select", "reject", "hold"]
    reason: Text
    path: Text
    size: int


class Review(Record):
    root: str
    decisions: dict[Sha, Decision]

    @property
    def selected(self):
        return {k for k, v in self.decisions.items() if v.decision == "select"}

    @property
    def rejected(self):
        return {k for k, v in self.decisions.items() if v.decision != "select"}

    def archive_conflict(self, archive: ZipFile) -> bool:
        sizes = {v.size for v in self.decisions.values() if v.decision != "select"}
        if not sizes:
            return False
        for entry in archive.infolist():
            if entry.file_size in sizes and not entry.is_dir():
                with archive.open(entry) as member:
                    if digest(member) in self.rejected:
                        return True
        return False

    def require_inputs(self, root: Path, files: dict[str, str]):
        rejected = self.rejected
        if not rejected:
            return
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
    if not out.exists():
        return []
    if out.resolve() != out or not out.is_dir():
        raise ValueError("Invalid supervision history path")
    folders = sorted(out.glob("r[0-9]*"))
    pending = out / "pending"
    if not folders and not pending.exists():
        return []
    contract = read_json(local(out, "contract.json"))
    stages = supervisor.policy(plan)
    if (
        contract["plan"] != job.pin
        or contract["workflow_sha256"] != job.workflow_sha256
        or contract["stages"] != stages
        or contract["order"] != list(stages)
    ):
        raise ValueError("Changed supervision contract")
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
        header = dict(id=name, stage=stage, previous=prior)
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
    return results


def effective(root, job):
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
        receipts = _history(job, plan)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Invalid resource review history") from exc
    original = set(plan.references.values())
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
    return review, plan.references, history


def edit(args):
    from .initialization import _save
    from .project_resources import IMAGES, MEDIA, inventory, registration

    scope = registration(Path.cwd())
    if scope is None:
        raise ValueError("Run inside a registered astrally init project")
    root, job = scope
    if args.action == "list":
        effective_review, _, history = effective(root, job)
        return dict(
            **effective_review.model_dump(),
            workflow=history,
            manual=load(root).model_dump()["decisions"],
            candidates=inventory(root, out=Path(job.out) if job else None),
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
        withheld = set()
        if args.action == "select" and job:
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
    for action in ("list", "select", "reject", "reset"):
        sub = actions.add_parser(action)
        if action != "list":
            sub.add_argument("files", nargs="+", help="Root-relative paths or SHA-256 for reset")
        if action in {"select", "reject"}:
            sub.add_argument("--reason", required=True)
        sub.set_defaults(func=command)
