"""System and account registrations are cumulative. No policy is read from a job."""

import os
import pwd
import sys
from pathlib import Path

from astrally.movie.project import Record, Sha, Text, read_json

from .transitions import POLICY_SHA256

MARKER = Path(".astrally/guard.json")
MARKER_DATA = dict(version="astrally.project-guard/1", workflow_sha256=POLICY_SHA256)
REGISTRY = Path("/etc/astrally/supervision.json")
USER_REGISTRY = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config/astrally/supervision.json"


class Registration(Record):
    root: Text
    plan: Text
    pin: Sha
    out: Text
    workflow_sha256: Sha

    def matches(self, job):
        return self.workflow_sha256 == POLICY_SHA256 and job == (
            Path(self.plan),
            self.pin,
            Path(self.out),
            self.workflow_sha256,
        )


def _load(path):
    if path.is_symlink():
        raise ValueError("Linked supervision registry")
    try:
        info = path.stat()
    except FileNotFoundError:
        return [], []
    if path == USER_REGISTRY and (info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise ValueError("Unsafe account supervision registry")
    config = read_json(path)
    protected = []
    if "version" in config:
        if (
            config.pop("version") != "astrally.host/1"
            or config.pop("workflow_sha256", None) != POLICY_SHA256
        ):
            raise ValueError("Unrecognized host workflow policy")
        names = config.pop("protected_roots", None)
        if not isinstance(names, list) or not names:
            raise ValueError("Missing host protection roots")
        for name in names:
            p = Path(name)
            if not p.is_absolute() or p.resolve() != p or p == Path("/"):
                raise ValueError("Expected canonical production directory")
            protected.append(p)
    if set(config) != {"projects"} or not isinstance(config["projects"], list):
        raise ValueError("Invalid supervision registry")
    result = []
    for data in config["projects"]:
        entry = Registration.model_validate(data)
        paths = [Path(p) for p in (entry.root, entry.plan, entry.out)]
        if any(p.resolve() != p for p in paths) or not paths[1].is_relative_to(paths[0]):
            raise ValueError("Expected canonical registered paths and a project plan")
        if protected and not any(paths[0].is_relative_to(p) for p in protected):
            raise ValueError("Job is outside the protected roots")
        result.append(entry)
    return protected, result


def status():
    configs = [_load(path) for path in (REGISTRY, USER_REGISTRY)]
    return dict(
        protected_roots=[str(p) for roots, _ in configs for p in roots],
        registered_jobs=sum(len(jobs) for _, jobs in configs),
    )


def _under(path, root):
    if path.is_relative_to(root):
        return True
    # On case-insensitive volumes, an existing directory can have multiple spellings.
    if len(path.parts) >= len(root.parts):
        prefix = Path(*path.parts[: len(root.parts)])
        try:
            return prefix.samefile(root)
        except (FileNotFoundError, NotADirectoryError):
            pass
    return False


def enforce(paths, *, job=None, server=False):
    configs = [_load(path) for path in (REGISTRY, USER_REGISTRY)]
    resolved = {Path(p).resolve() for p in paths}
    roots = configs[1][0]
    for p in resolved:
        for parent in (p, *p.parents):
            marker = parent / MARKER
            if marker.is_symlink() or marker.exists():
                if (
                    parent not in roots
                    or marker.parent.is_symlink()
                    or read_json(marker) != MARKER_DATA
                ):
                    raise ValueError(
                        "Host-supervised project requires an intact guard and host registration"
                    )
                break
    if not any(roots or items for roots, items in configs):
        return False
    authorized = False
    for roots, items in configs:
        for p in resolved:
            reserved = any(_under(p, r) or (server and _under(r, p)) for r in roots)
            matched = [
                item
                for item in items
                if any(
                    _under(p, r) or (server and _under(r, p))
                    for r in (Path(item.root), Path(item.out))
                )
            ]
            if not reserved and not matched:
                continue
            if server or len(matched) != 1 or not matched[0].matches(job):
                raise ValueError("Host-supervised project requires its pinned agent supervise job")
            authorized = True
    return authorized


def dispatch(args, argv):
    if args.command=="faces" and args.face_command in {"list","verify"}:
        return
    if args.command == "reference-score":
        # Diagnostic only. Protected work is scored exclusively through its pinned job.
        enforce([Path.cwd(), args.ideal, *args.candidates])
        return
    if args.command == "gnm" and args.action == "benchmark":
        # Read-only parity and timing against the public upstream model.
        enforce([Path.cwd(), args.model])
        return
    if args.command == "tawawa-bake" and args.checkout is None and args.bind is None:
        # This fixed reference uses only the bundled torso and motion presets.
        # Protected paths remain the responsibility of their registered job.
        enforce([Path.cwd(), args.output])
        return
    if args.command == "produce":
        # The host checks the target, inputs and exact registration before dispatch.
        return
    if args.command == "mcp" and (args.mcp_action or args.global_scope or gateway_required()):
        # Codex registration is account management. Global stdio rechecks every request.
        return
    if args.command in {"version", "init", "resources", "karada-pose"} or (
        args.command == "agent" and args.action in {"policy", "context", "preflight"}
    ):
        return
    if gateway_required():
        if args.command == "production" and args.action in {
            "intent",
            "inventory",
            "prepare",
            "seal",
            "verify",
        }:
            # These are the signed 13-stage Lispect gate itself. No generation commands.
            return
        if args.command in {
            "list-presets", "catalog", "check-env", "validate", "inspect", "symplect3d"
        }:
            return
        if args.command == "docs" and args.docs_command in {
            "astra",
            "japanimation",
            "scene",
            "skills",
            "prompts",
            "gait",
        }:
            return
        if args.command != "agent" or args.action not in {"gateway", "supervise"}:
            require_gateway()
    job = None
    if args.command == "agent" and args.action in {"supervise", "gateway"}:
        job = (args.plan.resolve(), args.pin, args.out.resolve(), POLICY_SHA256)
    paths = [Path.cwd()]
    for value in [*vars(args).values(), *argv]:
        if isinstance(value, Path):
            paths.append(value)
        elif isinstance(value, str):
            value = value.split("=", 1)[-1] if value.startswith("--") else value
            if value.startswith("-o") and len(value) > 2:
                value = value[2:]
            if len(value) < 1024 and not value.startswith("-"):
                paths.append(value)
    enforce(paths, job=job)


# The host enables this once per Python installation. Jobs and MCP clients cannot opt out.
GATEWAY_MARKER = Path(sys.prefix) / "astrally-gateway-required"


def gateway_required():
    try:
        GATEWAY_MARKER.lstat()
    except FileNotFoundError:
        return False
    return True


def require_gateway():
    if gateway_required():
        raise ValueError(
            "Production requires the Lispect gateway. Use astrally produce PROJECT "
            "--task BRIEF [--reference VIEW=FILE] or resume with astrally produce PROJECT"
        )
