# Strict production and release

A production lives under a directory with `production.json`. Use one directory per revision. Astrally verifies signed evidence in order and rejects missing, changed or unapproved inputs. Standalone studies, rehearsals, technical previews, board GO and world review decisions carry no delivery authority. Movie release, finish delivery and cinema packaging require signed production evidence even when the project file is absent.

For a standalone Blender character, use the [signed master workflow](BodyMasters.md#drafts-and-approved-character-masters).
The library verifies the saved pose against its own reference contract. Film
stages still require the shot-specific evidence below.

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
