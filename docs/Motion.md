# Motion Inspector, Motion Library and Director Controls

Use the checkout CLI or call `astrally_guide(name="motion")`. All MCP file paths
are relative to the project root. Each operation that saves work needs a new file.
Revisions keep asset paths by staying beside the input recipe. Reports and
previews leave creative review pending. Inspect the saved revision at playback
speed and check the rendered composite before making production decisions.

## Inspect local motion

Use FFmpeg, ffprobe and the motion extra for video. Probe the clip first,
then mark two stable anchors and the same identifiable points on each part.
Names start with a lowercase letter and can contain lowercase letters,
digits, underscores and hyphens. Use the probe's exact SHA-256 and decoded
review dimensions (longest edge up to 960). Coordinates are pixels from top left.

```sh
astrally --json motion analyze take.mov
astrally motion analyze take.mov --parts seeds.json -o tracks.json
astrally motion inspect tracks.json --plan timing.json -o review.json
astrally motion inspect take.mov --parts seeds.json
```

Example `seeds.json` for a single shot, using the existing
[Muse tracking format](MuseMotionRepair.md).

```json
{
  "version":"astrally.muse-track/1", "source_sha256":"REPLACE_WITH_CLIP_HASH",
  "decoded_size":[960,540], "cut_ordinals":[],
  "anchors":["wall","post"], "marks":["hand","prop","hair"],
  "keys":[{"ordinal":0,"points":{"wall":[60,200],"post":[300,200],
    "hand":[420,370],"prop":[435,370],"hair":[520,85]}}]
}
```

Declare interior cuts and reseed each new shot. An explicit null point marks
an occlusion until reseeded. Tracking uses forward and backward optical flow.
Uncertain observations stay missing. Use the saved tracks directly for
repeat checks. For 3D passes supply the same astrally.muse-observations/1
structure with exact presentation times, the source hash and the exclusive end.

Example `timing.json` for a 120-frame shot.

```json
{
  "source_sha256":"REPLACE_WITH_CLIP_HASH",
  "checks":[
    {"part":"hand","expected_fps":60,"max_acceleration":12000},
    {"part":"hand","relative_to":"prop","max_drift_px":2},
    {"part":"hair","start":0,"end":40,"every":2},
    {"part":"hair","start":40,"end":100,"every":3},
    {"part":"hair","start":100,"end":120,"expected_fps":0}
  ]
}
```

Checks use zero-based, half-open intervals within one shot. Choose one timing
rule per window. Use `every` for exact exposures starting at the first frame,
`changes` for a list of absolute transition ordinals after that frame, or
`expected_fps` for average motion rate (zero for a hold). Without a plan,
all tracked points are screened for continuous movement at the delivery rate.
A plan tests only its declared windows. Keep intentional stillness explicit.

The inspector removes the anchors' translation, rotation and uniform scale.
Use stable background features on the relevant depth plane for camera motion
or two head landmarks for local acting. Parallax, perspective, slow subpixel
movement and tracking noise can bias measurements. The position change
threshold defaults to 0.5 pixels at the initial anchor scale (`tolerance_px`).
Effective fps counts the initial position and changes per second, or zero
for stillness. Drift is displacement from the initial relative offset.
Acceleration is measured in pixels per second squared. A projected contact
requires separate depth and physical checks. A gap marks the interval
`review_required`. A `candidate_defect` warrants playback review. Exit 0
means the diagnostic ran. Check findings and unresolved intervals separately.

For lip timing or hair shape checks pass a source-pinned
`astrally.muse-motion/1` review as `--plan`. See [the example](../examples/muse-motion/review.json).
Set its source_sha256, exact end_pts, cut_ordinals and independent dialogue
onsets. This mode returns the Muse report and uses inclusive ordinal pairs.

## Extract, search and apply

