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

### Automatic AI team

On macOS with a logged-in Codex CLI, Lispect and Z3, the operator can start a
new editable still production without writing adapters, keys or a plan.

```sh
astrally agent policy
astrally produce lamp-r01 --task 'Create an editable lamp illustration.' --reference main=lamp.png
astrally produce tile-r01 --task 'Create an editable botanical tile.' --budget 1
astrally produce tile-r01
```

Each new destination must be absent. The command creates and registers a dedicated
project with a pinned plan and an independent host signing key. It never replaces
an existing plan. Repeat `--reference VIEW=FILE` for an artboard. Without a supplied
example use one or more `--view VIEW` arguments (default `main`). Omit the task and
input flags on resume. `--prepare-only` registers the plan without contacting the
generation model. Use `astrally_gateway({"project":"tile-r01"})` from the parent
workspace, or pass `{}` inside the registered project. New automatic jobs use
[reference scoring](#reference-score) and run up to ten new measured revisions
per call, including the baseline. Registered portrait edits remain one at a time.
A budget limit leaves open work pending.
Director decisions still stop the loop.
MCP cannot create registrations, choose adapters, change the brief or lower thresholds.

The host calls fresh, ephemeral Codex sessions for design, production, technical
inspection and independent visual review. This uses the current Codex account's
quota. The brief, selected images, generated captures, applicable workflow guidance
and relevant editable source are sent to Codex. Sessions do not inherit a previous
conversation. The roles can use the same model. The reviewer sees no scores or
maker history. The local host validates and signs its response with a per-job key
in the account's private Astrally settings. This authenticates the recorded review,
without certifying artistic merit or human approval.

The built-in renderer supports reproducible, self-contained Python/Pillow and NumPy
stills. Model code runs only in a macOS sandbox with a new output directory, no
reference files, network or signing key. The host rerenders the submitted source in
another fresh sandbox and compares its output bytes with the submitted PNGs before
measuring against the locked board. The inspector checks editability and the brief.
Each production attempt gets separate inspection and, if eligible, visual review.
The CLI runs at most ten new measured revisions by default. Use `--budget N` to
choose a smaller or larger cap. A candidate's `artifact` directory contains
`scene.py` and the PNGs. Execute the source only under worker isolation.
Use the [studio adapters](#studio-adapters) for Blender, rigged characters and film.

The host enables mandatory mode for an installation with a marker named
`astrally-gateway-required` in its Python environment root (`sys.prefix`).
Check `gateway_required` in `astrally agent policy`. Restart any previously started
stdio clients after installation. The launcher and both MCP scopes restrict
production to the gateway. Ordinary generation commands, the legacy supervisor
format and standalone workflow server are blocked. Guidance and selected
read-only checks remain available. This controls Astrally entry points only.
Do not grant workers alternate shells, other installations or write access to
the host. Keep historical plans and wheels for audit. Old jobs require a fresh
gateway plan in a separate directory before continuing under mandatory mode.

### Reference score

For a production, pin the ideal with `--reference` or request original artwork
with `--view`. The same independently reviewed board stays fixed across repairs.
Missing or changed supplied files block the job. Each view in a new automatic plan
has a `regional_minimum` of 950000 (95/100). Custom gateway plans can specify
900000–1000000 per view. Existing plans without the field retain their own checks.
Use the original installed version to replay a history that pins earlier code.

The host measures the reopened capture against the ideal at matching dimensions.
It keeps the original `view.NAME` fit and adds three independent measurements.
`region.NAME` is the weakest shape or color score across all detected regions,
including plain backgrounds. `line.NAME` measures stroke width, ink mass,
contour distances and antialiasing differences. `rgba.NAME` measures the fraction
of identical RGBA8 pixels on the original canvas. An alpha change or a change
to RGB under zero alpha counts as a different pixel. Each score must meet its threshold independently
on the same revision. The maker receives the full-resolution mismatch bounds,
the five weakest regions per view, edge offsets, Lab differences and
changes from the previous comparison. After three consecutive failed repairs
the independent redesign starts without this history. A passing review may stop
the run early. An exhausted budget cannot grant approval.

Read `reference_scores` in the returned state for progress and
`history/rNNNNNN/result.json` → `captures.NAME.reference_score` for the complete
measurements and Lispect receipt. The host checks the layer inventory and computes
the image measurements. Lispect verifies the regional minimum, the integer
pixel and line scores, the equivalence of exact equality and zero changed pixels,
and the combined threshold decision. A proved decision may be a rejection. Replaying the
history recomputes the scores from the saved captures. Human approval remains
separate.

For read-only diagnostics on files outside protected jobs, supply one ideal
and one to ten revisions in order. PNG, JPEG and WebP stills must be upright,
the same size and at most 24 megapixels. No alignment or resizing to fit a
different camera is applied.

```sh
astrally reference-score ideal.png before.png after.png > scores.json
astrally reference-score ideal.png after.png --exact
astrally reference-score ideal.png before.png after.png --html > comparison.html
```

The JSON identifies the strongest round by pass status, weakest joint score
(`score_ppm`), then regional average (`overall`). A flat image needs 95/100 on
lines, matching pixels and each regional measure. Use `--exact` to require
zero RGBA differences. The exit status refers to the **last** round. It is 0
when all checks pass, 1 for a shortfall, and 2 on an input or
verification error. The HTML embeds the images. Select a number on the map to
find its row. Positive edge offsets mean right or down in original pixels.

#### Layer stacks

For a new still job use `--layer-stack`. Supply two to 64 named layers in
bottom-to-top order, or ask the designer for them with repeated `--view`.
Each layer must be a distinct, nonblank 8-bit RGBA PNG on the same canvas.
The host pins their order, inspects each reopened layer and composites the
originals and captures independently with normal source-over blending.
The reviewer sees both the layers and the composite. Every layer and the
composite require exact RGBA equality. The bottom layer's capture record
contains the joint `stack` report. Existing character and film gates still apply
to those engines separately.

```sh
astrally produce poster-r1 --engine still --layer-stack --task "$BRIEF" \
  --reference paint=paint.png --reference ink=ink.png
astrally produce poster-r2 --engine still --layer-stack --task "$BRIEF" \
  --view paint --view ink
astrally reference-score ideal-layers/ take-01/ take-02/ --html > layers.html
astrally reference-score ideal.ora take-01.ora take-02.ora
```

For the directory diagnostic use one to 64 files with matching names in
every directory, for example `01-paint.png` and `02-ink.png`. Lexical filename
order determines stacking from bottom to top. Export opacity into alpha.
Hidden layer changes fail even when the resulting composite matches.
Expand the changed layer in the HTML for its crop, half-opacity overlay and
binary difference mask. Difference boxes use exclusive right and bottom edges.
A flattened image alone cannot establish the contents of its hidden layers.

The diagnostic also reads Astrally's OpenRaster files directly, including
cropped layers from `painting.ora` and `layers.ora`. It requires one flat stack
of up to 64 visible, normal-blend layers with opacity baked into the pixels.
Names, order, tile sizes and positions must match. The reader recomposes
the embedded images and checks each archive's `mergedimage.png` before
reporting a score. Unsupported settings or stale composites return exit 2.

Astrally uses the [local OpenCV 5 bridge](Metal.md#optional-opencv-metal) for
exact pixel counts and bounds. `registration.backend` reports `opencv-cpu` or
the portable `numpy` implementation when the bridge is absent. The OpenCV
comparison runs on CPU even with a Metal-capable installation.

#### Scoring and timing

The automatic partition and scoring adapt
[paseriINU/reference-score](https://github.com/paseriINU/reference-score/tree/377e1a7c1068c4adbd468542b9ea42e24543e771)
under MIT. The ideal defines color regions on a white matte with a longest
side of up to 800 pixels. Shape measures intersection over union. Color starts
at 100 and loses four points per unit of mean CIE76 difference. The overall
score weights the lower score by the square root of area and omits plain
backgrounds when there are other regions. Small details can merge, and light
changes can affect shape. Use the original resolution and part checks as well.

The CPU path reuses the ideal partition. A C++ compiler enables optional
acceleration. A local color edit uses a smaller window only when the median
drift stays zero and all region assignments match. Other changes use the full
grid. To compare with a trusted checkout of the revision above, run

```sh
PYTHONPATH=/path/to/reference-score .venv/bin/python tools/benchmark_reference_score.py /path/to/reference-score/samples
```

This checks every regional field against upstream, pixel counts against NumPy,
and line scores against the full line scan. It times ten decoded comparisons per case.
It reports warm scoring separately from preparing the ideal and verifying all
ten decisions. AI generation, rendering, file decoding and review are outside
the timing.

#### Source restoration and visual review

The registered line score includes an original-resolution comparison on black
and white. It measures the largest RGB channel difference at pixels with
fractional alpha in either image. The line score takes the lower of the existing
stroke and contour score and `100 × (255 − max difference) / 255`, rounded down
to the score's integer precision. At 95/100 this permits up to 12 levels on
either matte. JSON reports both maxima as `registration.antialias_max_rgb_delta`.
The HTML shows them per layer and for the composite. The measurement also
covers diffuse partial transparency.

For source restoration, pin the reference files, canvas, layer names, order and
placement. Require zero differing pixels in decoded straight RGBA8 for every
layer and the independently recomposed image. This includes RGB under zero
alpha, fractional alpha at edges, a one-code-value color change and pixels
covered by another layer. Use `--exact` for a flat RGBA8 source. Confirm the
source bit depth and color profile separately when the restoration contract
includes them. Keep the gateway thresholds and Lispect proof of the measured
decision in force.

For visual review, use the same color-managed display transform and delivery
size for both images. Compare the delivery background and white and black
mattes. Inspect alpha coverage, edge position and stroke width at native
resolution, including the full antialiased fringe. Measure perceptual color
difference on the displayed composites per protected region, for example with
the 95th percentile and maximum of ΔE00. Pin tolerances against approved
examples under the intended viewing conditions. Inspect contiguous defects,
palette drift and fringes even when the regional score passes. For editable
delivery or shots that reveal covered art, also inspect the revealed layers in
the intended states. A visual finding can call for repair even after a
technical pass. Source-restoration approval still requires a proved pass.

The [regression tests](../tests/test_reference_score.py) exercise decoded PNGs
and real Lispect proofs. The white/black deltas below are maximum RGB channel
differences in the 8-bit synthetic composites.

| Change | `reference-score` at 95 | Exact verdict | White / black delta |
| --- | --- | --- | --- |
| RGB beneath zero alpha on 12% of the canvas | Fail at 88% identical | Fail | 0 / 0 |
| Alpha 48 → 49 along a white antialiased edge | Pass at 99.4% identical | Fail | 0 / 1 |
| Alpha 48 → 112 at the same edge | Fail at 74.90 on lines, 99.4% identical | Fail | 0 / 64 |
| White → black at the same edge with alpha fixed at 48 | Fail at 81.17 on lines, 99.4% identical | Fail | 48 / 48 |
| Red +1 on 4% of an opaque gray canvas | Pass at 96% identical | Fail | 1 / 1 |
| Red +1 on the full gray canvas | Fail at 0% identical | Fail | 1 / 1 |
| One RGB or alpha change behind an opaque layer | Flattened image passes | Stack fails | 0 / 0 |

### Studio adapters

Use a fresh directory for every new request. The operator can specify an engine
or let `produce` route the task by its text and inputs. Check the selected
`studio.kind` in the pinned job. The default for unrecognized requests without
3D or timing inputs is still artwork. An existing registration never changes mode.
The Codex team receives the brief, the selected images, object and bone names,
the recipe, audit findings and representative images. Generated Blender commands
are limited to a validated data schema. The trusted worker runs a new background
Blender process with automatic scripts disabled. No project Python is launched.

```sh
astrally produce prop-r01 --engine blender --task "$BRIEF" --reference main=ideal.png
astrally produce cast-r01 --engine character --task "$BRIEF" \
  --scene reviewed.blend --board board.lock.json --humanoit portrait
astrally produce film-r01 --engine film --task "$BRIEF" --scene shot.blend \
  --frames 120 --fps 24 --reference first=start.png --reference last=end.png \
  --audio approved.wav
```

* **Blender** can stage editable scenes from cubes, spheres, cylinders, cones
  and tori with material, bevel, camera, light and transform controls. For other
  geometry supply a self-contained packed `.blend` with `--scene`. Provide a
  named camera for each view or use the active camera for one view. The worker
  checks all mesh objects with the bundled render QA profile and checks rigs.
  It renders with Cycles CPU, 64 samples by default. Set `--samples` on the
  initial registration. Linked libraries, unpacked images, active sequencer
  strips and compositor node groups require a separate upstream preparation.
* **Character** operates on a rigged production master independent of the
  design model. Use the reviewed v3 board with eight full views and five
  detail views per actor. Name cameras by panel ID. The worker checks full
  view orthographic cameras against sheet azimuth, scale and target. Choose
  `portrait` or `female-bob` for the live MCP/Humanoit preflight. The host
  uses `ASTRALLY_HUMANOIT_HOME` or a pinned local runtime under
  `~/.local/share/astrally/humanoit-REVISION`. Both require matching modules.
  It checks opposing pairs, geometry, armature bindings and weights, and runs
  board fit on the reopened scene. Exact pixel matching and applicable quality
  and anime face-edge evidence are required. Keep revision-specific observations
  and masks under `reviewed.blend.fit/`. A changed master needs fresh evidence.
  Omit `--scene` to start from a reviewed board without a production mesh.
  The solver registers all views and reconstructs a shared volume without
  a seed. It retains the initial reconstruction, checks eight directions,
  and uses bounded sculpt edits and separately measured sewing patterns.
  An independent rig decision is required after the neutral fit. Inspect
  `rig_plan` and the saved model at `awaiting_rig_go`. The operator can then
  use `astrally produce PROJECT --rig-go DIGEST` with the returned
  `rig_go_sha256`. The worker creates a separate armature, normalized weights
  with up to four influences, and checks both directions of each joint and
  neutral restoration. Missing independent masks or observations block
  advancement. Never substitute retired samples, even in diagnostic work.
  Every modeling trial records an inspector verdict and observation per panel.
  The host checks which target, reopened image, overlay and difference mask
  went into inspection and independent review. It recomputes the masks and
  overlays on replay. Lispect verifies each `panel.*` score against exact RGBA
  differences and the inspector verdict. A single changed pixel or a request
  for revision fails that panel. A proof can verify a rejection. Inspect
  `character_check.failed` and `inspection.panels` in each revision's
  `result.json`. The next maker gets the previous trial's comparison images,
  residual bounds and findings for diagnosis. Independent redesign receives
  none of that history. Only a stage winner can become the next stage's base.
* **Film** requires an integer frame rate, frame count and targets on frames
  1 and N. Use `first`, `last` and optionally `f60` for frame 60. Without
  supplied images the designer proposes those targets. With an original,
  `--original-video original.mov` pins the entire matching edit clock and
  extracts the reference frames when no images were supplied. Comparing a
  reference movie requires a minimum of 95% at every corresponding frame,
  with the weakest pair and difference saved. For a cast, supply the fitted
  scene, board and Humanoit profile together. Optional audio is a full-length
  16-bit mono or stereo PCM WAV. Missing audio produces a silent movie.

On `awaiting_go`, inspect the actual images under `history/board/work/`.
Only the director should issue the following command with the returned
`director_go_sha256`. This records a local operator decision bound to the
exact reviewed board. The MCP tool cannot supply GO.

```sh
astrally produce film-r01 --go "$DIRECTOR_GO_SHA256"
astrally produce film-r01
```

The film stages are keyframes, timed preview (at most 16 samples), and master
cut. The last two stages reuse the same reviewed scene. Each has a separate
signed visual review. Reviewers receive the registered pairs and every frame in order, individually
up to 16 frames or in numbered contact sheets for longer sequences. The host checks every decoded frame,
timestamp, dimension and supplied audio sample in the lossless RGB MOV against
the reopened render. These measurements do not replace human playback.
A rejected preview or master returns `revise_scene`. Start a new scene revision
and repeat the reviews before another full render.

Inspect the returned artifact directory for `scene.blend`, `recipe.json`,
`studio.json`, `frames/` and, for a timed stage, `cut.mov`. A candidate is
never a certified delivery. Existing signed productions retain the separate
13-stage `astrally production prepare`, `seal` and `verify` protocol.
Run Blender outside the macOS Codex sandbox from the first launch.

### Live session evidence

Film and new character stages require completed Codex turns. The host checks
the final JSON against the actual CLI event stream, requires nonempty token
usage and records session IDs, input and output digests, role and image counts.
Board creation, inspection and review have separate sessions. Each timed stage
also has an AI render decision. The host signs these observations and binds
them to each revision. The signature is local and is not provider attestation.
Use `tools/live_film_check.py PROJECT` to inspect or continue a real, registered
film. No command automatically grants artistic approval. The operator supplies
the exact board GO after review. Never treat a motion-only test as proof of a
whole production.

### Character design and construction

Start with a single lead. The same rules apply to CLI and registered MCP resumes.
The JSON form of `astrally docs japanimation --plan character-modeling` includes
`character_standard` and `construction_schema`. Use `astrally --json docs japanimation
--plan character-3d` for the focused guide. The automatic artist receives the
bundled [Character 3D](../.agents/skills/japanimation-workflow/references/character-3d.md)
adaptation, the character prompt, worksheet and pack. No third-party scripts or
characters are imported.

```sh
astrally produce design-r01 --engine character --task "$BRIEF" --humanoit portrait
astrally produce cast-r01 --engine character --task "$BRIEF" --humanoit portrait \
  --board board-input.json
```

1. Without a board, scene or reference the live designer draws two distinct
   front and three-quarter portrait pairs, then uses those portraits to guide
   the four full-figure drawings. The art director and visual reviewer each
   receive all eight originals when their review is due. The host verifies
   image coverage with Lispect. Each accepted pair needs separate native
   portrait measurements on the close-ups and full figures. Inspect both
   `detail-master.json` and `master.json` in the accepted work directory.
   Supply `--reference front=FILE`
   or `--reference three_quarter=FILE` to preserve either original as candidate A.
   Additional named references constrain the designs. One artwork file must be
   available per live generation session. An unavailable tool or ambiguous output
   blocks the job. Separate art direction and visual QA sessions review the images.
   Lispect checks the selected master record and portrait measurements. Inspect
   `history/master/work` and its signed receipt. For unreferenced designs,
   a visual veto archives the proposal under `history/rejected-master-NNN`.
   The same job starts a fresh design without feeding rejected artwork to
   the designer. Each `--budget` unit covers one complete proposal of two
   designs. A budget stop yields `pending` with `fresh_master`. The initial
   proposal and three fresh attempts are the maximum across resumes.
   A pinned reference conflict, failed measurement proof or invalid history
   stops the run. `awaiting_sheet` cannot accept a production GO.

   For new original artwork the operator can register a separate lip layer
   with `astrally produce NEW --engine character --humanoit portrait --layered-mouth --task "$BRIEF"`.
   It does not accept existing artwork, a board or scene. The artist leaves
   the lip area blank except for a thin cyan construction stroke. The host
   uses it to place the upper and lower contours around one horizontal axis.
   It saves the underdrawing, ground, shadow, upper lip, lower lip and contact
   in `work/layers/VIEW/painting.ora`. Edit copies only. The signed sources
   include `mouth.json`, the individual layers and `measurement.json`.
   The host checks the native composite along the entire contact line,
   replays the sources and verifies the measurement claims with Lispect.
   A missing or ambiguous mark rejects the underdrawing before art review.
   An incomplete drawing consumes a proposal slot. Reviewers still assess
   the composited portrait and full figure independently, including placement,
   residual marks, facial identity, expression and the original mouth limits.
   A valid layer stack alone cannot qualify artwork for modeling.
2. After master review, use **one editable design model** to project the eight
   full-length and eight head directions. This step still requires a separately
   reviewed design model, cameras and construction studies. Preserve the exact
   selected master and image hashes when transferring the pack. Do not use
   independent generated poses to fill missing projections.
3. For automatic assembly pass a document with `version` set to
   `astrally.character-board-input/1`, `author` set to `Astra`, the original
   `request`, `character_style`, and `sheets` mapping each actor ID to a reviewed
   [sheet](ImageBoard.md#character-art-review) file and SHA-256. Include a
   `panels` array with the shot and supplementary detail or costume panels,
   and `construction` keyed by the same actor IDs. Use relative paths within the
   input directory. Astrally derives the 13 main panels per actor from the sheets
   and creates a digest-named v3 lock beside the input. An existing reviewed v3
   lock with the same evidence works directly. Earlier locks remain readable.
4. Each construction record maps `heads` to eight separate head panel IDs keyed
   by the same directions as the body. Include `crown`, `hand_back`, `palm`,
   `shoe_side`, `sole`, and `layers_inside_out` as an ordered list of panel IDs.
   Map `collar`, `cuffs`, `hair_tie`, `fastener_front` and `fastener_back` to
   panel IDs under `details` or explicit reasons under `absent`. A visible but
   occluded part still needs a study. Supply both fastener faces. Optional
   `width_trials` record the original and at least two alternatives with a
   `panel`, `cheek_px`, `pupils_px`, `eye_px`, `nose_px`, `mouth_px` and a separate
   `width_choice` explanation. The host checks the submitted measurements and
   image dimensions. Visual reviewers must verify fixed cameras and measurements.
   These checks follow [Luka's comparison workflow](https://x.com/tukiyomi_shion/status/2138107811972411875).
5. New anime geometry requires one lead, eight reviewed `face_masks` in the
   construction record and the 8-sample CPU face verifier. For every direction
   provide `mask` as a file and hash, `panel_sha256`, a four-coordinate `crop`,
   `hidden` explanations, `origin` (original or approved_design), `reviewed`
   and `reviewed_by`. Use [16-bit part masks](FaceEdges.md) from independent
   artwork. The host derives a new face registration from those references,
   the actual saved mesh labels and the pinned cameras. Pre-existing masters
   still require verifier-registered evidence alongside the original scene.
   A separate performance quality plan requires independent observations for
   the exact revision. The scratch route cannot supply those observations.
6. The maker must propose independent editable components and an explicit
   normalized neck cut for a new anime head. The cut only supports a clear
   cross-section without raised arms or crossing accessories. Inspect joins,
   real mesh edges in front, profile, eye and mouth captures, and the three
   lighting trials. The source, camera and binding limits remain pinned.
   After rig GO, the host measures skin movement and neutral recovery and
   replays three sample poses each for smile, run and wave from three cameras.
   These 27 captures per actor are diagnostic poses. They do not establish
   continuous motion, foot contact or acting quality. Rigs need compatible bone
   controls for the tests. Shape-key-only facial controls are unsupported.
7. The shipped Fab data contain provenance and measurements only. Ten selected
   files inform topology, UV and rig comparisons. Inspection excludes lettering
   and non-surface widgets. Compare `studio.json` fields `comparison_fab` and
   `audit` with the [inspection records](../examples/fab-assets/inspection.json).
   Counts alone cannot approve a candidate. Degenerate faces, loose vertices,
   over-shared edges, nonfinite positions and missing UV layers fail inspection.
   Human board GO, rig GO and artistic approval remain separate.

### Visual quality gateway

Use `astrally agent gateway` for a new, registered job that must match target
images. It uses the same supervisor, cumulative stage checks, macOS isolation,
repair strategy and signed independent reviews described below. A gateway plan
also enforces a reviewed board and host measurements. Calling `agent supervise`
on that plan runs the same gates. The gateway refuses legacy plans and
unregistered directories. Keep existing histories on the build that made them.

Start from the [plan template](#registering-a-plan). Keep the task, producer,
program hashes, reviewer public key, profile and stages. Replace the version
and references and add views as in this fragment.

```json
{
  "version": "astrally.gateway/1",
  "references": {
    "art/front.png": "<front SHA-256>",
    "art/side.png": "<side SHA-256>"
  },
  "views": {
    "front": {"reference": "art/front.png"},
    "side": {"reference": "art/side.png", "minimum": 975000}
  }
}
```

* Pin the user's exemplars first. An existing AI artboard can supply the images
  when the user has no examples. Give each target its own view and registered
  camera or time in the host inspector. Use upright PNG, JPEG or WebP stills up
  to 24 megapixels. For a film use registered frames and retain the separate
  full-video, sound and timing checks. Keep all required character views.
* Only when no examples exist, set `"references": {}` and keep `views`.
  Astrally invokes the host's AI designer to create all target stills first.
  Partial lists, missing files, changed hashes, blank or repeated artwork block
  production. No automatic fallback can replace a supplied example.
* Each view defaults to the first stage. An optional `"stage": "lighting"`
  starts comparison at the named stage, for example when the reference requires
  finished materials. That view stays mandatory thereafter. Earlier stages
  still require their own measurements and signed reviews against the board.
  Reserve stage `quality_board` and score names starting with `view.`.
* A view must reach 950000 out of 1000000 or the higher pinned minimum.
  Astrally uses the lower of alpha overlap and visible RGB SSIM at the original
  resolution, truncating to millionths. It compares each view separately.
  These are registered image comparisons. They cannot judge the appeal of a
  design, prove the camera is correct or replace stricter character checks.

The operator runs these commands from a new project with the reviewed plan
digest in `PLAN_SHA256`. Use the same Astrally installation throughout.

```sh
astrally agent policy
astrally init --plan job.json --pin "$PLAN_SHA256" --out history
astrally agent gateway job.json history --pin "$PLAN_SHA256" \
  --maker /opt/studio/make --designer /opt/studio/design \
  --inspector /opt/studio/measure --reviewer /opt/studio/review --budget 1
```

For custom jobs supply four trusted [adapters](#adapter-contract-and-restarts).
For plans made by `produce` omit all four flags to use the pinned automatic team.
Use a designer capable of generating art in the worker sandbox. The gateway adds these messages to the adapter protocol.

1. On `stage=quality_board`, the designer receives the task, views, workflow
   cards and production context. Write just the requested images to
   `work/<reference>`. On a supplied board Astrally skips this step.
2. The reviewer receives the board under `work/`, the task, view mapping and a
   `quality_board` signature request for the brief, artistic quality, coverage
   and each view. Reject inadequate samples. A veto stops the run. Restart to
   request a new generated sample. A rejected supplied board needs a new plan.
   The signature binds the plan, implementation and image hashes. Lispect
   checks complete coverage and review before the maker can start.
3. Production workers receive the locked images under `references/`. For each
   revision the inspector first gets `operation=capture`, `stage`, `evidence`
   and a list of active view IDs. This process can read `work/` without the
   references. Reopen the saved work and return only
   `{"evidence":"<supplied digest>","captures":{"front":"<base64 PNG>","side":"<base64 PNG>"}}`.
   No capture call is made before the first active view. The host rejects
   byte-identical reference files, missing images and mismatched dimensions.
4. The inspector then gets `operation=measure` with the original inspection
   request, active view map, `references/`, `work/` and `captures/<view-id>`.
   Return the usual inspector JSON with just the requested measurements.
   Only Astrally adds `view.*` scores. The reviewer checks the reopened
   revision and every active view independently. The maker receives the last
   comparison results on repairs. Blind redesigns receive no prior scores.
5. Resume the same command. Inspect `history/board/work/`, `board/lock.json`
   under the history directory and each revision's `captures/` and
   `result.json`. Replays verify the board, recalculate comparisons and
   authenticate reviews. Exit 1 is pending, 2 is blocked and 0 is a candidate
   awaiting the director. Keep applicable board GO and delivery gates.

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

Lispect checks the allowed operations and measured coverage. The host supplies pixel correspondences, file identity, scene evaluation and signatures. It accepts no operator-provided assertion that a backing is clean. Verify the drawing and the composite visually, especially when changes are baked into a still. The cel verifier uses the [bundled Lispect runtime](LispectRuntime.md) and resolves Z3 from Homebrew, standard system directories or the verifier account's `~/.local/bin`. On macOS it uses `/Applications/Blender.app`. Project environment overrides are ignored.

Keep the verifier installation, tool directories and signing credentials outside the production agent's write access. Run the verifier under a separate trusted account for untrusted jobs. Standalone tools can make unsigned studies. A process with arbitrary access to the host can still run outside Astrally. An unsigned file cannot acquire production approval that way.

## Review one stage

The verifier runs `--json verify -` with the bundled Lispect compiler and Z3, or uses the installed compiler selected by the trusted host's `LISPECT`. Missing tools, failure or an incomplete proof stop the gate.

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
