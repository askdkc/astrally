"""Collect completion events from separate ephemeral Codex processes, never from model text."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

from astrally.movie.project import fingerprint

_ACTIVE = ContextVar("studio_live_calls", default=None)
_REQUIRED_IMAGES = ContextVar("studio_required_images", default=None)


def required(plan):
    studio = getattr(plan, "studio", getattr(plan, "spec", None))
    return studio is not None and (studio.kind in ("film", "character"))


def active():
    return _ACTIVE.get() is not None


def current_thread():
    return _ACTIVE.get()[-1]["thread"]


def completed(role, stream, prompt, images, answer, *, sources=()):
    events = [json.loads(line) for line in stream.splitlines() if line.strip()]
    starts = [e for e in events if e["type"] == "thread.started"]
    turns = [e for e in events if e["type"] == "turn.completed"]
    messages = [
        e["item"]
        for e in events
        if e["type"] == "item.completed" and e["item"]["type"] == "agent_message"
    ]
    if (
        len(starts) != 1
        or len(turns) != 1
        or events[-1]["type"] != "turn.completed"
        or any(e["type"] in ("error", "turn.failed") for e in events)
        or not messages
        or json.loads(messages[-1]["text"]) != answer
    ):
        raise ValueError("Incomplete or inconsistent Codex session")
    usage = turns[0]["usage"]
    if not all(type(usage[k]) is int and usage[k] > 0 for k in ("input_tokens", "output_tokens")):
        raise ValueError("Missing Codex usage")
    coverage = {}
    required = _REQUIRED_IMAGES.get()
    if required is not None:
        from .studio_job import prove

        if len(images) != len(sources):
            raise ValueError("Missing session image sources")
        observed = required.intersection(sources)
        coverage["panel_inputs"] = prove(len(required), len(observed), len(required - observed))
    _ACTIVE.get().append(
        dict(
            role=role,
            thread=str(UUID(starts[0]["thread_id"])),
            input_sha256=fingerprint([prompt, images]),
            answer_sha256=fingerprint(answer),
            images=len(images),
            tokens=usage["output_tokens"],
            **coverage,
        )
    )


@contextmanager
def collect():
    calls = []
    token = _ACTIVE.set(calls)
    try:
        yield calls
    finally:
        _ACTIVE.reset(token)


@contextmanager
def require_images(paths):
    token = _REQUIRED_IMAGES.set(paths)
    try:
        yield
    finally:
        _REQUIRED_IMAGES.reset(token)


def merge_design(calls):
    """Merge one completed designer session into the host's ordered evidence."""
    check(calls, ["designer"])
    _ACTIVE.get().extend(calls)


def invoke(worker, folder, packet, writable):
    from .studio_character import required_images

    with require_images(required_images(worker, folder, packet)), collect() as calls:
        result = worker.run(folder, packet, writable)
    if not calls or any(c["role"] != worker.role for c in calls):
        raise ValueError("Live Codex execution required for " + worker.role)
    packet["_sessions"] = calls
    return result


def check(calls, expected):
    if not isinstance(calls, list) or [c["role"] for c in calls] != expected:
        raise ValueError("Incomplete live AI workflow")
    if len(set(c["thread"] for c in calls)) != len(calls):
        raise ValueError("Separate live AI sessions required")
    for call in calls:
        if (
            str(UUID(call["thread"])) != call["thread"]
            or call["tokens"] <= 0
            or any(len(bytes.fromhex(call[k])) != 32 for k in ("input_sha256", "answer_sha256"))
        ):
            raise ValueError("Invalid AI execution record")


def seal(plan, evidence, calls):
    from .ai_team import signing_key

    data = dict(evidence=evidence, calls=calls)
    signature = signing_key(plan.review_key).sign(
        ("astrally.sessions/1 " + fingerprint(data)).encode()
    )
    return dict(**data, signature=signature.hex())


def verify(plan, receipt, evidence, expected):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    check(receipt["calls"], expected)
    data = dict(evidence=evidence, calls=receipt["calls"])
    if evidence != receipt["evidence"]:
        raise ValueError("Unbound AI session evidence")
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(plan.review_key))
        key.verify(
            bytes.fromhex(receipt["signature"]),
            ("astrally.sessions/1 " + fingerprint(data)).encode(),
        )
    except InvalidSignature as exc:
        raise ValueError("Invalid AI session signature") from exc
