---
name: japanimation-workflow
description: Use world-first JAPANIMATION WORKFLOW for Japanese frame-by-frame anime and anime character 3D modeling (アニメキャラクター生成, C++/GLB, VTuber). Prepare a 全身8方向のキャラクター設定指示書 before production modeling. Simulate 物理世界, contacts and hair/cloth before shot drawings. Pin 理想形 for AI in-betweens and hand backgrounds to 3DCG. Use hybrid 2D/3DCG, 不可視プロキシ and 1/4速の中割り. Trace production sources, 動検, カラースクリプト and 混合打ち. Select techniques for 手描き作画・原画・動画・撮影・CG合成, preview RIFE-Metal 中割り・高FPS化 between artwork keys, apply motion blur during frame assembly and diagnose コマ間の滑らかさ, spacing, flicker, contact, acting and camera defects. Includes JAPANIMATION-WORKFLOW. Excludes unrelated animation and general video encoding.
---

# JAPANIMATION WORKFLOW

Before production, read [the workflow and case record](../../../docs/JAPANIMATION-WORKFLOW.md).
Use the existing [production instructions](../../../AGENTS.md), [direction](../../../SOUL.md)
and [cinematic review](../astrally-cinematic-review/SKILL.md). Keep exceptions scoped to the
authorized production. Keep the production credo internal.

## Enforced cel no-warp route

