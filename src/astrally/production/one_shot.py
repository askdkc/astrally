"""Signed original-character transactions on a fresh, unregistered output tree.

The host owns the brief, workers and paths. This entry never handles registered
projects, imported programs, user-supplied plans, approval flags or existing art.
"""

from pathlib import Path

from cryptography.exceptions import InvalidSignature

from astrally.movie.project import fingerprint, read_json, sha256
from astrally.scripts.cel_law import verify_program

from . import ai_team, host_policy, initialization, studio_master, supervision, transitions
from .board import write_once
from .gates import local

REQUEST = "original-character.json"


def _payload(project, pin):
    return (
        "astrally.original-character/1 "
        + fingerprint(dict(root=str(project), plan=pin, policy=transitions.POLICY_SHA256))
    ).encode()


def _scope(project, plan):
    host_policy.enforce([Path.cwd(), project, project / "job.json", project / "history"])
    if (
        project.resolve() != project
        or not plan.studio
        or not plan.studio.drafting
        or not plan.studio.automatic_design
        or not plan.studio.layered_mouth
        or plan.studio.humanoit != "portrait"
        or plan.references
        or set(plan.views) != set(studio_master.PAIRS)
        or plan.blender
        or plan.target
        or plan.prior_task
    ):
        raise ValueError("Expected an original character request with both portrait pairs")


def seal_request(project, plan):
    _scope(project, plan)
    pin = sha256(local(project, "job.json"))
    key = ai_team.signing_key(plan.review_key)
    write_once(project / REQUEST, dict(pin=pin, signature=key.sign(_payload(project, pin)).hex()))


def authorize(project):
    path = local(project, "job.json")
    pin = sha256(path)
    plan = supervision.Plan.model_validate(read_json(path))
    _scope(project, plan)
    request = read_json(local(project, REQUEST))
    key = ai_team.signing_key(plan.review_key).public_key()
    try:
        key.verify(bytes.fromhex(request["signature"]), _payload(project, pin))
    except (ValueError, InvalidSignature) as exc:
        raise ValueError("Invalid original character request signature") from exc
    if request["pin"] != pin:
        raise ValueError("Changed original character plan")
    initialization._bind(project, path, pin, project / "history")
    return plan, pin


def execute(project, budget, *, through_art=False):
    plan, pin = authorize(project)
    path = project / "job.json"
    history = project / "history"
    receipt = sha256(local(project, REQUEST))
    verify_program(transitions.source(), 7, subject="original character workflow")

    def check():
        _scope(project, plan)
        if sha256(local(project, "job.json")) != pin or sha256(local(project, REQUEST)) != receipt:
            raise ValueError("Changed original character request")

    result = supervision._run_pinned(path, pin, history, plan, None, budget, check, isolated=True)
    check()
    result.update(project=str(project), engine="character")
    if through_art or result["status"] != "awaiting_sheet":
        return result
    from .design_model import build

    return build(project, plan, result, check)
