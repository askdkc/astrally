"""Host-owned independent reviews. No writer or trust overrides in the maker API."""

from pathlib import Path

from astrally.movie.project import fingerprint, read_json, sha256

REVIEWS = Path("/etc/astrally/reviews")
HEAD = ("identity", "hair_attachment", "ear_contact", "profile", "orbit", "whole")
APPEARANCE = ("identity", "naturalness", "artistic_quality", "materials", "orbit")


def request(kind, reference, source, files, checks):
    payload = dict(
        version="astrally.visual/1",
        kind=kind,
        reference_lock=reference,
        source_sha256=source,
        evidence=files,
        checks=sorted(checks),
    )
    return dict(payload=payload, review_id=fingerprint(payload))


def head_request(folder, source, pin):
    from astrally.face.head_check import VIEWS
    from astrally.face.regions import ORBIT

    files = ["guard.json", "reopened/shape.json", "layers/layers.json", "layers/contact.json"]
    for name in VIEWS:
        files.extend([f"reopened/{name}.png", f"reopened/{name}-ids.png"])
        files.extend(f"layers/{name}-{layer}.png" for layer in ("head", "hair", "assembly"))
    files.extend(f"reopened/orbit-{i:02}.png" for i in range(len(ORBIT)))
    return request("head", pin, source, {name: sha256(folder / name) for name in files}, HEAD)


def read_review(challenge, producer="Astra"):
    """The host, not a name or key supplied with the work, authenticates this channel."""
    token = fingerprint(challenge["payload"])
    if challenge["review_id"] != token:
        raise ValueError("Changed independent review request")
    path = REVIEWS / f"{token}.json"
    if path.is_symlink() or REVIEWS.is_symlink():
        raise ValueError("Linked independent review")
    if not path.exists():
        return None
    return validate(challenge, read_json(path), producer)


def validate(challenge, data, producer):
    token = fingerprint(challenge["payload"])
    name = data.get("reviewer")
    checks = data.get("checks")
    if (
        set(data) != {"review_id", "reviewer", "checks", "observations"}
        or data["review_id"] != token
        or not isinstance(name, str)
        or " ".join(name.casefold().split())
        in {"", "self", "codex", "astra", producer.strip().casefold()}
        or not isinstance(checks, dict)
        or sorted(checks) != challenge["payload"]["checks"]
        or any(v not in ("pass", "revise") for v in checks.values())
        or not isinstance(data["observations"], dict)
        or data["observations"].keys() != checks.keys()
        or any(not isinstance(v, str) or not v.strip() for v in data["observations"].values())
    ):
        raise ValueError("Incomplete or stale independent review")
    return data


def approved_head(folder, source, pin):
    path = folder / "review-request.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError("Missing independent head review request")
    challenge = head_request(folder, source, pin)
    if read_json(path) != challenge:
        raise ValueError("Changed independent head review evidence")
    review = read_review(challenge)
    if not review or any(v != "pass" for v in review["checks"].values()):
        raise ValueError("Missing independent visual acceptance of this head and hair")
    return dict(**review, source_sha256=source, reference_lock=pin, challenge=challenge)
