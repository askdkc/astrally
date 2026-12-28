# Strict production and release

Local CG work does not require a studio contract, a key directory or signatures.
For an editable portrait use [five-view verification](FaceCreation.md#ローカルの顔制作と5方向照合).
The same measured checks apply with or without signatures. The separate
certification process below applies to explicitly managed productions.

A production lives under a directory with `production.json`. Use one directory per revision. Astrally verifies signed evidence in order and rejects missing, changed or unapproved inputs. Standalone studies, rehearsals, technical previews, board GO and world review decisions carry no delivery authority. Movie release, finish delivery and cinema packaging require signed production evidence even when the project file is absent.

For a standalone Blender character, use the [signed master workflow](BodyMasters.md#drafts-and-approved-character-masters).
The library verifies the saved pose against its own reference contract. Film
stages still require the shot-specific evidence below.

## Lispect workflow supervision

Run `astrally agent policy` to verify the installed
[`workflow.lisp`](../src/astrally/production/workflow.lisp) and inspect the operation
codes, workflow catalog, head stages and policy SHA-256. The scoped server uses
`next-tool`. The supervisor uses `strategy`, `head-stage`, `advance` and `finish`.
The host evaluates a closed expression with Lispect and verifies the actual result
against the same source and its universal theorems before dispatch. Only bounded
integers enter these calls. An unrecognized result, unavailable verifier or changed
program blocks the job. No MCP tool can submit Lisp or choose the policy file.

### Workflow performance checks

The evaluator runs the pinned function definitions. Before dispatch the verifier
checks the complete policy and the decision. For generated programs with four
or more independent theorems, it checks the original unit with
`lispect --json check -` before running up to four concurrent
`lispect --json verify -` processes. Each batch must return the expected
theorem and obligation counts. Receipts retain the full program digest.
No proof or input file hash is reused between decisions.

To compare two trusted source trees, use the same interpreter and installed
tools for both runs. Set `BASE` to the previous checkout. Run from the updated
checkout with unchanged bundled guides.

```sh
PYTHONPATH="$BASE/src" .venv/bin/python tools/benchmark_workflow.py > before.json
PYTHONPATH="$PWD/src" .venv/bin/python tools/benchmark_workflow.py --baseline before.json
```

The benchmark checks output digests and compares five warm timing samples per
case using the median per operation. Lispect proves the seven numeric comparisons.
Machine load affects timings. The transition includes policy verification, so
these measurements overlap. They do not measure rendering or whole-film latency.
Supervision binds its Python implementation to each running contract. Keep the
original checkout for resuming existing histories.

### Host setup

On macOS, run `astrally init` inside a dedicated production directory, or
`astrally init /path/to/project`. Only the operator should initialize a project.
The command preserves existing instructions, verifies Lispect, records
`.astrally/guard.json` and adds a reservation in the local account's
`~/.config/astrally/supervision.json`. The account is resolved from the OS user ID.
The reservation covers the directory and its descendants. A missing project
marker cannot remove the host reservation. A copied marker without a matching
host registration blocks production until the operator initializes that copy.

### Finding existing artwork

`astrally init` reports `project_resources`. Inside an initialized project, including
its subdirectories, `astrally agent context` and the global MCP context refresh
that list from the registered root. Use `astrally agent context --resources-only`
for a short check. Existing registrations need no new `init`. The scan does not
write a cache or change the plan. Global MCP still offers guidance only.

Check `pinned_references` first. Before a plan is pinned, check `draft_references`
for local matches from root-level `job.draft.json` and `job.json`. Inspect `images`,
`media` and the image names inside ZIP `archives`, including earlier work under
`output/`. Paths are relative to `root`. The scan skips hidden directories, dependency
caches, symbolic links and the registered history directory. Check `unavailable`
for empty files, unreadable paths and invalid archives. No ZIP is extracted.

Inspect the actual files before choosing a source. A candidate filename does
not establish its content, provenance or approval. Do not request an upload
just because an existing source was not attached to the chat. Identify a missing
view, inaccessible file or unselected input specifically. If multiple versions
remain plausible, ask which local path to use. Only the host can pin inputs.

### Selecting references and excluding failed work

Registered `agent supervise` jobs automatically classify generated media. No
manual registration is needed. Run `astrally resources list` anywhere under the
project to inspect the effective decisions, the workflow evidence by revision and
the separate manual choices. The agent context exposes winners by stage under
`project_resources.reviewed_by_stage`.

| Outcome | Evidence and effect |
|---|---|
| `hold` | Inspection or signed review is pending, comparison is open, or another revision won. The output stays out of reference candidates. |
| `reject` | A required measurement failed, the inspector reported a technical limit, or the independent reviewer requested revision. Keep the diagnosis and withhold the output. |
| `select` | The revision met all cumulative thresholds, passed authenticated visual review and won the stage. Its media are eligible for that stage. Director acceptance remains separate. |

Each lookup checks the registered plan, contract, revision chain, file hashes,
measurements and review signatures. This also covers previously recorded jobs.
Decisions apply to media produced together in a revision. An unsuccessful trial
does not disqualify unchanged pinned inputs or bytes from a winning stage.
The same project’s copies are matched by content. A changed file or invalid
signature blocks the lookup. Loose reports from other projects confer no approval.

The following commands are optional operator controls. Use paths relative to the
project root. An operator rejection takes precedence over a workflow selection.
Manual selection cannot override a failed or incomplete review.

```sh
astrally resources list
astrally resources select art/front.png art/side.png --reason "Director's reference pair"
astrally resources reject output/bad.png --reason "Incorrect jaw and eye spacing"
astrally agent context --resources-only
astrally resources reset output/bad.png
```

The list includes unfiltered candidates for inspection and the decision log.
The agent sees the filtered list. Files under `tmp`, `scratch`, `failed` and
`rejected` stay out of discovery unless selected or named in a plan or draft.
Once any selection exists, the agent sees only selected file contents and
host-pinned references. Replacing the last selected image leaves the selection
active and empty until the operator selects its replacement or resets the old
decision by SHA-256. Selecting a ZIP selects the entire archive.

Rejection excludes byte-identical copies and ZIPs containing a matching entry.
Transcodes, crops and other edits have different hashes and need separate review.
Rejection wins over a draft or pin. Conflicts block registration or supervision,
including reuse of a rejected repair base. A visual veto prevents the failed
revision from becoming the next repair base. The diagnosis remains available.

Automatic decisions are derived from the job history. Manual choices live in
the local account's Astrally settings, scoped to the registered root. Neither
deletes files, rewrites a job or transfers approval to another project.
Use `reset` with a path or a recorded SHA-256 to remove a manual choice.

### Reusing reviews across related projects

From the receiving project, the operator can link specific registered projects
after their first completed inspection. Run this once for the group.

```sh
astrally resources link ../film-prep ../film-preview ../film-layout
astrally agent context --resources-only
astrally resources list
```

Each link pins the source plan and the latest recorded result at link time.
Lookups recheck the registered source, the revision chain, signatures and files,
including later revisions. Links apply in one direction and stop at the named
projects. A renamed directory, missing checkpoint or altered evidence blocks
the lookup. Use `astrally resources unlink ../film-preview` to explicitly drop
a source. Neither command copies or deletes media.

Only matching SHA-256 contents in the receiving project can appear under
`linked_references` and `reviewed_by_stage`. The former maps local paths to
digests for use in a host plan. If a file is absent, place a verified copy in
the receiving project. Unrelated files with the same name do not qualify.
The inventory prefers a pinned or draft path among duplicates. Review holds
and rejections override selection, including for copies inside ZIP archives.
A source operator's manual selection alone cannot promote unreviewed content.

The host still pins the receiving plan and its local references. Workers see
the matching stages only for the verified files supplied to them. They cannot
open the other projects. No link grants artistic approval or changes a plan.

### Registering a plan

The initial state is `awaiting_plan`. Use `astrally agent policy` to see registered
roots and the number of pinned jobs. Keep the project plan at its root. Set
`PLAN_SHA256` to the digest independently approved by the operator. Register
that plan once, either during initialization or afterwards. Repeating the same
registration is safe. A different plan requires a separate project directory.

```sh
cd /projects/lamp
astrally init --plan job.json --pin "$PLAN_SHA256" --out history
```

After initialization the ordinary launcher, direct production commands,
`agent run` and general-purpose project MCP sessions cannot make changes
through these routes. The global Codex MCP limits an overlapping workspace
to guidance. It checks the restriction again on every call.

On this Mac, registered adapters run under `/usr/bin/sandbox-exec`. Each gets
a fresh copy of its inputs. Maker and designer writes are limited to `work/`.
Inspector and reviewer copies are read-only. The profile does not grant network
access, a shell, access to other projects or permission to run external tools.
Use a self-contained native executable or a Python script with a Python shebang.
The host invokes scripts with its isolated interpreter. A missing sandbox or a
denied worker does not trigger an unrestricted retry. An account registration
does not restrict arbitrary programs launched separately by that same OS user.
Never give the production worker a second execution channel or signing credentials.

Use the following command from a trusted host. It requires four distinct, trusted
executable adapters. No adapter, credential, reviewer or service is installed by
this command. Store the plan, executable paths, runtime, policy, original files,
working history and reviewer credentials outside the maker's write capabilities.
Use separate accounts or sandboxes for workers. Restrict the maker to its assigned
working copy. A temporary directory does not provide process isolation.

```sh
astrally agent supervise /projects/lamp/job.json /projects/lamp/history \
  --pin "$PLAN_SHA256" --maker /opt/studio/make --inspector /opt/studio/measure \
  --designer /opt/studio/redesign --reviewer /opt/studio/review
```

The host supplies an `astrally.supervise/1` JSON object. The following is a template.
Replace all placeholders with lowercase 64-digit hex values. The plan pin is the
SHA-256 of the exact JSON file. Include every input and measurement in the plan.

```json
{
  "version": "astrally.supervise/1",
  "task": "Create the lamp from the approved lighting study.",
  "producer": "Model team",
  "profile": "general",
  "references": {"lamp.png": "<image digest>"},
  "programs": {
    "maker": "<launcher digest>", "inspector": "<launcher digest>",
    "designer": "<launcher digest>", "reviewer": "<launcher digest>"
  },
  "review_key": "<independent reviewer Ed25519 public key>",
  "stages": {
    "shape": {"front_iou": 950000, "side_iou": 950000},
    "lighting": {"highlight_alignment": 950000}
  }
}
```

The host sets the scope and minimums for general workflows. Use `profile: "head"`
with `stages: {}` for the built-in eight stages. Optional head overrides must keep
all stage names in order and can only strengthen requirements. Scores are integers
from 0 to 1,000,000 with higher values better. Boolean checks use 0 or 1,000,000.
The head inspector must measure attachment, intersections, coverage, anatomical
regions, landmarks and orbit evidence using the [face workflow](FaceCreation.md).
Use the existing face and board commands for actual measurement. General workflow
cards are guidance. Each site supplies the applicable independent measurements.
A task can also include a verified `target` and `prior_task` for a pending hold.

As a separate administrative option, a host can install a read-only
`/etc/astrally/supervision.json` containing
`{"projects":[{"root":"/projects/lamp","plan":"/projects/lamp/job.json","pin":"<plan digest>","out":"/var/lib/astrally/lamp","workflow_sha256":"<policy digest>"}]}`.
Use canonical absolute paths. The main CLI rejects other production commands for
the registered working directory and explicit project paths. Regular and scoped
MCP servers reject roots overlapping the registration. Restart existing servers.
Keep general shells, alternate Python entry points, writable installations and
indirect file access out of the agent's capabilities. The registry cannot enforce
OS permissions. Registrations are optional for unprivileged local studies.

### Adapter contract and restarts

Each adapter receives one JSON object on stdin in a fresh directory containing
`references/`. Use absolute executable paths in launchers. Each exit must be zero.
The host checks adapter hashes, inventory, guidance, references and plan on replay.
Maker and designer packets include `project_resources` scoped to the verified
`references/` copy. They cannot select other files from the host's candidate list.
Resume existing histories with the same Astrally build that created their contract.

- The maker writes an editable revision to `work/`. Its input includes the original
  task, stage, cumulative thresholds, references, strategy, workflows, inventory,
  current issues and prior diagnosis. Only the last stage winner (`accepted_base`)
  supplies a disposable `base/` copy. Before the first stage wins there is no base.
  The `best` measurement record can protect partial progress against regression
  without supplying any files. The maker cannot submit a score or acceptance.
- The independent designer gets requirements, references and thresholds without
  history, failed approaches or the base. After three failed repairs of an issue,
  compare that design, a targeted repair and an alternative under identical checks.
  Preserve protected passes. A technical limit requests research and a new trial.
- The inspector independently measures a copy of `work/` and writes only
  `{"evidence":"<supplied digest>","measurements":{"front_iou":960000,"side_iou":970000},"diagnosis":"<specific observation>","technical_limit":false}`
  on stdout. Include all earlier stage checks. Missing checks block progress.
- The independent reviewer gets copies of `work/` and `references/` and a challenge
  containing `review_id` and `payload.checks`. Return a JSON object with that
  `review_id`, a distinct `reviewer`, a `checks` map with `pass` or `revise` for each
  requested item and an `observations` map with a specific observation for each.
  Add `signature` as hex Ed25519 over the ASCII bytes of `astrally.visual/1 ` followed
  by `astrally.movie.project.fingerprint` of the object before adding the signature.
  Keep the signing key with the reviewer. A signature authenticates a record. The
  host remains responsible for assigning an independent reviewer who sees the work.

By default the host continues until a candidate or a blocker. `--budget N` yields
after N new inspected trials. Exit 1 means pending work, 2 means blocked, and 0
means a candidate for the director. Restart the same command to replay the journal
and inspect pending work without rebuilding it. Interrupted builds restart from the
last saved revision. The host must restart a terminated process. Identical retries
cannot count as new repairs. A candidate has no release or certification authority.
Signed film production and delivery still require all applicable receipts.

## Guarded AI workflow

Astrally adds the production block from the README to the project’s `AGENTS.md`
and supplies `ASTRALLY-AI-USAGE.md` if missing. It preserves existing project
instructions. The launcher does this before Codex starts. MCP uses its project
root, agent handoffs use the production root or working directory, and direct
CG commands use the working directory. The packaged guide also travels in the
`usage` field of the agent context. Guarded sessions pin both project files.

Use `astrally agent workflow` as the **only execution channel** for an AI working from an
approved board. It starts a single-job MCP server over stdio. Configure the command and
arguments in the trusted host. Give the model access to that server alone. Keep the
launcher, installation, approvals, input files and process environment under host control.
Do not give the same model a shell, filesystem writes, a general Astrally or Blender
server, or permission to change its own tools. Ordinary `agent run` hands instructions to
a trusted program and cannot enforce its later actions.

Install the MCP extra. After independent artwork review and actual director GO, supply
the existing [v3 board lock](ImageBoard.md) and [board GO](WorldHarness.md) file.
For example, the host can register the following command for a single assembly.

```sh
astrally agent workflow --root /projects/lantern \
  --task 'Build the lantern from the approved drawings.' \
  --board art.lock.json --go go.json --parts parts.json --out revisions/01
```

All file arguments after `--root` are project-relative. Use a fresh output directory
outside the inventory. Pass the director's exact words, any verified `--target` and
pending `--prior-task`. Questions, unresolved approval holds and mismatched requests stop
startup. The host chooses one operation per launch.

| Operation | What is fixed before the model connects |
|---|---|
| `--parts parts.json` | [Component kinds, dimensions, tolerance, placements and master](3D-CREATION-WORKFLOW.md). Use plain Sculta filenames beside the recipe. Existing files are pinned. The model can author only the missing sources. Use self-contained solids without implicit material or transfer files. At least one part must require volume inspection. Use `--require-mcp` to require both bridges. |
| `--reconstruct` | The complete reviewed cast. Opposing views must be measured and compatible. The same cameras drive reconstruction and the saved assembly must pass all eight directions. |
| `--render shot.json --shot hero --reviewed-sha256 DIGEST` | The SHA-256 of the exact independently reviewed [render recipe](AuthoredShots.md) and its board shot. Astrally rechecks source pins, applicable character fit and the saved take. |

For a cast, configure the [pinned Humanoit checkout](FaceAvatar.md) and pass
`--humanoit portrait` or `--humanoit female-bob` for the live preflight. Supply
`--cameras setup.json` for an existing camera setup. Otherwise Astrally registers
the references automatically. The signed route must match the stage 05 choice.

The model calls `astrally_workflow_status` to find the next step.

1. Read `astrally://agent/context` or retrieve all `astrally_context` pages in order.
2. For a cast, run `astrally_face_inventory` for live MCP, Humanoit and Lispect checks.
3. Call `astrally_workflow_inventory`, then `astrally_workflow_artwork` with each panel ID
   as `panel`. Inspect the images. The server can verify retrieval only.
4. Call `astrally_plan` with no arguments. The server uses the original task and recipe.
5. Call `astrally_workflow_prepare` with `{}` or a `sculta` object mapping each filename in
   `author_sculta` to its source text. Pass the returned `candidate_sha256` to
   `astrally_workflow_execute`. Only one execution can start, even with concurrent calls.

At preparation and immediately before execution, Lispect checks the host-selected
task and operation, context and inventory records, every pinned panel, routing and
source digests. A cast also needs the live MCP and Humanoit proofs and complete
opposing-view preflight. The candidate digest includes the dispatch proof.
A missing verifier or a changed proof blocks execution. Panel retrieval does not
establish visual acceptance. Keep the host's existing restrictions in force.

Check `request.json` for input hashes, panel coverage, the plan and applicable proofs.
Only a successful run writes `workflow.json`. To retry interrupted work, start the
same job and repeat live preflight with the same inputs and sources. Reconstruction
reuses checked checkpoints. Other operations retain partial output separately.
A changed request or completed output needs a fresh directory. Output stays pending visual review. Local GO and the
reviewed digest are host attestations. They cannot authenticate a human or authorize
delivery. For managed projects, `production.json` automatically requires signed receipts
through 05 for modeling and 11 for rendering. Set `--require-production` on the host to
reject a missing contract even at startup. The server exposes no signing or release tools.

## Establish the director's intent

Save the verbatim request, including whitespace, in `request`. The director confirms the method, requirements, reference paths, complete cast and delivery clock. Here is a contract for a character-free study.

```json
{
  "version": "astrally.production/1",
  "project": "lantern",
  "request": "Animate the lantern changing color over two seconds.",
  "method": "3d",
  "rationale": "The camera moves around the metal cage.",
  "requirements": {"change": "Keep the cage opaque through the color change."},
  "references": {"cage": "reference/cage.png"},
  "cast": {},
  "moving_camera": true,
  "width": 1280, "height": 720, "fps": 24, "frames": 48
}
```

Each cast entry names a body, rig and any required dynamic hair. For example, `"lead": {"body":"LeadBody","rig":"LeadRig","hands":true,"hair_dynamics":true,"hair":"LeadHair"}`. The supported methods are packed Blender mesh scenes (`3d`) and intentionally layered OpenRaster artwork (`2d`). Rig names are optional for 2D. The current certification path requires integer fps, at least two frames and a MOV or MP4 with one audio stream. Existing low-level tools retain their own format support.

Run `astrally production intent ROOT` and compare the echoed request and pins to the original handoff. Questions and unresolved line-art holds block this step. For other workflows, use `astrally agent run --production ROOT --task … -- PROGRAM` for signed handoffs. Signed cel projects reject arbitrary program launch. From inside a production the agent command finds the contract automatically.

An administrator provisions `/etc/astrally/productions/PROJECT.json` on the verification host. Set `intent_sha256` to the independently checked value from the intent command and `roles` to an object containing every listed role. Each entry has a distinct `name` and `public_key`, the lowercase hex of the raw 32-byte Ed25519 public key. Keep each private key with its owner. Reserve `director` for the human director. A project cannot install its own trust file through Astrally. Protect the verifier, tools, machine configuration and signing accounts from the production agent. Distinct keys establish signing authority. The studio must verify that different people actually hold them.

## Model bindings

For a new 3D production, identify the editable meshes that must survive reconstruction,
specialist work, rigging, motion and camera setup. Add the following fields to the
director's intent before signing. The example protects a handle on the mesh named
`Lantern`. The generated orbit suggests an angle to investigate.

```json
{
  "references": {"drawing": "art/lantern.png", "orbit": "study/turn.mp4"},
  "model_bindings": {
    "handle": {
      "object": "Lantern", "reference": "drawing", "origin": "artwork",
      "feature": "Two handle sockets above the rim", "view": "front"
    },
    "handle_back": {
      "object": "Lantern", "reference": "orbit", "origin": "generated",
      "feature": "Possible occlusion of the rear socket", "view": "rear at 5 s"
    }
  }
}
```

Use `observed` for direct observations, `artwork` for design references and
`generated` for hypotheses. Each bound object needs at least one observed or
artwork reference. Conflicting origins for identical file bytes block intent.
The director and reviewers check attribution and the content of each reference.
The verifier checks bindings and file identity. Record concrete comparisons under
`observations.model.handle` and `observations.model.handle_back` (literal keys
`"model.handle"` and `"model.handle_back"` inside `observations`) at 06 and 07.
Describe any unseen details and the angle or lighting that exposed an error.

Stages 06–10 reopen the signed source and repeat the
[opposing surface checks](3D-CREATION-WORKFLOW.md#保存時に必ず行う形状検査)
for every cast body and every bound mesh. Use direct mesh object names in the
production scene. At 09 and 10 every frame is checked. At 10 each protected
mesh must enter the camera frustum. Inspect `proof.model_geometry` for the
weakest frame and coverage. Lispect checks coverage and the measured minima
alongside the existing role and stage rules. A staging report cannot sign a stage.

Existing contracts may omit `model_bindings`. Without a cast or bindings,
the check requires visible volume in the scene on each inspected frame and
cannot identify which prop matters. Adding bindings changes signed intent.
For an unchanged 3D contract with older receipts, preserve the original
revision and renew receipts from 06 onward on a copy. The new measurements
change the signed payload. The 2D route is unchanged.

## Realistic human faces

Use [3D Face Creation](FaceCreation.md) for each realistic face in a 3D cast.
Pin the actor's `face` policy before signing intent. Production stages 06–10
require the corresponding face receipts and recheck them at publication.

## Cel motion and authority

Signed `method: "2d"` productions default to `workflow: "japanimation-cel"`, including background-only cuts. A cast-free 2D project using a different technique, such as a synthetic color chart, can specify `"workflow": "non-cel"` in the **director contract** before signing. Changing this selection invalidates the trusted intent. Existing 2D projects need fresh evidence from stage 08, or fresh director intent for a non-cel study. The 3D mesh route retains its own checks.

Keep the OpenRaster `source` and observations in the table. For cel work add the following to each stage's `files`.

- At 08 supply the exact PNG files reviewed for animation, e.g. `"cel.harbor": "art/harbor.png"` and `"cel.surf": "art/surf.png"`. Include hidden artwork. A changed or re-encoded PNG needs a fresh review. StandRig verifies stepped poses and co-exposed artwork before creating the scene. In production it also requires these signed files.
- At 09 and 10 add `"recipe": "edit.json"` and one `"scene.SHOT_ID": "shots/SHOT_ID.blend"` per clip. Use paths relative to the recipe for `cel_scene` and paths relative to the production root for stage files. Use a separate revision for camera changes. The verifier audits the actual packed stills, rigid transforms, UVs and projected overlap for every requested frame on both stages. Alternate render recipes, proxy routes and ordinary sequence substitutes cannot satisfy this contract.
- At 12 always include `master` and `package`. Astrally checks the rendered scene hashes and Lispect evidence against the signed camera audit. Rebuild old cel takes with the current worker. The production verifier recomputes the evidence on publication.

Lispect checks the allowed operations and measured coverage. The host supplies pixel correspondences, file identity, scene evaluation and signatures. It accepts no operator-provided assertion that a backing is clean. Verify the drawing and the composite visually, especially when changes are baked into a still. The cel verifier resolves Lispect and Z3 from Homebrew, standard system directories or the verifier account's `~/.local/bin`. On macOS it uses `/Applications/Blender.app`. Project environment overrides are ignored.

Keep the verifier installation, tool directories and signing credentials outside the production agent's write access. Run the verifier under a separate trusted account for untrusted jobs. Standalone tools can make unsigned studies. A process with arbitrary access to the host can still run outside Astrally. An unsigned file cannot acquire production approval that way.

## Review one stage

Use the installed Lispect compiler and Z3. The verifier runs `lispect --json verify -` or the compiler selected by the trusted host's `LISPECT`. Missing tools, failure or an incomplete proof stop the gate.

```sh
astrally production prepare ROOT 1 > stage-01.draft.json
# Each reviewer checks the inputs and signs the exact ASCII message for their role.
astrally production seal ROOT 1 signatures.json
astrally production verify ROOT 1
astrally production inventory ROOT > available.json
```

Send each signer the draft, original evidence and prior history through the studio's review process. Each signer should reproduce the draft on a trusted host. Sign the exact value of `messages[role]` without an extra newline. Supply one JSON object mapping those roles to 64-byte signatures in hex. The verifier never needs a private key. A rejection or outstanding issue leaves the stage unsigned. Preserve prior attempts. When evidence changes, prepare a new revision, retain only the unaffected prefix of receipts and repeat the remaining reviews. Revoke a compromised trust file at the verification host.

For stages 02–13, create `ROOT/gates/NN.json` before preparing the stage. Use project-relative, regular files in `files` and specific review observations in `observations`. Both objects are required. Additional file entries pin dependencies. Each stage signs its evidence, file hashes, derived checks, Lispect theorem and previous receipt. Inspect `gates/NN.receipt.json` for the history. A draft never grants approval.

| Stage | Required file keys and evidence | Observation keys |
|---|---|---|
| 01 Intent | Director-signed contract and references | In contract |
| 02 Inventory | `decisions` for every discovered entry | `reuse` |
| 03 Design | Each actor's reviewed master JSON with at least two designs, or `concept_a` and `concept_b` for empty casts | `alternatives` |
| 04 Master | Distinct `shot`, `environment`, `lighting`, `palette`, `materials` stills and `ACTOR.costume`. Add `ACTOR.hands` and `ACTOR.fingers` for articulated hands | `composition`, `lighting`, `color`, `materials` |
| 05 Turnaround | `board` is the checked v3 lock. Every actor needs the same master, all eight views, body and four studies. 3D cast needs quality plan and opposing-view preflight. Optional `cameras` | `registration` |
| 06 Reconstruction | Editable `source`, with exact fit and quality checks for 3D cast | `editability`, `reference_comparison` |
| 07 Specialists | Editable `source` | `surface_detail`, plus each actor's `ACTOR.hair`, `.eyes`, `.face`, `.clothing`, `.accessories` and applicable `.hands` |
| 08 Rig | Editable `source` with fresh 3D character fit | `deformation`, plus `skeleton` and `facial_controls` for 3D cast |
| 09 Motion | Animated `source` and `contacts` for 3D cast | `contact`, `weight_transfer`, `secondary_motion` |
| 10 Camera | Final editable `source`, `recipe`, dependencies, 3D cast `contacts` and fresh fit. Add `render_recipe` when the render and edit recipes differ. World projects include `go` | `camera`, `lens`, `lighting`, `parallax` |
| 11 Independent review | `preview` with the complete clock and audio | `visual`, `playback` and verdict observations |
| 12 Render | `cut`, plus original `render_receipt` for 3D. Finish also requires `master` and `package` report files | `render`, `technical_integrity` |
| 13 Delivery | Identical `cut` and, for movie release, `playback_review` | `director`, `visual`, `playback` and verdict observations |

- For 02, inventory includes bundled systems and libraries, the project's `assets/`, `prototypes/`, `characters/` and the local `~/.local/share/astrally/characters/`. Keep generated work outside those input directories. Each decision has `decision` equal to `select` or `reject`, plus `reason`.
- For 04, 05, 11 and 13, require `art_approved: true` on the stage evidence. A false value blocks any stage. Separate diagnostic reports still describe their own limited checks.
- For 09 and 10, `contacts` maps each actor to one entry per frame. Use `null` during flight and a pair such as `{"a":["LeadBody",185],"b":["Floor",4]}` at contact. At least one contact must be observed for each actor. The evaluated vertices must be within 5 mm. The checker uses mesh deformation and weighted armature bones. Finger names must identify thumb, index, middle, ring and little or pinky chains. Hair checks require a deforming mesh of stable topology. A camera move requires an actual camera transform change. These are conservative checks. Unsupported rigs, intentional cards and unconventional camera systems can require a different audited production method.
- For 11 and 13, `verdicts` must map each category to `pass`. Write separate observations under the same keys, plus `requirement.ID` for each requirement. Categories are `artistic_quality`, `animation_quality`, `cinematography`, `physical_plausibility`, `temporal_consistency`, `technical_integrity` and, for any cast, `character_fidelity` and `anatomy`. For 11 and 12 inspect each decoded diagnostic flag and record `flag.0`, `flag.1` and so on.
- For 12, 3D certification rechecks the original Astrally Direct Blender or World receipt, scene and picture. Each final frame must reach the existing 95% comparison threshold against the render. For finish, include all pre-existing inputs in 10. Fresh Direct PNG frames are checked against the approved render recipe.

## Publication

Use `astrally production verify ROOT` with no stage limit for certification. The verifier rebuilds evidence and reruns Lispect across all 13 transitions. Its 26 obligations include consistency and theorem checks. They cover ordering, the required signer policy for all 512 role subsets, resource accounting, measured coverage and applicable verdicts. Python verifies signatures and actual file identities. Blender and FFmpeg supply measurements. Human reviewers judge the pictures, contact quality, motion, camera depth, fidelity to the brief and the exact final cut.

Use `finish encode` to prepare candidate encodes before stage 12. After stage 13, `finish deliver` publishes copies of the inspected encodes with the same profiles. Cinema builds from an approved master and stays pending its own package review. For movie release, pin the movie project as `recipe`, the rehearsal MOV as `cut` and its completed review as `playback_review`. Both assembly and subsequent verification recheck the production chain and the movie's own review history. Always reverify before publication. An old copy or a copied status field cannot establish current approval.
