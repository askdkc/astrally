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

MCP: `astrally_output_check(image, spec, review?)` uses the same evaluation
with project-relative paths. It never stages or sends files.

Video: this check intentionally rejects multi-frame files. A passed still
never clears an encoded shot; use per-frame/cut review and separate approval.
