"""Host registrations are outside projects and are never writable through MCP."""

from pathlib import Path

from astrally.movie.project import Record, Sha, Text, read_json

REGISTRY = Path("/etc/astrally/supervision.json")


class Registration(Record):
    root: Text
    plan: Text
    pin: Sha
    out: Text
    workflow_sha256: Sha


def registrations():
    if REGISTRY.is_symlink():
        raise ValueError("Linked supervision registry")
    try:
        config = read_json(REGISTRY)
    except FileNotFoundError:
        return []
    if set(config) != {"projects"} or not isinstance(config["projects"], list):
        raise ValueError("Invalid supervision registry")
    result = []
    for data in config["projects"]:
        entry = Registration.model_validate(data)
        paths = [Path(p) for p in (entry.root, entry.plan, entry.out)]
        if any(p.resolve() != p for p in paths) or not paths[1].is_relative_to(paths[0]):
            raise ValueError("Expected canonical registered paths and a project plan")
        result.append(entry)
    return result


def enforce(paths, *, job=None, server=False):
    projects = registrations()
    if not projects:
        return
    resolved = {Path(p).resolve() for p in paths}
    for item in projects:
        roots = (Path(item.root), Path(item.out))
        if not any(
            p.is_relative_to(r) or (server and r.is_relative_to(p)) for r in roots for p in resolved
        ):
            continue
        from .transitions import POLICY_SHA256

        if job != (Path(item.plan), item.pin, Path(item.out), POLICY_SHA256) or (
            item.workflow_sha256 != POLICY_SHA256
        ):
            raise ValueError("Host-supervised project requires its pinned agent supervise job")


def dispatch(args, argv):
    if not REGISTRY.is_symlink() and not REGISTRY.exists():
        return
    if args.command == "version" or (
        args.command == "agent" and args.action in {"policy", "context", "preflight"}
    ):
        return
    job = None
    if args.command == "agent" and args.action == "supervise":
        from .transitions import POLICY_SHA256

        job = (args.plan.resolve(), args.pin, args.out.resolve(), POLICY_SHA256)
    # Include argparse paths, attached -o values and positional strings from legacy tools.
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
