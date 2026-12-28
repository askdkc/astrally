# Character 3D · Editable Blender characters

For critique or reference-only work, stop at the requested findings or artwork.
For builds and repairs, keep the director's scope and pending decisions.

## Establish the comparison

1. Run Astrally's intent and character preflight. Verify MCP, face inventory,
   Humanoit and Lispect. Verify the scene before interactive Blender edits.
2. Record the **start revision** to edit, the **comparison revision** to measure
   against and a fresh **candidate**. Reopen the start file and confirm head,
   outfit, materials, controls and neutral pose. Changing the comparison image
   leaves the working model unchanged.
3. Index each part by object ID, approved view and crop, camera, landmarks,
   inferred or missing details and protected features. For complex overlaps
   add an isolated part, clay view, transparent construction lines and assembly
   order at the same angle. Keep drafts out of the locked art.
4. For new characters review distinct front and three-quarter masters before
   any turnaround. Keep the v3 board, reference preflight, independent art review
   and anime Sheets 01–06 before production modeling. For revisions carry forward
   the approved pack. Never fill a missing reference with the candidate.

## Choose the starting geometry

- **New build** — Check the local masters and permitted bases for provenance,
  proportions and expression range. Fit one shared volume to the locked views.
  Match landmark heights in front, thickness in both profiles and overlaps in
  diagonals. Inspect bare geometry before UV or pigment.
- **Existing character** — Preserve object IDs, shape keys, weights, controls,
  actions and approved asymmetry. Check whether pose, deformation or the mesh
  caused the discrepancy. Isolate the requested edit on a copy.
- **Generated mesh or transplanted part** — Preserve the raw import. Capture
  silhouette, unlit base color, normals and lit material from the same camera.
  For stains in base color check texture and UV boundaries. If they appear only
  under light, inspect normals, roughness and occlusion. For a broken outline
  inspect loose shells, fused gaps and jagged edges in wireframe. Test color
  cleanup and geometry repair independently. Protect fine splits and skinning.
  Record separate transfer checks for retopology, UV changes and rebaking.

## Compare a full body and a separate head

Use the [0xCheshire trial](https://x.com/0xcheshire/status/2137553177897746551)
when a full-body seed captures a layered skirt but loses hair detail. Use
permitted, component-split GLBs from Hunyuan 3D or Tripo if supplied. Obtain
permission before sending artwork to any service. Preserve both raw files.
The generator's front, front diagonals, profiles, back, top and bottom set
lacks both rear diagonals. Keep all eight v3 azimuths and separate head views.

1. Record units and corresponding landmarks on both imports. Align the head
   by eye line, ears and neck in one transform. Compare the original assembly
   with a copy containing only the proposed replacement locks. Preserve the
   approved face, scalp attachment, material IDs and deformation data.
2. Overlay transparent reference lines on registered clay and compare projected
   seams and part boundaries. Trace skirt panels through folds to the hem and
   lining. Check ear gaps, forked tips and the nape from below. Reject smoothing
   that closes a gap or erases a split. Keep overlays out of the measured CG.
3. Sample unlit swatches against the original approved palette under the same
   color transform. Record drift from generated redraws. Reopen the assembly,
   compare every required view and the withheld angle, and retain the original
   if any protected check regresses. Use WebGL for navigation only.

## Style straight hair with VHBM

[slot_asuna_ai’s Virtual Hairdressing-Based Modeling (VHBM)](https://x.com/slot_asuna_ai/status/2137154620938182735)
starts with straight hair that can be cut, tied and braided in 3D. Try it
when changing one braid would otherwise require reshaping adjacent locks.

For an Astrally trial, save the straight groom with one curve per strand,
stable root IDs and uncut lengths. On a copy, record the selected sections,
cut lengths and tie positions in order. For a three-section braid, pass the
left section over the center, then the right over the new center. Repeat
to the tie, recording which section passes over at each crossing.

Reopen the copy and move one tie. Check that the roots and untouched locks
stay fixed. Trace each section through the crossings from both sides and
underneath for gaps or penetration. Restore the straight base and replay
the steps. Compare all eight views with the approved art and time the same
edit on the existing groom, including setup and rechecks.

## Inspect parts in the assembled figure

Lock scale, pose, projection, crop and light. Disable simulation and view-driven
corrections for the neutral comparison. Overlay the same approved contour lines
on each clay capture. Keep expression and gaze comparisons separate.

| Part | Trial on a copy | Check after assembly |
| --- | --- | --- |
| Head and eyes | Inspect actual mesh loops around eyes and mouth. Compare skull, lids, iris and highlight separately. | Compare jaw depth, far eye and mouth corners from both sides. After rig approval check blink closure and gaze recovery. |
| Hair | Build one representative lock from root to tip. Inspect cross-section, fork and underside before repeating. | Compare the whole head with the fixed baseline. Check roots, gaps, accessory seating and contact with ears and collar. |
| Outfit | Record protected body, hands, feet and skin material IDs. Fit each layer to the body. Keep garment shadows with their garment. | Toggle outfits and accessories off and on. Check for residual marks on skin, changed proportions, hidden intersections and missing lining. |

At the first modeling defect, research a free public tutorial before editing.
Record the passage, prediction and matched trial. Inspect every shared use,
including hidden areas. Keep failed trials and apply Astrally's three-miss rule.

## Reopen and verify

Reopen one saved candidate for every required view. Inspect the reference,
candidate, overlay and difference per view. Keep the 90% per-image initial fit,
anime per-part boundary checks and final zero differing RGBA pixels. Preserve
the applicable face, whole-model and independent reviews. Agree Sheet 07 limits
before rigging and review Sheet 08 motion after rig approval.

For export, reimport the requested format into a clean scene. Compare scale,
orientation, materials, names, weights, expressions and actions against the
saved source where supported. Report losses explicitly. Record revision, camera,
frame, evidence paths, protected checks, remaining issues and review status.

Adapted from [CheshireMew/character-3d](https://github.com/CheshireMew/character-3d/tree/1a6adc0dd15ea0dd869eaad578acd5a4ab03dd9b).
Astrally uses these methods without installing external scripts or assets.