Do not distort a finished drawing to substitute for face, neck, body or hair performance.
Apply the same rule to backgrounds, water, reflections and title cards. Never
slide or rotate a masked copy over its original detail, including through
camera parallax or a feathered matte. Use a clean backing and independent
artwork or real geometry. Check fixed contours in the composite on every frame.
Use the guarded route for background-only raster cel cuts too.
For drawn 2D/2.5D cel shots, use the [guarded finishing recipe](../../../docs/JAPANIMATION-WORKFLOW.md#作画セルの強制検査原画を歪ませない) with `workflow: japanimation-cel`.
Keep separately drawn poses and breakdowns, an exposure sheet and controlled layer ownership.
Use a new drawing for changes in face or body angle. The guard allows camera movement, rigid translation and in-plane cel rotation, but rejects turning a flat drawing out of plane, even via byte-identical copies.
An ordinary image-sequence import, an intermediate warped from finished raster art, or an unverified external render is **not** an alternative to this guard.
If the saved source or guard fails, correct the drawing or the editable scene; do not switch to a bypass.
Inspect actual playback even after a technical pass. Use real volumetric 3D rigs and checks for 3D performance.

For an existing parts-separated PSD, use the [StandRig paint-only adapter](../../../docs/StandRigCels.md) to build editable rigid cels and stepped exposures without importing StandRig deformations.

## Director and Astra

For a cut or scene, the calling model selected by the user acts as creative director and supplies the
[director sheet and separate handoffs](references/director.md). Start with
`astrally docs japanimation --director-brief BRIEF.json`. Accepting a handoff
is not video approval. Use other authorized creation agents for separate scopes.

Record the human director's audience, theme, intended emotion, story decisions,
world constraints, look, character appeal, professional references, quality,
resolution, fps and permitted trade-offs in the [cut sheet](references/cut.md).
Carry decisions forward. Ask for direction if a choice changes those terms.
Only the human director can give final artistic approval for a specific revision.
Keep board GO, independent reviews and final acceptance distinct.

The calling model owns direction and coordination; Astrally returns editable work, playable output and evidence.
Astra is one possible caller. Before inventing a method,
check professional production sources and existing assets. Compare alternatives
on the same frames against approved art. Inspect playback, measure time and peak
memory, and test an edit after reopening. Report costs, limitations and evidence.
Trace defect notes to causes. Preserve the best take and apply the three-miss
rule in AGENTS.md when repairs fail. Keep rig animation, physical simulation,
artistic deformation and rendering separately editable in the same world.

Use multiple independent review subagents when available. Keep the existing
character roles, one blind still reviewer per round and a separate playback
review. Give reviewers the actual media. Keep working notes out of blind review.
Test engine fixes on copies before adopting them in a cut. Save validated
methods with reusable assets, guides, regression cases or benchmarks.

## Recommended color settings

Use the [shared color guide](../../../docs/ColorQuality.md) and
`astrally docs japanimation --plan palette sequence-light`. Keep the approved
values and their color space on Sheet 06. Compare OKLCH light, shadow and ink
by region and lighting condition. Avoid fixed white and black mixes. Check
intentional black ink, catchlights and thin colored lines against the actual
background and decoded delivery. Preserve matte values and the preview's
neutral white multiplier. For numeric checks use `astrally docs color-quality`
or MCP `astrally_color_quality`. Counts cannot determine artistic approval.

## VFX handoff

Use `astrally docs japanimation --plan vfx` and the shared
[VFX checklist](../astrally-cg-production/references/vfx.md) on every cut.
Assign light, water, clouds, mist, smoke and particles to CG and compositing.
Protect ink and eyes. Test the world clock at native 60/120 fps independently
of character holds, then verify the composite at the approved delivery fps.

## Anime character modeling basics

Pass [Character 3D](references/character-3d.md) as `character_3d` with a build.
Use `--plan character-3d` for focused fitting, generated mesh cleanup or outfit changes.

Use one [character reference pack](references/character-pack.md) per person and revision,
including for standalone settei and repairs. Read it through MCP with
`astrally_guide` name `character-pack`. For a single worksheet section use
`character-sheet-01` through `character-sheet-08`. A front-only cast grid cannot
define a character. Follow the pack's missing, conflicting and rejected art paths.
Lock sheets 01–06 before production modeling. Keep the eight head views separate
from the eight full-body views and five studies on the v3 board. Agree deformation
limits in 07 before rigging and inspect 08 in motion after rig approval.

Apply [Anime Character Studio](../astrally-anime-character-studio/SKILL.md) alongside the existing
character prompt and director gates for matched head views and an editable motion check.

To generate an anime character, start with
`astrally docs japanimation --plan character-modeling` and the
[seven steps and video observations](references/character-modeling.md).
With [Astrally MCP](../astra-workflows/references/mcp.md), call
`astrally_japanimation` with `{"plan":["character-modeling"]}` for the worksheet
and `astrally_guide` with `{"name":"character-modeling"}` for the detailed guide.
When generating an anime character, execute the complete
[avatar production prompt](references/character-prompt.md) for each character.
The character-modeling plan includes it as `character_prompt` in JSON and MCP.
Read the local file if the client omits or truncates it. When delegating, pass
the full text verbatim with the project root, character ID, art and approval
status. With `astrally agent run`, always add `--japanimation-character`
before `--task` for this handoff. The agent receives `character_prompt` on
stdin alongside `character_sheet` and `character_pack`. Resume from that character's saved revision. Keep the prompt and
production notes out of blind reviews. For a 設定指示書 alone, use `--plan model-sheet`.

Use the face close-up and the front, back and two profiles from the eight
views. Generate missing art through the usual reviews before modeling.
Keep the Blender source editable. Rebuild the same character as a GLB from
C++ and inspect the reopened export through all 14 phases. Save sources,
deliverables and review evidence under the project's `3d_data`, separated
by character and revision. Preserve the art, fit, rig and director approvals.

Inventory the cast and prepare a separate illustrated sheet for each character
before production modeling. Apply the [master and sheet reviews](../astrally-image-board/SKILL.md#character-art-quality-gate).
Use one approved design assembly to project eight head-to-toe views in 45°
steps, plus the body study and four detail images. Keep reference video
frames separate. Check opposing pairs before reconstruction. Follow the
recorded order for head sections, eyes and profile, hair, clothing and
shading, rig and acting tests. Derive dimensions and timing from the brief.

## Editable head templates

For a new head or a hair change, run `astrally docs japanimation --plan face-library`.
Follow the [template handoff](references/face-library.md) and inspect the
[visual source catalog](references/face-references.md). Check `astrally faces list --approved`
before selecting a master. Derive a single editable character, verify the fit and pin it
before animation. Never substitute a sample for the approved character, including for diagnostics.

For each [3D character](../../../docs/JAPANIMATION-WORKFLOW.md#3dキャラクターの生成と動作確認),
set facial dimensions in millimeters from Python and measure them again after
reopening. Generate one curve per hair strand and exclude polygon hair cards.
In the Blender source, build every character material, including skin, with
procedural nodes. Verify zero texture images, including inside node groups.
For the GLB, use the artwork's colors, patterns and textures as directed in Phase 2.
After model, fit and rig approval, animate a blink, smile and turn to look back
in a separate test. Render every frame in Cycles and inspect the moving result.

For 3D rig tests use [Conceptual Smooth Rigging](../../../docs/ConceptualSmoothRigging.md) via `astrally docs japanimation --plan conceptual-smooth-rigging`. Preserve Sheet 07 limits and review Sheet 08 after rig approval. Measure the evaluated surface before projection and inspect the drawings separately. Never warp cels to correct a contact.

## World-first Animation Production

Simulate the world before drawing it. Animate the causes, not just the pixels.
Physics establishes consistency. Art direction establishes beauty.

For every character, apply the [Character Art Quality Gate](../astrally-image-board/SKILL.md#character-art-quality-gate)
before drawing turnarounds or selecting ideal cels. Reject a generic master
even when the motion, physics and rendering tests pass.
For a new shot, establish intent and obtain the human director's GO on the
complete locked board, including the shot art. Then build the physical scene
and evaluate the acting before drawing the shot keys. Start with
`astrally docs japanimation --plan world-first` and the
[world pass](../../../docs/JAPANIMATION-WORKFLOW.md#world-first-animation-production).
For a moving camera with a character or held prop, apply the
[3D part motion checks](../../../docs/PartMotion.md). Define head, expression,
shoulder–elbow–wrist, grip and prop in world metres before choosing the camera.
Keep the director's drawing and grip intent. Inspect camera-only and acting-only
projections separately. For new direct world shots declare `part_motion` and use
`--require-parts`. Use `--camera-only-from` for a camera revision. Check measured
landmarks from the actual composite with `direct check-projection`. For other
pipelines retain equivalent per-frame evidence. A gap or hidden mark stays open.

Run `astrally direct world world.json NEW_TAKE --guides` for the supported single-shot
case. For an existing CG simulation, preserve its native scene, caches and clock.
For a Blender cloth take, follow [cache reuse and invalidation](../../../docs/BlenderMotionCache.md).
Keep each joint, identified hair guide, cloth mesh, contact, prop and light tied to
the same world revision. Check support and follow-through in 3D. Reproject with
`--reuse PREVIOUS_TAKE` for camera revisions and review the new silhouettes.
Use the projections to direct Astra's performance, line work, expressions and
intentional departures. Record each accent's interval, reason and return pose.
Keep acting cadence separate from full-rate physics, camera and background.
Carry the generated timing sheet into in-betweening and the matching `world`
directory into hybrid registration. Trace faults back to physics, registration,
drawing or lighting before repairing the responsible layer and replaying the cut.
For footfalls, assign a stable `contacts[].landing` ID only at support onset.
Use the [world event](../../../docs/JAPANIMATION-WORKFLOW.md#接地イベントで水面と足音を合わせる)
for reflection distortion, ripples, spray and the 48 kHz step stem. Check the
frame before impact, onset, travel and decay against the sound and moving camera.
Preserve prior projects and pins. Simulation results never grant visual approval.

## Character drawing and photography

Animate **characters only**, one transparent cel sequence per character. Preserve the
hand-drawn performance, including intentional exaggeration, line work and timing.
Use the [CG workflow](../astrally-cg-production/SKILL.md) for the world, backgrounds,
camera, props, effects, lighting and physical contact. For filmed background
references use [measured footage reconstruction](../astrally-blender-anything/SKILL.md);
for authored cities and landscapes use [cinematic landscape production](../astrally-cinematic-landscapes/SKILL.md). Treat environment and camera
cards as CG handoff instructions. For `astrally docs japanimation --plan cel-cg`, register
each character to a camera-invisible Cycles mesh. Export the uncomposited world,
depth and per-frame projections using the [hybrid steps](../../../docs/JAPANIMATION-WORKFLOW.md).
Keep shadows, reflections and contacts in the CG pass. For a background-only cut go straight to CG.
For a moving camera on a static set, plan `pan atlas` and use the
[held-out background check](../../../docs/ProceduralWorld.md#atlas-background-reconstruction).
Inspect newly visible geometry in CG. Keep review projections out of interpolation and compositing.

Use the OpenAI SVG & 3D Design skill (`svg-3d-design:svg-3d-design`) for title art,
emblems, prop designs and 3D asset handoff. Follow the CG production skill's
editable artwork checks. Plan with `astrally docs japanimation --plan svg-3d-design cel-cg`.
Keep vector and 3D sources editable. Composite their renders separately from the
character in-betweens.

For native performance, keep original acting, music, dialogue and subtitle timing.
For walk/run motion recreation and 3D animation use `astrally docs japanimation --plan world-first gait`
and [the gait reference catalog](../../../docs/GaitReferences.md). Stage the closest
steady stride with `astrally direct gait-reference refs/walk --clip F01_walk --cycles 2`
or MCP `astrally_gait_reference`. Use the original edit clock and observed footfalls.
Compare both feet at load transfer, then time knee flexion and whole-body descent
independently. Keep the source's estimated forces separate from measurements.
Retarget the world-travel BVH only after rig approval. Reopen the target, check
the shoe soles between keys and across the loop, and run `direct gait-audit`
on its own evidence before using the projections for drawings.

For frontal runway references use `astrally docs gait`. Choose the style explicitly.
Do not treat runway sway as an everyday default. The five runway clips are frontal
2D skeleton references. Check side-view knee timing and actual ground contact
separately before approving body motion.

Run the [full-frame automated event scan](../../../docs/EventReview.md)
with `--scan-all` before technical handoff. Event-window PNGs stay small
while the full edit clock is checked. Open the strongest flagged intervals
and review final playback; no scan count grants aesthetic approval.

Use 1/4 speed only for a directed slow-motion beat. Prefer 60 fps, or 120 fps for
a high-rate take. These are trial rates. Preserve the director's delivery fps.
Use the [native workflow](../../../docs/JAPANIMATION-WORKFLOW.md#native-performance)
to extract editable parts with `direct parts`, approve hidden surfaces separately,
then bind to `direct world --native` and `direct motion --native --world STAGE --temporal`.
Compare the same duration at 24 fps, RIFE 60, native 60 and native 120. Check
`direct temporal-quality TAKE` and the decoded cut. Keep RIFE for comparisons
or explicitly localized gaps. Preserve silhouettes, eyes, expressions and fingers.
Review at 0° before testing 45° and 90°. Never use blur to conceal a defect.

For video generation, select the matching [scene prompts](references/shot-prompts.md)
through the existing shot plan. The CLI and MCP return `shot_prompts` for the
selected scenes. Fill the approved art, performance beat, camera, and timing from
the cut sheet first. Give the generator only the intended shot instructions;
keep exact editorial assignments, audio locking, and visual acceptance outside
the prompt. No prompt alone is evidence that the output passes.

**Face exposure gate for approved 2D-over-3D shots:** Follow
[FaceExposure.md](../../../docs/FaceExposure.md). Features remain independently
editable in the head's coordinates; align co-planar face artwork before applying
a shared rigid transform, and keep foreground geometry/ownership independent. Verify timed visible
changes and the swept interior for every decoded exposure, including a real
occlusion holdout. A successful test on one expression sheet is not approval
for a different character, camera or expression. This does not enable 2D-over-3D
for shots that did not already receive that approval.

1. With the cast, design artwork and world pass checked, pin the intended shot drawings
   and edit frames. Carry the approved composition into the edit.
2. Plan camera bounds and verify native detail with [check_canvas.py](scripts/check_canvas.py).
   Require at least 3840×2160 original art for 1080p and 7680×4320 for UHD 4K.
   Increase coverage for larger moves. Reject enlarged roughs and small atlas cells as masters.
3. Use 24 fps or higher for the drawing timeline. Preserve the separate delivery
   clock. If a tool cannot meet it, find a compatible route or report the gap.
   Draw on ones by default. For directed hybrid timing use
   `--on 2` or `--on 3` per character. For changes within a move, plan `cadence` and pass
   [`--timing timing.json`](references/rife.md#混合打ち) per character. Verify every exposure
   against the sheet, including any inserted ideal. Keep camera and world on ones. Preserve the exposure sheet,
   key drawings, breakdowns, in-betweens, cleanup and finished cels. Check the character layer
   without camera or effects. Correct spacing, facial acting, grip, contact and secondary motion.
   Use the [continuity guide](references/continuity.md) to chart spacing before in-betweening
   and compare each visible track with its intended arc, timing and contacts after cleanup.
   For a high-fps rig trial, plan `motion` and follow the workflow's `direct motion`
   example. Start from approved joint-local RGBA layers. Sample at delivery fps,
   constrain contacts, check bent ink, review suggested breakdowns and inspect every
   frame before hybrid registration. Count rig output separately from drawings.
   **Required hair gate:** For every cut with visible hair, record `static` with a reason
   or list the moving locks by ID in the cut sheet. For any moving lock, run the
   [per-lock hair gate](../../../docs/JAPANIMATION-WORKFLOW.md#hair-lock-gate) before
   accepting the composite. Register the approved art or director's markup; inventory
   the outer silhouette, mask-side/temple locks, bangs and fine foreground wisps.
   Missing locks, unverified overlap or unreviewed frames block handoff. Apply
   [hair coherence](../astrally-hair-coherence/SKILL.md) and plan `hair motion`.
   Use `direct motion --guides-only` and `direct hair-quality` for painted cels.
   Route changing depth order, contact or moving reflections through the shared 3D groom;
   do not accept a 2D cel or a guide-only receipt as proof of 3D motion.
   **Required accessory gate:** For dangling accessories, use the
   [hair and jewelry pass](../../../docs/JAPANIMATION-WORKFLOW.md#hair-jewelry-pass).
   Model the visible hard parts in Sculta. Preserve separate rigid parts and
   pivots in the shared 3D world. Hair and jewelry share head motion and wind
   as inputs, not a transform. Check attachment, contact, depth order and
   reflections through every delivered frame.
   For a 24 to 60 fps RIFE trial use `--fps 24 --output-fps 60` and check off-grid ideals.
   For automatic in-betweens or higher-fps trials, follow the [RIFE-Metal pass](references/rife.md).
   After key approval, pick the indispensable shapes (理想形) from the approved character
   art and draw them at the exact poses and frames needed. Pin each registered RGBA cel,
   its hash, approver and protected features in `KEYS/character.json`. Require one such
   endpoint for every AI pair. Stop if missing. Run
   `astrally direct inbetween KEYS NEW_TAKE --character ID --edit cut.json` before exposure.
   For an original cut without a source video, set `--fps` to the input timing
   sheet rate and mark cuts and holds. Never send backgrounds or
   composites to the interpolator. Compare every candidate with the ideal and adjacent
   keys. Redraw failures and rerun with corrected breakdowns before compositing.
   Inspect the generated frames separately and keep them out of the hand-drawn count.
   For measured tracks, use [check_spacing.py](scripts/check_spacing.py) to locate deviations.
   Preserve intentional accents. Review flagged intervals and boundaries at speed even when
   the measurements meet the chosen limits.
4. At handoff verify the frame content and set a fresh `inputs` path in hybrid.json.
   Run `astrally direct hybrid hybrid.json --lock-inputs` before transferring passes.
   Run `astrally direct hybrid hybrid.json NEW_TAKE` for the registered review composite.
   Check `input_status` and stop on stale or shifted passes, including on reuse.
   Keep fixed edit-time comparisons. Also use `direct cut-report` with `phases`
   and separate face, sleeve and hand regions to compare the same action phase.
   Prefer `--batch` for compatible RIFE-Metal builds. Use `--reuse PREVIOUS_TAKE` on
   inbetween and hybrid revisions, then review the complete result.
   Match the reviewed cels to the CG camera, edit clock, ground and prop contacts,
   occlusion mattes, cast shadows and reflections. Recheck the composite at speed.
   Return drift in the world to CG and acting defects to drawing. At movie assembly, follow the [motion blur pass](references/shutter.md).
   Run `astrally direct smooth` on the clean composites for a separate 90° trial when smoother
   motion is requested. Use the pinned edit where applicable. Protect ink, contacts and drawn
   smears. For required Apple GPU runs use `--shutter-backend metal`. In `report.json` check
   the device, `tracking` (`metal-pyramid`), tracked pairs, exposed frames and separate GPU
   times for flow and exposure. Compare against the clean take at
   speed before choosing a shutter or retaining 0°.
   Never count exposure samples as drawings, blur across cuts or process an accepted movie.
5. Before the director sees the first cut, complete one [internal review and re-export](../../../docs/JAPANIMATION-WORKFLOW.md#初回動画の確認と再出力).
   Astra watches the entire first encoded preview with sound at delivery cadence,
   fixes every issue in the editable sources across all affected shots, exports
   a separate complete movie and watches it through again. Record both versions
   even when no changes were needed. Keep unresolved findings open and continue
   repairs. Preserve independent still and playback reviews and director approval.
   A proof cannot be promoted to final by resizing it or changing its frame rate.

## Choose techniques per cut

Use `astrally docs japanimation --search "雨の夜に走って振り向く"` or browse the
[scene catalog](references/scenes.md). Select the main acting beat, then add only compatible
contact, camera, light or repair techniques. For example, run
`astrally docs japanimation --plan glance run rain night`. Put `--json` before `docs` for data.
The [techniques](references/techniques.md) link to [production accounts](references/sources.md).
Keep those observations separate from adaptations. A search hit proposes a method and conveys
no approval. Apply the project's frame-by-frame rules to historical timing ideas.

When given a production example, trace it with `astrally docs japanimation --source "正解するカド"`
or a source ID such as `--source s63`. Read the cited observation before choosing a technique.
Scene matches show where a method could apply. Never attribute the entire plan to the source.
Use `--plan handoff` for drawing checks, `--plan sequence-light` for lighting across cuts.
Treat the default tempo, resolution and AI trials as project choices, not studio practices.

For a gesture-driven music video, use `--plan lens-mv`. Compare the
[observed camera, edit and gesture timing](references/lens-mv.md) with the
[worked timing example](../../../docs/JAPANIMATION-WORKFLOW.md#lens-mv).
Use `foreground-pass` for a near-lens occlusion and reveal. Mark framing changes,
palette changes and gesture accents separately. Time the return to a readable
expression against the actual soundtrack. Use `reference-sheet`, `beat-insert`
or `audio-swap` independently for a single task.
Keep the combined reference out of the edit and interpolation inputs. Preserve the
approved board, world and character keys. Check the gesture muted, then replay
the decoded edit with the replacement audio against the same contact frames.

Fill a fresh [cut sheet](references/cut.md) with the protected detail, actual frame numbers,
chosen and omitted methods, layer handoffs and evidence. Check the performance alone, then
restore camera, base composite and effects separately. Diagnose the first failing layer, revisit
all uses and replay the revised cut. Keep these working notes out of blind review.

For Japanese scratch dialogue and timing, use `astrally finish voice-preview` (see [Voice Preview](../../../docs/VoicePreview.md)). Listen before changing performance timing; never treat scratch voices or cue windows as final dialogue or phoneme timings.

### Intent and motion gates
Before converting a director revision into a generated picture, movement, or animation rig change, call the verbatim intent preflight and honor its disposition. Use astrally_intent_preflight or astrally agent preflight; ask the returned question before a blocked edit. Carry pending approvals across turns. For locomotion use garment-independent joint centers and all-frame world-space gait evidence; follow docs/DirectorIntentGuard.md.


### Hand close-up output handoff

Before showing a newly drawn hand close-up or offering it as a video reference,
run [output review](../../../docs/OutputReview.md) on the final PNG/JPEG, not on
the editable layer alone. Author crossing and grasp as distinct phases with their
own camera-appropriate reference. Inspect both hands after any local correction.
Only the operator's staged still may leave this workflow; reuse separate
human approval for Muse submission or production replacement, never this
inspection report alone. Do not route around `revise` or `awaiting_review`
by attaching the draft path.
