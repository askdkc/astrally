# Hand-still output review

This gate sits after drawing/recomposition and before the operator stages a
still for review. It is not an automatic anatomy classifier. It does not
grant permission to upload to Muse, attach in chat, or replace a cut.
It complements intent preflight and does not alter the image.

```sh
astrally output-check cels/promise-crossing.png reviews/crossing-spec.json
astrally output-check cels/promise-crossing.png reviews/crossing-spec.json \
  --review reviews/crossing-visual.json --stage staged/promise-crossing.png
```

- Exit 3: awaiting visual evidence, uncertain, or a visual veto. No staging.
- Exit 2: invalid input, revision mismatch or staging error. No overwrite.
- Exit 0: all still checks cleared, with exact bytes staged if requested.
  The report still records `artistic_approval: false`.

Freeze the cut, phase, producer, standard `hand_cel`, stage `line_art` or
`finished_still`, and both `pose_reference` and `production_reference`
(`{id, version}`, optional SHA-256) in the spec. Production art may set costume,
lighting and the camera even if its anatomy is the defect being repaired.
Set a distinct `framing_reference` only when the director provides a different
camera/composition authority; otherwise it defaults to the production art. A crossing may be physically distinct from a closed hook; write
explicitly what the selected reference establishes. Don't count hidden fingertips
as missing. Both hands are checked after a local correction.

Open both actual drawings, not just the source geometry. The visual report is
bound to `candidate_sha256` and `spec_sha256` returned by the first command.
Provide `reviewer` and the following `findings` exactly once:

- `left_articulation` and `right_articulation`: trace the visible skin contour
  from root through joint to tip. Name anatomical ownership as the shot warrants;
  the field names refer to screen side.
- `occlusion`: identify what covers which finger at overlap, with no invented tip.
- `contact`: verify the visible relationship appropriate for the phase. A
  flat image of a crossing does not establish out-of-plane physical contact.
- `line_finish`: verify contour, nail orientation, and readability, not merely
  that the marked region contains ink.
- `shot_framing` and `costume_identity`: use the actual production art for
  scale, framing, character ownership and cuff/costume design even for line art.
- For `finished_still` only, also require `palette_materials` and
  `lighting_background`. Don't claim these passed for an uncolored cel.

Each finding has `verdict` (`pass`, `fail` or `uncertain`), a specific
`observation`, `candidate_region` as [left, top, right, bottom] pixel bounds,
and `reference_region` as the same bounds normalized to [0,1] in the
reference selected by that check group (pose, framing, or production). The program
decodes the candidate and rejects invalid or flat candidate witnesses.
Reference IDs/versions locate the reference for a human/visual reviewer; the
program does not infer the finding or read the reference pixels from that ID.
Producers can record defects, but cannot clear their own work using their
recorded handle.

**Trust boundary:** Operate staging from a supervisor-controlled environment
and take the spec and report through a trusted review channel. The name in
the report is a bookkeeping check, not authenticated identity. This command
does not isolate other programs, prevent a producer with the same filesystem
privileges from writing reports, or control attachments outside the workflow.
Do not put provider keys or production write privileges in the drawing
environment. A route that accepts arbitrary draft paths is not protected.
The operator uses the byte-for-byte file staged by the successful command,
not the authoring path. Separate director approval for the exact staged
revision is still required when consuming it for animation/compositing.

MCP: `astrally_output_check(image, spec, review?, costume_reference?)` uses the same evaluation
with project-relative paths. It never stages or sends files.

Video: this check intentionally rejects multi-frame files. A passed still
never clears an encoded shot; use per-frame/cut review and separate approval.

## Automatic costume comparison

For registered artwork, add `production_reference.sha256` (the SHA-256 of
the exact production file) and a top-level field like this to the trusted
shot spec before collecting the review.

```json
{
  "costume_regions": {
    "left_cuff": {"reference": [80, 90, 144, 122], "candidate": [86, 90, 150, 122]},
    "right_cuff": {"reference": [300, 90, 364, 122], "candidate": [300, 90, 364, 122]}
  }
}
```

```sh
astrally output-check cel.png spec.json --costume-reference production.png
astrally output-check cel.png spec.json --costume-reference production.png --review visual.json --stage staged/cel.png
```

MCP accepts the same project-relative file as `costume_reference`. Use both
the field and file or omit both for the existing review-only workflow.
Missing or stale evidence stops the check with exit 2. Supply 1–64 named
pairs of equal-size pixel rectangles with exclusive right and bottom edges,
up to 25 million pixels in total. Include a visible edge or detail in each
reference region. Flat references are rejected.

Each pair must match exactly after decoding to RGBA8, including transparent
pixels. A single difference returns `revise` (exit 3) even with a passing
review. Inspect `costume_check.regions` for the count and the enclosing
`difference_box` in candidate coordinates. An exact match still requires
independent visual findings. Choose registered crops for each view and stage.
Changes in pose, shading, background within a crop or JPEG compression can
trigger differences. The check cannot identify garments outside these crops
or establish ownership.

Rebuild the [OpenCV bridge](Metal.md) for the native CPU comparison.
The report identifies `opencv-cpu` or the equivalent portable `numpy` path.
Run `PYTHONPATH=src python tools/benchmark_costume_check.py` for the median
of 21 warm trials on a 1920×1080 chart with one changed channel at one pixel.
Review time includes both PNG decodes and the automated check, excluding
file I/O, process startup and visual findings.