```sh
astrally motion extract tracks.json --channel hand.x --name hand-reach --tag acting
astrally motion extract world.json --channel camera.position.z --name slow-push --tag quiet
astrally motion search "quiet push"
astrally motion apply motion-library/slow-push.motion.json world.json --target camera.position.z -o world-02.json
astrally motion apply motion-library/hand-reach.motion.json shot.json --target yaw --amplitude 12 -o shot-02.json
```

Use `--library DIR` to separate collections and repeat `--tag` for search.
An entry holds one scalar curve, a source hash, evidence hash, sample times,
values and a checksum. Search shows a compact numeric preview. Extract a
single shot with `--start` and `--end` as zero-based ordinals relative to
the first picture. Missing points or a cut in the interval block extraction.
Keep the original reference, seed file and permissions separately.

- Tracked inputs support `part.x` and `part.y` in anchor-length units.
  Use `anchor.x`, `anchor.y`, `anchor.scale` or `anchor.angle` for midpoint
  pixels, separation in pixels or unwrapped angle in degrees. These are 2D
  measurements. Interpret them before transferring a camera move.
- Authored Metal mesh shots use `yaw` in degrees.
- Direct World uses `camera.position.x`, `camera.target.z`, `camera.lens_mm`,
  `node.head.yaw` and `node.head.y`. Substitute the actual node and axis.
  Positions are in metres, yaw in degrees. Rotation keys preclude competing yaw.

Application replaces the selected channel over the target shot. It maps the
first and last samples to the first and last target frames and interpolates
by source time. The target's starting value sets the baseline unless you
supply `--offset`. A signed `--amplitude` scales the peak absolute excursion
from the first sample, with a negative value reversing direction. Supply it
for measured motion or a different channel. Check transferred timing, held
drawings, joint limits and collisions again on the new revision.

## Director Controls

Install the optional browser dependencies once in the project. The exported
page embeds verified package bytes and the mesh data. Keep it private.

```sh
npm install --prefix build/preview --ignore-scripts --no-audit --no-fund three@0.187.0
npm install --prefix build/motion-tools --ignore-scripts --no-audit --no-fund tweakpane@4.0.5
astrally director preview shot.json -o panel.html
astrally director describe shot.json
astrally director revise shot.json controls.json -o shot-03.json
astrally direct preview shot-03.json review-03.html
```

For an `.astrmesh` recipe open the offline panel. Adjust framing, the current
frame's yaw, the whole orbit offset, existing poses and key light. Compare
the original at the same frame. **Save controls** downloads a hash-bound
patch. Use the downloaded filename in place of controls.json. Run the
native [shot review](AuthoredShots.md) after revising. Wireframe is preview
only. Browser shading is approximate. A new recipe requires a fresh patch.

For programmatic changes take the `controls` object from `director describe`,
keep version and recipe_sha256 and supply just the fields to change. For
mesh shots the fields are yaw (one angle per frame), center, height_units,
lighting (InkLight or null for default) and poses (source frame indices).
For Direct World use the JSON controls for wind, lens_mm, position, target,
node_yaw (node to degrees) and friction (surface character to coefficient).
World controls replace the named track with a constant. Use the library for
animated tracks. Recompute simulation after changing physics.

## NatuPy secondary motion

For adult avatars only. Run this short synthetic example from the checkout.

```sh
astrally motion natupy examples/motion/thorax.json --adult --volume 400 --condition sports -o sway.json
```

Supply JSON with `fps` (at least 1) and 3–36000 evenly spaced `frames`.
Each frame contains the thorax origin in world metres (`position`), a 3×3
`rotation` matrix stored as rows, and optional `arm` from −1 to 1 (default 0).
The columns give body left, up and forward in a right-handed Y-up world.
Align the origin on the trunk midline using the resting N3 point. Smooth
captured motion before differentiation. Set top-level `loop` to true only
for in-place cycles without a duplicated end frame. Three warm-up cycles
precede the saved cycle.

