"""The host can dispatch only the numeric capability returned and proved by Lispect."""

import hashlib
import shutil
import subprocess
from pathlib import Path

from astrally.movie.project import sha256
from astrally.scripts.cel_law import tool_path, verify_program

POLICY = Path(__file__).with_name("workflow.lisp")
POLICY_SHA256 = "8ab8ebfe9b8f412a2456151a5f14ccbafa5cb94b5caa0ed7513ecde466edd613"
TOOLS = (
    "blocked",
    "astrally_context",
    "astrally_face_inventory",
    "astrally_workflow_inventory",
    "astrally_workflow_artwork",
    "astrally_plan",
    "astrally_workflow_prepare",
    "astrally_workflow_execute",
    "review_pending",
)
ACTIONS = (
    "blocked",
    "baseline",
    "diagnose_repair",
    "compare",
    "alternative",
    "independent_redesign",
    "targeted",
    "research",
)


def source():
    law = POLICY.read_bytes()
    if POLICY.is_symlink() or hashlib.sha256(law).hexdigest() != POLICY_SHA256:
        raise ValueError("changed workflow policy")
    return law.decode("utf-8")


def evaluate(function, *args, claims="true"):
    if function not in {"next-tool", "strategy", "advance", "finish", "head-stage"} or any(
        type(n) is not int or not 0 <= n < 2**31 for n in args
    ):
        raise ValueError("Invalid workflow facts")
    path = tool_path()
    compiler = shutil.which("lispect", path=path)
    if not compiler:
        raise ValueError("Missing Lispect")
    law = source()
    expr = f"({function} {' '.join(map(str, args))})"
    # eval also runs defthm forms. Only evaluate the pinned definitions here.
    # The complete policy and the actual decision are proved together below.
    definitions = law.partition("(defthm ")[0]
    result = subprocess.run(
        [compiler, "eval", definitions + "\n" + expr],
        env={"PATH": path},
        cwd=Path(compiler).parent,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    answer = result.stdout.strip()
    if result.returncode or answer not in {str(i) for i in range(9)}:
        raise ValueError("Lispect failed to select a workflow transition")
    program = (
        law
        + f"""
(defthm actual-transition ((x i64)) (requires (= x {answer}))
  (and (= {expr} x) {claims}))
"""
    )
    proof = verify_program(program, 8, subject="workflow transition")
    if sha256(POLICY) != POLICY_SHA256:
        raise ValueError("Changed workflow policy")
    return int(answer), dict(**proof, policy_sha256=POLICY_SHA256, decision=int(answer))


def next_tool(done, cast, pending):
    selected, _ = evaluate(
        "next-tool", TOOLS.index(done) if done else 0, int(bool(cast)), len(pending)
    )
    if not selected:
        raise ValueError("Lispect blocked workflow dispatch")
    return TOOLS[selected]
