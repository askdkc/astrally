"""Closed cel motion policy shared by Blender, StandRig and the release verifier.

Only bounded integers enter Lispect. Callers measure coverage and classify
overlap from the artwork. Production additionally binds every raster digest
to the independently reviewed inventory before motion is accepted.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __package__:
    from astrally import lispect
else:
    # The standalone Blender worker loads this file by absolute path.
    import runpy
    from types import SimpleNamespace

    lispect = SimpleNamespace(**runpy.run_path(str(Path(__file__).parent.parent / "lispect.py")))

# A clean backing has no shared detail. There is deliberately no user-supplied
# "clean" override. 0 = separate art, 1 = shared detail, all other tags invalid.
LAW = """
(defun allow-cel ((known i64) (kind i64) (relative i64) (warp i64)) i64
  (if (and (= known 1) (= warp 0)
           (or (= kind 0) (and (= kind 1) (= relative 0)))) 1 0))
(defthm no-drifting-copy ((relative i64))
  (requires (> relative 0))
  (= (allow-cel 1 1 relative 0) 0))
(defthm deny-unknown-and-warp ((known i64) (kind i64) (relative i64) (warp i64))
  (requires (or (not (= known 1)) (not (= warp 0)) (< kind 0) (> kind 1)))
  (= (allow-cel known kind relative warp) 0))
(defthm independent-or-registered ((relative i64))
  (requires (>= relative 0))
  (and (= (allow-cel 1 0 relative 0) 1) (= (allow-cel 1 1 0 0) 1)))
"""


def tool_path():
    # Never resolve Lispect, Z3 or a Blender override from the job's environment.
    import pwd

    home = pwd.getpwuid(os.getuid()).pw_dir
    return f"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:{home}/.local/bin"


def program(facts, frames):
    keys = {"frames", "expected_pairs", "checked_pairs", "copies", "drifting", "warps", "unknown"}
    if (
        not isinstance(facts, dict)
        or facts.keys() != keys
        or any(type(n) is not int or not 0 <= n < 2**63 for n in [frames, *facts.values()])
        or not frames
    ):
        raise ValueError("Invalid cel motion evidence")
    # Every co-exposure contributes to checked_pairs, even if it is disjoint.
    # Check the worst member of each nonempty class, and require total coverage.
    return (
        LAW
        + f"""
(defthm measured-exposures ((n i64))
  (requires (= n {frames}))
  (and (= n {facts["frames"]})
       (= {facts["checked_pairs"]} {facts["expected_pairs"]})
       (<= {facts["copies"]} {facts["checked_pairs"]})
       (<= {facts["drifting"]} {facts["copies"]})
       (= (allow-cel (if (= {facts["unknown"]} 0) 1 0) 0 1 {facts["warps"]}) 1)
       (= (allow-cel 1 1 {facts["drifting"]} 0) 1)))
