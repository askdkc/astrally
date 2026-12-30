# Reconstruct and check hair locks

Use this for a lock that descends from root to tip and has one continuous
horizontal span at each height. Prepare an isolated mask for the **same lock**
in each registered orthographic view, including any sections hidden by other
locks. One whole hairstyle mask fits one solid envelope. Separate the locks
before fitting to preserve gaps, overlaps and independent tips.

Install the project's `head-fit` extra for OpenCV and SciPy. In a checkout
with an editable install, try the analytic fixture from the repository root.
Each output directory must be new.

```sh
source .venv/bin/activate
python examples/fiber/hair_views.py output/hair-refs
astrally surface groom reconstruct output/hair-refs/views.json output/hair-fit
astrally surface groom check-hair output/hair-refs/views.json output/hair-fit/hair.obj output/hair-review --baseline output/hair-fit/report.json
astrally surface groom generate output/hair-groom --guides output/hair-fit/guides.json --template wavy
astrally surface groom verify output/hair-groom
```

The fixture derives nine images from equations. Front and profile drive the
fit. The 37° view tests depth independently. Add `--eight` to the example
script for eight directions at 45° intervals with six held-out angles. Replace the OBJ path in the
third command to check an artist edit. The optional baseline requires the
original JSON bytes and image hashes, while allowing a new mesh.

## Reference file

