"""Initialize one production root without letting a project authorize its own jobs."""

import fcntl
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from astrally.harness.intent import assess
from astrally.movie.project import read_json, sha256
from astrally.project_instructions import ensure_project
from astrally.scripts.cel_law import verify_program

from . import gateway, resource_review, transitions
from . import host_policy as host
from .gates import local
from .project_resources import project_resources
from .supervision import ROLES, Plan, policy


def _save(path, record):
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(path)


def _bind(root, plan, pin, out):
    if not (plan and pin and out):
        raise ValueError("Supply --plan, --pin and --out together")
    plan = root / plan
    out = root / out
    if any(path.resolve() != path or not path.is_relative_to(root) for path in (plan, out)):
        raise ValueError("Use unlinked paths inside the project")
    if (
        plan.parent != root
        or out == root
        or out.relative_to(root).parts[0] in {".astrally", "assets", "characters", "prototypes"}
    ):
        raise ValueError("Keep the plan in the project root and history in a separate directory")
    if sha256(plan) != pin:
        raise ValueError("Plan differs from the supplied pin")
    data = Plan.model_validate(read_json(plan))
    intent = assess(
        data.task, operation="production", target=data.target, prior_task=data.prior_task
    )
    if not intent["dispatch"] or intent["review_required"]:
        raise ValueError("Director preflight blocked production")
    policy(data)
    if set(data.programs) != set(ROLES) or len(set(data.programs.values())) != len(ROLES):
        raise ValueError("Require four independent host adapters")
    for name, digest in data.references.items():
        source = local(root, name)
        if sha256(source) != digest or source.is_relative_to(out):
            raise ValueError("Changed reference or overlapping output")
    if host.gateway_required() and not data.views:
        raise ValueError("New registrations require an astrally.gateway/1 plan")
    if data.views:
        verify_program(gateway.LAW, 1, subject="quality board")
        gateway.validate_artwork(root, data.references)
    return host.Registration(
        root=str(root),
        plan=str(plan),
        pin=pin,
        out=str(out),
        workflow_sha256=transitions.POLICY_SHA256,
    )


def initialize(root, plan=None, pin=None, out=None):
    root = root.resolve()
    registry = host.USER_REGISTRY
    account = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if root in {Path("/"), account} or registry.is_relative_to(root):
        raise ValueError("Initialize a project directory, not a home or system directory")
    proof = verify_program(transitions.source(), 7, subject="project workflow")
    entry = _bind(root, plan, pin, out) if any(v is not None for v in (plan, pin, out)) else None
    settings = registry.parent
    settings.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = settings.stat()
    if settings.resolve() != settings or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("Host settings must be owned and writable only by this account")
    lock = os.open(settings / "supervision.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        reserved, registered = host._load(host.REGISTRY)
        roots, entries = host._load(registry)
        if registry.exists() and not roots:
            raise ValueError("Unexpected account registry format")
        other = [
            *reserved,
            *(Path(item.root) for item in registered),
            *(r for r in roots if r != root),
        ]
        if any(host._under(root, p) or host._under(p, root) for p in other):
            raise ValueError("Protected projects must not overlap")
        marker = root / host.MARKER
        if marker.parent.is_symlink() or marker.is_symlink():
            raise ValueError("Linked project guard")
        if marker.exists() and read_json(marker) != host.MARKER_DATA:
            raise ValueError("Project guard differs from the installed workflow")
        prior = next((item for item in entries if Path(item.root) == root), None)
        if prior and entry and entry != prior:
            raise ValueError("This project already has a different pinned job")
        if entry and not prior:
            resource_review.inputs(root).require_inputs(
                root, read_json(Path(entry.plan))["references"]
            )
            if Path(entry.out).exists():
                raise ValueError("Use a fresh history directory")
            entries.append(entry)
        if root not in roots:
            roots.append(root)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker.parent.mkdir(mode=0o700, exist_ok=True)
        resources = project_resources(root, prior or entry)
        ensure_project(root, initialized=True)
        # A crash between these writes leaves a marker that can only deny access.
        if not marker.exists():
            _save(marker, host.MARKER_DATA)
        _save(
            registry,
            dict(
                version="astrally.host/1",
                protected_roots=list(map(str, roots)),
                workflow_sha256=transitions.POLICY_SHA256,
                projects=[item.model_dump() for item in entries],
            ),
        )
        return dict(
            project=str(root),
            protected=True,
            workflow_sha256=transitions.POLICY_SHA256,
            job_pinned=bool(prior or entry),
            status="plan_pinned" if prior or entry else "awaiting_plan",
            project_resources=resources,
            lispect=proof,
            certified=False,
        )


def command(args):
    try:
        result = initialize(args.directory, args.plan, args.pin, args.out)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"astrally init: {exc}", file=sys.stderr)
        return 2


def register(commands):
    resource_review.register(commands)
    init = commands.add_parser(
        "init", help="Protect one production project with the installed Lispect workflow"
    )
    init.add_argument("directory", type=Path, nargs="?", default=Path.cwd())
    init.add_argument("--plan", type=Path, help="Host-approved plan relative to the project root")
    init.add_argument("--pin", help="Independent SHA-256 pin for the plan")
    init.add_argument("--out", type=Path, help="Project-relative history directory")
    init.set_defaults(func=command)