"""
    )


def prove_cels(facts, frames):
    return verify_program(program(facts, frames), 4)


def run_lispect(compiler, action, source, subject, **options):
    result = subprocess.run(
        [compiler, "--json", action, "-"],
        input=source,
        text=True,
        capture_output=True,
        check=False,
        **options,
    )
    if result.returncode:
        raise ValueError(f"Lispect rejected {subject}: {(result.stderr or result.stdout)[:500]}")
    answer = json.loads(result.stdout)
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        raise ValueError(f"Incomplete Lispect {subject} proof")
    return answer


def verify_batches(source, count, compiler, subject, verify, **options):
    """Split only generated programs with shared definitions then closed theorems."""
    workers = min(4, os.cpu_count() or 1, count)
    if count < 4 or workers < 2:
        return verify(source, count)
    prefix, *laws = re.split(r"(?m)^(?=\(defthm )", source)
    if len(laws) != count or any("(defun " in law for law in laws):
        return verify(source, count)

    # Check the original unit first, including cross-batch name collisions.
    checked = run_lispect(compiler, "check", source, subject, **options)
    if type(checked.get("theorems")) is not int or checked["theorems"] != count:
        raise ValueError(f"Incomplete Lispect {subject} proof")
    size = (count + workers - 1) // workers
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = []
        for start in range(0, count, size):
            batch = laws[start : start + size]
            jobs.append(pool.submit(verify, prefix + "".join(batch), len(batch)))
        for job in jobs:
            job.result()


_CONSTANT = re.compile(r"-?(?:0|[1-9][0-9]{0,18})\Z")
_NAME = re.compile(r"[a-z][a-z0-9-]*\Z")
_TOTAL = {"+", "-", "*", "=", "/=", "<", "<=", ">", ">=", "and", "or", "not", "if"}


def _i64(value):
    return (
        isinstance(value, str)
        and _CONSTANT.fullmatch(value) is not None
        and -(2**63) <= int(value) < 2**63
    )


def _closed_units(source, count):
    """Recognise theorems whose domain is a single explicitly bound tuple."""
    forms = []
    stack = [forms]
    if len(source) > 2_000_000:
        return None
    for token in re.findall(r"[^()\s]+|[()]", source):
        if token == "(":
            if len(stack) > 128:
                return None
            form = []
            stack[-1].append(form)
            stack.append(form)
        elif token == ")":
            if len(stack) == 1:
                return None
            stack.pop()
        else:
            stack[-1].append(token)
    if len(stack) != 1 or not count or len(forms) != count:
        return None

    def body_text(form, names):
        if isinstance(form, list):
            if not form or not isinstance(form[0], str) or form[0] not in _TOTAL:
                raise ValueError
            return "(" + " ".join([form[0], *(body_text(v, names) for v in form[1:])]) + ")"
        if form in names or form in ("true", "false") or _i64(form):
            return form
        raise ValueError

    expressions = {}
    for unit in forms:
        match unit:
            case ["defthm", str(name), [[str(variable), "i64"]],
                  ["requires", ["=", str(binding), str(value)]], body] if (
                variable == binding and _NAME.fullmatch(variable) and _i64(value)
                and variable not in {"true", "false"}
            ):
                names = {variable}
            case ["defthm", str(name), [], body]:
                names = set()
            case _:
                return None
        if not _NAME.fullmatch(name) or name in expressions:
            return None
        try:
            expression = body_text(body, names)
        except ValueError:
            return None
        if names:
            expression = f"(let (({variable} {value})) {expression})"
        expressions[name] = f"(print (if {expression} 1 0))"
    return expressions


def _verify_closed(source, count, subject):
    """Use Lispect's own type checker and evaluator for finite singleton domains."""
    units = _closed_units(source, count)
    if not units or not (compiler := lispect.native_binary()):
        return False
    options = dict(env={"PATH": ""}, cwd=Path(compiler).parent, timeout=60)
    checked = run_lispect(compiler, "check", source, subject, **options)
    if type(checked.get("theorems")) is not int or checked["theorems"] != count:
        raise ValueError(f"Incomplete Lispect {subject} proof")
    result = subprocess.run(
        [compiler, "run", "--arm64", "-"],
        input="\n".join(units.values()),
        capture_output=True,
        text=True,
        check=False,
        **options,
    )
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != count or any(line not in {"0", "1"} for line in lines):
        raise ValueError(f"Incomplete Lispect {subject} proof: {result.stderr[:500]}")
    for name, truth in zip(units, lines, strict=True):
        if truth != "1":
            raise ValueError(f"Lispect rejected {subject}: {name} is false")
    return True


def verify_program(source, count, *, subject="cel motion", executable=None):
    path = tool_path()
    receipt = dict(
        program_sha256=hashlib.sha256(source.encode()).hexdigest(),
        status="proved",
        theorems=count,
        obligations=2 * count,
    )
    if not shutil.which("z3", path=path):
        if executable is None and _verify_closed(source, count, subject):
            return receipt
        raise ValueError(f"Lispect and Z3 are required for {subject}")
    compiler = executable or lispect.compiler(trusted_path=path)
    if not compiler:
        raise ValueError(f"Lispect and Z3 are required for {subject}")

    def verify(batch, size):
        answer = run_lispect(compiler, "verify", batch, subject, **options)
        if (
            type(answer.get("theorems")) is not int
            or type(answer.get("obligations")) is not int
            or answer["theorems"] != size
            or answer["obligations"] != 2 * size
        ):
            raise ValueError(f"Incomplete Lispect {subject} proof")

    options = dict(
        env=lispect.compiler_env(compiler, trusted_path=path),
        cwd=Path(compiler).parent,
        timeout=60,
    )
    verify_batches(source, count, compiler, subject, verify, **options)
    return receipt


def measurements():
    return dict(
        frames=0, expected_pairs=0, checked_pairs=0, copies=0, drifting=0, warps=0, unknown=0
    )
