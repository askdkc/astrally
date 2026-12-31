# Blender portrait measurement with Astrally

Use this adapter for a saved editable portrait that already has an independently
checked eight-view registration. It preserves the actor, camera basis, masks,
object labels and original panels. It is a comparative measurement workflow.
Character production approval, rig review, contact inspection, and director GO
remain separate.

## Register once

Run the project installation from the workspace. Use a fresh destination.
Set the brief to the director's full instruction, including any explicit
view-dependent design decisions for the reviewer.

```sh
.venv/bin/astrally produce project-01 --task "$BRIEF" \
  --reference front=ideal.png \
  --blender-registration revision/registration.json \
  --lash-guide guides.json --prepare-only
```

The front file must have the same SHA-256 as the registered panel. All eight
panels come from the registration. Place the packed Blender file and the
independent verifier.json beside registration.json. The receipt must bind
the registration digest and model digest. Keep the original review record.
A local receipt records the supplied binding. The signed board review is
performed independently at runtime.

For meshes named Lashes.l.upper and the corresponding lower and right groups,
provide native pixel polylines keyed by angle, l or r, then upper or lower.
Use empty lists for an occluded side. Include exactly the front, two front
diagonals and both profiles. Repeated views are rejected. Rear visibility
is tested separately.

## Resume and inspect

```sh
.venv/bin/astrally produce project-01
```

The registered gateway checks the independent board signature before the
first capture. A rejected board cannot be retried in place. Preserve the
reason and obtain the director's decision on a changed plan. Code or input
changes invalidate existing pins.

Each measured revision includes work/, captures/ and measurement/. Inspect
measurement/review.html, each direction's index.html and the full-resolution
replay images, including raw captures. The montage overlay.png shows half
opacity. scores.json contains integer millionths and checks.lisp records
the decisions. A proved negative decision still means the threshold failed.

The lower hair region begins at 540/1254 of the panel height. It includes
the nape and lower locks and cannot distinguish individual tips.
Texture compares the visible inter-lock seams. RGB uses reference support
and absolute channel error. Hidden pairs are checked for absence and must
be excluded from visible scores. Every visible eye and ear, each iris,
hair and seam measurement is checked independently. The complete face
gate, strict RGBA comparison and blind review are also required.

## Submit a bounded pose correction

```sh
.venv/bin/astrally produce project-01 --blender-edits correction.json
```

Provide a JSON array. Each record specifies mesh, view, center, sigma and
delta. All three vectors use local Blender metres. Each displacement component
is limited to 0.03 m. Corrections affect an existing point-domain turn_VIEW
attribute through a Gaussian falloff around center. Geometry Nodes must
already consume that attribute. Mesh topology and cameras remain fixed.
Each submission starts from the registered model. Include all retained
corrections in the recipe. The adapter processes one revision per request.
Inspect intermediate views separately. No animation or final delivery is
authorized by this comparison.

## Opaque background comparison

Use `--white-background` only on initial registration when the director has
specified opaque white presentation. Original files and the transparent beauty
pass remain pinned. The inspector writes a separate `white.png` and
`final.json` under each measurement direction, composites straight alpha over
white and compares the decoded output to the original. The host-wide view
comparison uses that opaque capture. Source mask, strand, iris, ear and other
local comparisons still use the original, transparent pass. Nonopaque reference
images are incompatible with this mode.

## Continuous pose data

The portrait adapter can also consume sparse per-vertex offsets. Each record
has mesh, view, channel and offsets. A row in offsets is a zero-based vertex
index and three finite numbers. Each index occurs once per record. Turn and
turn_half deltas use the existing mesh's local coordinates in metres. The
turn_half basis has quarter influence halfway to the next direction. Chroma
offsets change scene-linear point color. These channels require a compatible
modifier graph. Inspect the reopened positions. A saved attribute alone does
not establish that its influence is visible. The face contact probe expects
the named Cranium, paired Sclera and lash meshes and a reserve camera.

For the paired hair slides the gateway records their observed spans above the
eyes. The 32-angle target curve is a proposal derived from the eight measured
views. The intermediate widths need separate verification. Split glints, other
gold hardware and antialiased borders can change the automatic component count.
Use the full renders alongside the mask measurements.

## Registered accessory checks

For a compatible paired ear rig, set `--earring-vertices LEFT RIGHT` at
registration. The numbers are zero-based lobe vertex indices in the original
Helix l and Helix r meshes. Verify correspondence on the evaluated geometry
before registration. The probe expects Wire and Wire.001 to be 78-vertex
hooks with a six-vertex attachment ring starting at index 6. At all 64
sampled angles the center of each ring must stay within 0.001 mm of its
own ear anchor. This measures attachment only. It does not establish correct
chain length, lack of intersections, or correct exposure.

The second test reports visible gold component bounds and 2 px contour
matching in earrings.json for each native panel. The color segmentation is
specific to the amber drop design and framing. A missing or extra component
fails the view. Compare against the original and check the intervening
angles separately. White background mode retains the unchanged raw captures
in the replay directory.