Use 100, 200, 300, 400, 534.21, 635.07, 743.54, 859.93 or 984.55 mL per
side. Conditions are `none` (default), `bra`, `sports` and `bikini`.
`--softness` ranges from 1 to 2 and `--damping` from 0.25 to 1. Both default to 1.

The new file records the input hash, settings, bilateral `rest_m` and
`displacements_m[frame][side][point]` for L and R, 19 points each.
For a chest parent with matching axes, add N3 displacement to the local
rest offset of a child control. For a skinned world-space vertex, rotate
the weighted displacement by the frame rotation before adding it. Avoid
driving the same area twice with spring bones. The bake leaves the rig untouched.

Python callers can import `SwayModel`, `arm_swing` and `drive_from_poses` from
`astrally.motion.natupy`. The upstream CSV interface is also available via
`python -m astrally.motion.natupy --help` and outputs millimetres for one side.
See the [NatuPy usage guide](https://github.com/mino-minomushi/NatuPy/blob/dfc65a6cee27d32ca167632c95808764f6039b1a/docs/USAGE.md)
for bone offsets and vertex weights. Astrally bundles the MIT-licensed 0.1.0
runtime with losslessly compressed coefficients and local formatting changes.
This experimental model was compared with FEM simulations. It does not
establish medical outcomes or garment performance.

### Apply a bake to a Blender rig

Use Blender 5.3, Lispect and Z3. Start with a saved file and the JSON
from `motion natupy`. The following writes a new file beside the original.

```sh
astrally --json motion natupy-rig sway.json actor.blend --adult -o actor-sway.blend
```

The command selects the sole local armature and one pair of free controls
such as `breast_L` and `breast_R`, `breast_01_L` and `breast_01_R`, or
`breast.L` and `breast.R`. Use `--rig Actor --left CTRL.L --right CTRL.R`
to resolve other names. Set `--start 101` to place the first sample at
frame 101. The default is the scene start. Match scene fps to the bake
and keep all samples within the scene range. The action holds the endpoint
values beyond the sampled interval.

This applies the N3 displacement to each control in its local basis.
Use an upright rest rig facing −Y with +X toward body left, constant positive
uniform object scale, and two disconnected sibling controls under the chest.
Keep the chest hierarchy at unit pose scale. Scene units and bone roll
are accounted for. Disable external spring simulation on the same controls.
The worker rejects locked or constrained controls, existing location keys
or drivers on the targets, and NLA tracks. It copies the active single-strip
action, preserves the original and adds six linear location curves.
It does not create bones, paint weights or infer thorax poses from the scene.

The worker reopens the file and compares every key time and value.
Lispect checks the reported inclusive span, six keys per sample and
maximum per-axis local error of at most one micrometre. Review evaluated
deformation and contacts separately. The JSON report includes file hashes
and `write_seconds` for curve writing alone. To benchmark on a disposable
directory, run Blender with `-b --factory-startup --disable-autoexec
--python-exit-code 1 -P tests/natupy_blender_fixture.py -- --bench DIR`.
The 36,000-frame standard insertion baseline can take several minutes.

## MCP tools

Use the same arguments as the CLI with project-relative paths. CLI `--tag`
maps to a `tags` array. Keep large observation tracks on disk.

| Tool | Inputs |
| --- | --- |
| astrally_motion_natupy | source, out, volume, adult=true, optional condition, softness and damping |
| astrally_motion_natupy_rig | source, blend, out, adult=true, optional rig, left, right and start |
| astrally_motion_analyze | source, optional parts and out. Include out when tracking |
| astrally_motion_inspect | source, optional parts, plan and out |
| astrally_motion_extract | source, name, channel, optional parts, start, end, tags and library |
| astrally_motion_search | optional query and library |
| astrally_motion_apply | entry, recipe, out, optional target, amplitude and offset |
| astrally_director_describe | recipe |
| astrally_director_preview | recipe, out, optional three and pane package directories |
| astrally_director_revise | recipe, patch as a path or object, out |
