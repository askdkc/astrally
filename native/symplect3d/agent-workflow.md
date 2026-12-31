# Agent workflow

Use [AGENTS.md](../AGENTS.md) for the invariants and exact CI commands.
[CONTRIBUTING.md](../CONTRIBUTING.md) covers setup, GPU tests, smoke renders
and release policy. Run examples from the repository root.

## 1. Write one spec per task

Fill this in before editing. Keep it with the task or in the PR draft.

```text
Issue, base commit and branch:
Goal and non-goals:
Allowed files and interfaces:
Acceptance criteria (input, expected output, units, tolerance):
Checks and evidence (commands, scenes, frames, threads, baseline):
Stop conditions (budget, attempts, blockers):
Independent reviewer and required artifacts:
```

For example, an optimization must preserve every Beauty, Clay and QA byte
at 1 and 4 threads and reduce CPU time beyond the measured noise. After three
failed attempts, stop, remove only the unsuccessful changes and report the
measurements. Stop earlier if a fix would exceed scope or break an invariant.

## 2. Implement and verify

Record the starting revision and reproduce the problem. Make the smallest
change that meets the spec. Run the focused tests and the required checks
in AGENTS.md. Update all three guides when measured values or test counts
change. Document intentional output changes in the changelog.

For every new bit-exactness, geometry or physics regression test, prove that
it detects the intended failure.

1. Run the new test on the correct implementation. Check that it ran and passed.
2. In an isolated working copy, change one relevant operation in the implementation.
   For example, flip one result bit, shift a hit boundary or reverse a force.
   Leave the test and expected values untouched.
3. Rerun the same test. Require a failure at the intended assertion. A build
   error, zero selected tests or an unrelated failure proves nothing. If the
   mutation survives, strengthen the test and repeat.
4. Remove only the injected fault, inspect the diff and rerun the test and
   affected suite. Record the command, mutation, failing assertion and clean
   rerun. Never commit a mutation.

Collect evidence appropriate to the change.

- **GPU or shared kernels.** Run the driver-backed tests in CONTRIBUTING.md
  with `SYMPLECT3D_REQUIRE_GPU=1`. Record the backend and adapter, including
  software adapters. If unavailable, identify which runtime checks remain open.
- **Rendering.** Run both smoke scenes and diagnostics in CONTRIBUTING.md.
  Check both reports against AGENTS.md and save matched frames for review.
- **Performance.** Follow the [benchmark procedure](../benchmarks/README.md).
  Build base and candidate separately. Keep inputs and build settings fixed,
  compare hashes and report CPU time, wall time, repeats, thread counts and
  noise with the benchmark JSON. Discard changes without a demonstrated gain.

## 3. Review the change blind

Give an independent reviewer only the acceptance criteria, diff, rendered
artifacts and raw benchmark or QA JSON as applicable. Withhold the author's
rationale, predicted gains and previous verdicts until findings are recorded.
A human or a fresh agent can review. A different model can help when available.
If only self-review is possible, label it and leave independent review pending.

- [ ] Trace changed inputs and failure paths. Check scope, compatibility,
      deterministic arithmetic and CPU/GPU agreement against the invariants.
- [ ] Check boundary cases, test selection and what each assertion would catch.
      Check evidence against the actual revisions, settings and output hashes.
- [ ] For render changes, follow the visual inspection steps in section 4.
      Record coverage and gaps.
- [ ] For each finding give severity, file and line or frame and coordinates,
      reproduction steps, expected and observed behavior, and confidence.

After recording the independent verdict, compare notes with the author.
Resolve findings or explain remaining risks. Repeat affected checks and review
on the corrected diff.

## 4. Inspect the visual evidence