Before fitting character hair, pin the accepted master JSON with both
[portrait measurements](ImageBoard.md#portrait-proportions). Use the file's
SHA-256, relative to views.json. The analytic fixture declares
`"diagnostic":true` and its report is explicitly diagnostic only. Do not
use that setting for character work. A supplied master is always checked.


```json
{
  "version": "astrally.hair-views/1",
  "character_master":{"file":"master.json","sha256":"REPLACE_WITH_FILE_SHA256"},
  "views": [
    {"id":"front", "yaw_deg":0, "origin_px":[256,32], "px_per_m":2000,
     "locks":{"bang":{"image":"front.png","mode":"alpha"}}},
    {"id":"side", "yaw_deg":90, "origin_px":[256,32], "px_per_m":2000,
     "locks":{"bang":{"image":"side.png","mode":"dark","threshold":110}}},
    {"id":"review", "yaw_deg":37, "origin_px":[256,32], "px_per_m":2000,
     "holdout":true, "locks":{"bang":{"image":"review.png"}}}
  ]
}
```

- Paths resolve from the JSON directory. Use 8-bit images. White (default)
  selects grayscale above the threshold, dark selects at or below it, and
  alpha selects opacity above it. The default threshold is 127. Remove text,
  skin, background objects and noise before measuring. Use a clear margin.
- Use unique view names and stable lock names with 1–64 ASCII letters,
  digits, underscores or hyphens. A view can observe a subset of locks.
  By default each reconstructed lock needs at least two independent fitting angles.
  A front/back pair alone cannot establish depth. Reserve additional views
  with `holdout: true`. The standalone checker can use a single view.
- Use metres with X right, Y up, Z toward the front camera. Set the world
  origin's pixel coordinates and pixels per metre for **each** image.
  Pixel (0,0) is the upper left pixel centre. With yaw θ and scale s,
  u = u₀ + s(x cos θ − z sin θ), v = v₀ − sy. Keep cameras level.
- OpenCV extracts the masks. Across the common height range, least squares
  recovers X and Z from row centres. Nonnegative least squares recovers
  squared ellipse radii from squared half-widths. Give a less reliable
  lock image a lower `"weight": 0.3` (range 0 < weight ≤ 1, default 1).
  Weights affect the fit only, never the checks. Choose `--points` from 4 to 128 (default 64).
  Each station has 32 vertices. The capped mesh and guides share a centreline.

## Revise by measurement

In a `create-3d` parts plan select `{"kind":"hair","authoring":"hair-views"}`.
The plan describes the handoff. Run the reconstruction separately before
importing the mesh into a Blender copy. CLI and MCP guide name is `hair-views`.

```sh
astrally surface groom reconstruct views.json fit --points 90 --simplify-mm 0.35
cp fit/stations.json edit.json
# Edit the named lock in edit.json, then rerun with the original references.
astrally surface groom reconstruct views.json r2 --stations edit.json
```

Each overlay has a matching JSON file. Find the affected height `y_mm`.
Left and right errors are reference minus mesh in screen mm (positive
means move right, null means one span is missing). For a front view,
add the mean of both errors to X and half their difference (right minus
left) to the X radius. At 90° screen right points toward negative Z.
Review all views after every change. `p95_mm` uses the individual camera scale.

The editable `stations.json` records raw [X, Y, Z, X radius, Z radius] in mm
from root to tip. Keep decreasing Y, positive radii and equal sample counts.
Regeneration checks the reference and image hashes. It reads the original
unsmoothed rows, so repeated runs do not accumulate smoothing.
`smooth_mm` (initially `--smooth-mm 1.1`) bounds each section's movement
during curvature reduction, with fixed root and tip. Set zero for exact rows.
`simplify_mm` (default 0, override with `--simplify-mm`) bounds additional
ring displacement at omitted heights. This only reduces the OBJ. Guides
retain every station. Neither tolerance guarantees a silhouette score.

For a short lock with only one front fitting mask, supply an explicit
spherical depth hypothesis at the top level of views.json, e.g.
`"scalp":{"bang":{"center_mm":[0,-80,0],"radius_mm":95,"offset_mm":4.5,"half_depth_mm":3,"side":"front"}}`.
The raw centre lies on the expanded sphere on the chosen front or back
hemisphere. Depth is inferred, recorded in `inferred_depth`, and requires
a separate holdout with |sin yaw| > 0.5. Never use this for hanging locks
outside the sphere. The workflow and example tolerances come from
[the illustrated summary](https://x.com/tetumemo/status/2137753026383561187).

## Read the evidence

`hair.obj` uses one named object per lock. To recheck an edit, export
triangles in world metres, preserving `o` names and positive one-based
indices. Apply transforms before export. `guides.json` stores the ordered
lock IDs, positions and X/Z radii. The existing groom generator uses the
positions as style paths and its own profile for strand thickness.
Scalp attachment, materials and movement need separate work.

Both commands reopen the OBJ and write `report.json` plus one PNG per lock
and view. Grey is overlap, blue is missing, red is extra. Each object is
projected independently, including hidden triangles. The checker measures
intersection over union and symmetric boundary F1 within two native pixels.
The reported p95 is the worse of the two directional 95th percentile edge
distances in pixels. A completely missed projection has null p95.

Exit 0 requires at least 0.95 on **both** scores for every observation,
no projected vertex outside the frame, paired opposing edges, nondegenerate
triangles and positive signed volume per object. Exit 1 preserves evidence
for a failed measurement. Exit 2 indicates invalid input or an execution
error. Check the overall result as well as the individual measurements.

These checks cover projected shape and basic mesh integrity. They cannot
validate scalp contact, self-intersections, strand collisions, texture,
motion or artistic quality. Loops, horizontally branching shapes, twisted
sections and perspective photos exceed this reconstruction model. The
[illustrated hair workflow](https://x.com/gznnk_/status/2137574333623173606)
inspired the measurement loop. Its cropped panels lack camera calibration.

## Project ink, video colour and motion

Use these optional top-level fields in views.json. Keep the original fitting
masks separate. A paint camera has its own registration and a binary white
mask of **visible hair only**. Do not reuse a held-out image as a paint input.

```json
{
  "groove_mm": 0.65,
  "paint": [
    {"yaw_deg":0, "origin_px":[256,32], "px_per_m":2000,
     "visible":"front-hair.png", "ink":"lines.png", "video":"turn.mp4", "frame":0},
    {"yaw_deg":90, "origin_px":[256,32], "px_per_m":2000,
     "visible":"left-hair.png", "video":"turn.mp4", "frame":24},
    {"yaw_deg":180, "origin_px":[256,32], "px_per_m":2000,
     "visible":"back-hair.png", "video":"turn.mp4", "frame":48},
    {"yaw_deg":270, "origin_px":[256,32], "px_per_m":2000,
     "visible":"right-hair.png", "video":"turn.mp4", "frame":72}
  ],
  "wind":{"pin_y_mm":0,"free_y_mm":-182,"amplitude_mm":3,"wavelength_mm":430,"hz":1}
}
```

- Supply isolated black strokes on white in `ink`. Projected darkness and
  facing drive actual inward displacement, capped at 35% of the smaller
  section radius. Detail is evaluated before simplifying rings. This carves
  the visible surface of a lock, without joining separate shells.
- Supply local MP4/MOV video with FFmpeg on PATH. Frame numbers start at zero
  in display order. Use aligned, flat-colour frames with highlights, shadows
  and occluders excluded. Input colours are treated as sRGB. A triangle
  depth buffer and mask restrict samples. Linear RGB is weighted by the
  fourth power of facing. If a calibration swatch shows a known shift in
  a camera, supply its three positive `gain_rgb` factors in encoded RGB
  before linearisation. Leave this out for matched cameras. Each lock needs a sample. Inferred vertices start
  with the nearest colour on that lock, then diffuse across connected edges
  for 24 iterations while measured samples remain fixed. Review the Boolean
  Observed attribute. This cannot recover unseen pigment or remove lighting.
- Wind is an analytic head-space wave along X, with smooth falloff from the
  fixed upper region to full amplitude below free_y_mm. Choose pin_y_mm at
  or below the lowest root. Equal positions share phase and amplitude.
  Check length change and contact separately. This is a procedural animation
  control and does not simulate collisions or cloth.
- `fields.json` binds per-vertex data to the exact OBJ digest. To create
  an editable 48-frame Blender copy from a checkout, run

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  -P src/astrally/surface/hair_fields_blender.py -- fit new-hair.blend
```

The importer uses Z up, maps +Z toward -Y, and retains separate locks.
The two wind keys are sampled at the scene FPS. On a StudioHead working
copy, the Python bind helper preserves the toon ramps and mutes Lag.Yaw
and Lag.Pitch while driving wind. Preserve the untouched master.

## MCP

Read `astrally_guide` with `{"name":"hair-views"}`. In an unprotected
project use `astrally_hair` with project-relative paths. For example,

```json
{"references":"refs/views.json","out":"fit","points":90,"simplify_mm":0.35}
```

For revision supply `stations` instead of `points`. For checking supply
`mesh` and optionally `baseline` pointing to report.json. Each call needs
a fresh output folder. Keep all inputs within the project, without symlinks
or parent path components. Review the returned passed flag before transfer.
