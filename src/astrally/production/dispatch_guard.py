"""Prove the host's CG prerequisites before issuing or consuming an MCP candidate."""

import hashlib
import re

from astrally.scripts.cel_law import verify_program

LAW = """
(defun dispatch ((intent i64) (context i64) (art i64) (inventory i64)
                 (routing i64) (prepared i64) (cast i64) (character i64)) i64
  (if (and (= intent 1) (= context 1) (= art 1) (= inventory 1)
           (= routing 1) (= prepared 1)
           (or (= cast 0) (and (= cast 1) (= character 1)))) 1 0))
(defthm never-skip ((i i64) (c i64) (a i64) (v i64) (p i64) (s i64) (k i64) (h i64))
  (requires (or (not (= i 1)) (not (= c 1)) (not (= a 1))
                (not (= v 1)) (not (= p 1)) (not (= s 1))
                (and (= k 1) (not (= h 1)))))
  (= (dispatch i c a v p s k h) 0))
"""


def prove_dispatch(job, evidence, sources):
    def digest(key):
        value = evidence.get(key)
        return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None

    expected = {p.id: p.image.sha256 for p in job.state.board.panels}
    plan = evidence.get("plan", {})
    prepared = evidence.get("prepared", {})
    actor = evidence.get("character", {})
    preflight = prepared.get("preflight", {})
    planned = job.plan()
    checks = [
        evidence.get("intent") == job.intent
        and job.intent["dispatch"] is True
        and job.intent["review_required"] is False
        and evidence.get("operation") == job.operation
        and evidence.get("out") == str(job.out.relative_to(job.root))
        and evidence.get("shot") == job.shot
        and evidence.get("require_mcp") is job.require_mcp,
        digest("context_sha256"),
        bool(expected)
        and evidence.get("panels") == expected
        and evidence.get("board_sha256") == job.state.digest,
        digest("inventory_sha256") and evidence.get("inputs") == job.pins,
        bool(planned)
        and all(plan.get(k) == v for k, v in planned.items())
        and (not job.require_mcp or bool(plan.get("mcp"))),
        set(sources) == set(job.missing)
        and prepared.get("sources")
        == {name: hashlib.sha256(text.encode()).hexdigest() for name, text in sources.items()},
        bool(job.cast),
        actor.get("profile") == job.profile
        and actor.get("connected") is True
        and actor.get("preflight", {}).get("result", {}).get("ok") is True
        and actor.get("fit_proof", {}).get("result", {}).get("ok") is True
        and preflight.get("conflicts") == 0
        and preflight.get("unmeasured") == 0,
    ]
    args = " ".join(str(int(ok)) for ok in checks)
    program = LAW + f"(defthm prepared-job ((n i64)) (requires (= n 1)) (= (dispatch {args}) n))"
    proof = verify_program(program, 2, subject="CG workflow dispatch")
    return dict(**proof, program=program)