On revisions with `scripts/review_sheet.py` (issue #103), use the matched
smoke frames for a pass comparison. Repeat for `snow_shore_macro`.

```bash
scene=sunset_pole_clouds
python3 scripts/review_sheet.py --beauty "out/$scene/beauty_0000.png" \
  --clay "out/$scene/clay_0000.png" --out-dir "out/review/$scene"
```

For motion, put consecutive, numbered Beauty frames from one shot in
`out/sequence/`. Keep different passes and shots separate. Change the
zero-based `--strip-start` index to inspect other parts of the shot.

```bash
python3 scripts/review_sheet.py out/sequence --pattern 'beauty_*.png' \
  --strip-start 0 --out-dir out/review/motion
```

Open `contact.png`, the crops and the strip. Use `review_packet.json` to map
samples back to the source. Only a sequence of frames can show motion.
If the script is absent, inspect the original PNGs manually with the same
checklist and mark sheet generation unavailable.

1. Survey evenly spaced frames for composition, clipping and crushed shadows.
2. Compare Beauty and Clay silhouettes. Inspect edges, shadow boundaries and
   waterlines at 1:1 and 3× for gaps, stair steps, banding or repeating noise.
   Both passes can share the same hole and still have perfect parity.
3. For motion, inspect the same region across 6–8 consecutive frames around
   suspected pops or flicker. Compare neighboring frames and local residuals.
   A large residual alone cannot establish a defect.
4. Record scene, pass, source frame, top-left pixel coordinates `(x, y)`,
   crop size, visible symptom and measured metric with units if available.
   Separate suspected causes and uninspected regions from observations.

## 5. Open the PR and confirm CI

Review the staged files and author and committer identities. Remove private
details from logs, screenshots and reports. Review the result yourself.
When authorized, open a focused PR with this record and update it after CI.

```text
Issue, scope and acceptance criteria:
AI assistance (who handled design, implementation, tests and review):
Human review and decisions:
Measured results (revision, environment, commands, inputs, units, artifacts):
Mutation and independent review findings, fixes and reruns:
Visual observations and inspected ranges:
Estimates or hypotheses (assumptions and method):
Unverified checks, reasons and remaining risks:
CI run, PR head, tested merge commit and four job results:
```

List only roles actually performed. Mark absent assistance as none, unavailable
checks as pending and irrelevant checks as inapplicable with a reason.

### Acceptance checklist

- [ ] Each criterion in the spec has supporting evidence. Recheck any fixes.
- [ ] Record the blind review outcome and any remaining gaps in verification.
- [ ] Check the public diff, commit identities and AI role descriptions.
- [ ] Match the latest PR head to the [Checks workflow](../.github/workflows/checks.yml)
      run and its logged test commit. A PR run tests a merge with the base branch.
      Confirm all four jobs succeeded before merge. Repeat after any new push.

| Job | Evidence |
| --- | --- |
| Rust 1.85.0 / Linux | MSRV, full Rust block |
| Rust stable / Linux | Full Rust block |
| Rust stable / Windows | Default tests |
| Python scripts / Linux | Python 3.10 unit tests |

The [macOS workflow](../.github/workflows/macos.yml) runs the default tests on
`main` after merges and daily, not on pull requests. Check its latest run after
a merge.

CI compiles GPU code. Runtime GPU behavior, image quality and speed require
separate evidence.

## Maintaining the contract

When editing these documents or Checks, run this lightweight check from the
root. It compares the command blocks with the workflow's single-line checks
and verifies relative file links. Run the actual checks for execution results.

```bash
python3 - <<'PY'
from pathlib import Path
import re

entry = Path("AGENTS.md")
ci = Path(".github/workflows/checks.yml").read_text()
text = entry.read_text()
blocks = re.findall(r"^```bash\n(.*?)^```$", text, re.M | re.S)
listed = {line for block in blocks for line in block.splitlines() if line}
flags = re.search(r'^  RUSTDOCFLAGS: (.+)$', ci, re.M)
if not flags:
    raise SystemExit("Missing workflow RUSTDOCFLAGS")
expected = set()
for cmd in re.findall(r"^ +run: (cargo .+|python -m unittest .+)$", ci, re.M):
    if cmd.startswith("cargo doc "):
        cmd = f"RUSTDOCFLAGS={flags[1]} {cmd}"
    expected.add(cmd)
if not expected or expected != listed:
    raise SystemExit(f"Check command differences: {expected ^ listed}")
for doc in (entry, Path("docs/agent-workflow.md")):
    for link in re.findall(r"\]\(([^)]+)\)", doc.read_text()):
        if not (doc.parent / link).is_file():
            raise SystemExit(f"Broken link in {doc}: {link}")
PY
```
