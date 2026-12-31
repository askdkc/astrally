# Original character design in one request

Use the signed character gateway for a fresh, neutral, fully clothed adult
character design with a black groom, crimson irises and a tailored red standing
collar. This Blender authoring library targets the Studio female cage. It
supports cropped, bobbed, long, tied and pinned hairstyles, pleated skirts,
trousers, belts and long jackets. Review any unsupported costume detail or
identity drift against the artwork.

```sh
astrally produce NEW_DIRECTORY --one-shot --task "$BRIEF"
```

Supply the director's original brief once. The command runs the live Codex
roles, Lispect and Blender without a terminal confirmation between stages.
Each art attempt can generate eight images and two reviews. Each model attempt
uses a fresh maker and reviewer, a separate Blender build and a reopened
capture. These calls consume the current account's quota. Keep sufficient
disk space for the images, scenes and review records. On macOS run the
command in a desktop session with Blender access.

The first model is followed by at most three repairs. If all four fail,
an independent designer receives only the original brief and the four selected
drawings. The designer compares three approaches and measures the frontal
construction in native pixels. A fresh maker uses those proportions in a
separate reconstruction. This pass adds a third signed session, preserves all
four previous decisions and repeats the same inspection and independent review.
An invalid measurement stops reconstruction. A veto leaves the design blocked.
No operator keystroke can change a review result.

An actual repair to the Blender authoring modules can resume from that
blocked reconstruction with the signed dimensions intact. A change to
review code alone cannot start a repair. Each changed implementation gets
one fresh maker, build, inspection and independent decision, with at most
three repairs of the reconstructed design. The prior verdicts remain in
the same history. Exhaustion returns `blocked` and requires independent
redesign.

## Authority and replay

The host signs the new request for this canonical output path, task, program
pins and workflow policy. It keeps the review key outside the work directory.
This transaction makes no changes to the host's project registrations. It
refuses registered projects, existing art, external workers, alternate engines,
approval flags and imported scenes. Registered jobs continue to use their
original gateway and installation. Keep the build that made a signed job
available for replay.

Use `astrally produce DIRECTORY --one-shot` to reopen a signed transaction.
Omit the original task and other creation options. The optional
`--through-art` limit stops before the design assembly. Use `--budget N`
to limit new art attempts on this invocation. Neither switch grants approval.

## Reading the output

* Each master includes dedicated portraits and full-length figures. The host
  measures the native lip contact and verifies its editable layers. The
  original images and nearest-neighbor inspection crops go to independent
  art direction and QA. Each veto remains in its own signed archive.
* The design stage requires both accepted portrait and full-figure records.
  It passes the selected images to a separate maker. The maker supplies
  bounded styling controls. Blender receives the checked recipe, never model
  code written by the maker. The design uses the bundled Blender Studio CC0
  body by Dan Ulrich, separate garment meshes, distinct irises and tapered
  curves with local guide hashes.
* Inspect each `model/rNNN/work/character.blend` and its `portrait.png` and
  `figure.png`. The host opens the saved file in a second process. It checks
  eight head and eight body directions, plus the four matched views at the
  original dimensions. Inspect the overlays and per-view image differences
  with `art-comparison.json`. Read the independent verdict and technical
  inspection in `model/rNNN/decision.json`. A file in a rejected or
  interrupted directory has no approval.
  A rejected revision remains in the signed history when a Blender authoring
  module is repaired. Its recorded sources, files, decision and previous
  findings stay bound to its original receipt. Accepted revisions require
  their original authoring modules for replay.
* Read `inspect.json` for guide hashes, strand counts, measured distances
  between roots and skin, and mesh warnings. A zero error count can coexist
  with visual defects. A Lispect proof of a rejection verifies the rejection.
  Each upper and lower lash object has a `projected_tips_0_6mm` record.
  It excludes tips occluded by mesh surfaces and groups the remaining tips
  by horizontal separation in the camera plane. A gap above 0.6 mm starts
  a new group. This estimate excludes the lid contour and does not resolve
  occlusion between individual fibers. Check the renders at native scale.
* The design stage can create a model for the model sheet. It cannot issue
  director GO, certify a rig, release an unreviewed sheet, or grant production
  approval. Follow [character construction](ProductionGates.md#character-design-and-construction)
  for the independent v3 board, production matching and rig decisions.

The lip shader uses a shared horizontal contact axis with warm diffused
corner shadows and a narrower pressure line. See the shadow and highlight
steps in [Domestika's lip painting tutorial](https://www.domestika.org/en/blog/13473-free-tutorial-how-to-paint-realistic-lips)
and [MediBang's highlight example](https://medibangpaint.com/en/use/2021/08/how-to-paint-lips/).
Keep the neutral seam limits even when the pigment edges curve.

For new drawings the designer marks crown, chin and shoulder guides on
each draft independently, following the [turnaround alignment example](https://bake3d.ai/guides/character-turnaround-sheet).
The original layers and measurements remain in `layout/` and
`draft-landmarks.json`. Only the available neck allowance may be trimmed.
The head layer has an alpha mask inside that allowance. Its upper edge
stays below the jaw and its lower edge stays above the shoulder line.
The artist's marker places the mouth center. At full length the matching
portrait determines the width in proportion to head height, separately
for each angle. For instance, a 150-pixel seam on an 800-pixel head
corresponds to 42 pixels on a 223-pixel head. Every guide pixel must be
covered, and every seam column is measured again on the saved painting.
Inspect hair continuity, collar edges and skin at the join in both angles.
Reject any visible seam. The final drawings still need independent
measurements and the original Lispect portrait proof.
