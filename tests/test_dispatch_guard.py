from types import SimpleNamespace

import pytest

from astrally.production.dispatch_guard import prove_dispatch


def setup(root):
    panel = SimpleNamespace(id="shot", image=SimpleNamespace(sha256="a" * 64))
    job = SimpleNamespace(
        root=root,
        out=root / "stage",
        intent=dict(dispatch=True, review_required=False),
        state=SimpleNamespace(board=SimpleNamespace(panels=[panel]), digest="b" * 64),
        pins={"lock": "c" * 64},
        operation="parts",
        shot=None,
        require_mcp=False,
        profile="female-bob",
        plan=lambda: {"route": "parts"},
        missing=set(),
        cast={"main": True},
    )
    receipt = dict(result=dict(ok=True))
    e = dict(
        intent=job.intent,
        operation="parts",
        shot=None,
        require_mcp=False,
        out="stage",
        inputs=job.pins,
        context_sha256="c" * 64,
        inventory_sha256="d" * 64,
        board_sha256="b" * 64,
        panels={"shot": "a" * 64},
        plan=job.plan(),
        prepared=dict(sources={}, preflight=dict(conflicts=0, unmeasured=0)),
        character=dict(connected=True, profile=job.profile, fit_proof=receipt, preflight=receipt),
    )
    return job, e


def test_valid_cast(tmp_path):
    job, e = setup(tmp_path)
    assert prove_dispatch(job, e, {})["status"] == "proved"


@pytest.mark.parametrize(
    "missing",
    [
        "intent",
        "operation",
        "out",
        "inputs",
        "context_sha256",
        "inventory_sha256",
        "panels",
        "plan",
        "prepared",
        "character",
        "board_sha256",
    ],
)
def test_incomplete_preparation_rejected_by_lispect(tmp_path, missing):
    job, e = setup(tmp_path)
    del e[missing]
    with pytest.raises(ValueError, match="Lispect rejected"):
        prove_dispatch(job, e, {})


def test_no_conflicting_or_extra_sources(tmp_path):
    job, e = setup(tmp_path)
    with pytest.raises(ValueError, match="Lispect rejected"):
        prove_dispatch(job, e, {"new.sculta": "unexpected"})
    e["prepared"]["preflight"]["conflicts"] = 1
    with pytest.raises(ValueError, match="Lispect rejected"):
        prove_dispatch(job, e, {})
