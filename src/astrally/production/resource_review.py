"""Operator choices for project inputs. A choice follows the bytes, not the filename."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from astrally.movie.project import Record, Sha, Text, read_json, sha256

from . import host_policy as host
from .gates import Selection, local


class Decision(Selection):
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
        return {k for k, v in self.decisions.items() if v.decision == "reject"}

    def archive_conflict(self, archive: ZipFile) -> bool:
        sizes = {v.size for v in self.decisions.values() if v.decision == "reject"}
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


def edit(args):
    from .initialization import _save
    from .project_resources import IMAGES, MEDIA, inventory, registration

    scope = registration(Path.cwd())
    if scope is None:
        raise ValueError("Run inside a registered astrally init project")
    root, job = scope
    if args.action == "list":
        return dict(
            **load(root).model_dump(),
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
        for name in args.files:
            if args.action == "reset" and name in review.decisions:
                del review.decisions[name]
                continue
            path = local(root, name)
            if path.suffix.lower() not in IMAGES | MEDIA | {".zip"} or path.stat().st_nlink != 1:
                raise ValueError(f"Expected a private media file or ZIP: {name}")
            pin = sha256(path)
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
    except (OSError, ValueError, BadZipFile) as exc:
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
