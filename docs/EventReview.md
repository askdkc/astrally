# Review a source change in the final edit

Start with [the SkyChime example](../examples/skychime-events.json). It contains the
28 cut spans and the detailed C10 time map. The source plates and final film
are separate inputs.

```sh
astrally direct review-events examples/skychime-events.json review/plan
astrally direct review-events examples/skychime-events.json review/take-01 \
  --frames final60 --compare final120 --sources source-plates --stills references
```

Open the new directory's `index.html`. The first command plans windows without
counting them as inspected. The second reads only the union of those windows.
Each media option is independent except that comparison and source playback
require `--frames`. All ranges are zero-based and end-exclusive.

For the automated full-frame pass, add `--scan-all` with `--frames` and a new
output directory. The same frame reader checks the entire edit, including
outside the event windows, and `--compare` checks the complete second clock
when provided. The output retains only event-window PNGs and source images
for the visual player. `planned` is event coverage; `inspected` is actual
automated coverage, not evidence that a person watched every frame. The
separate `source_samples` count is still event-window coverage. Cuts still
reset pulse history. This detects frame/read, cadence and reference-clock
problems; it does not determine body anatomy, parallax fidelity, occlusion
correctness, or artistic acceptance. The same option in
`astrally_review_events` is `scan_all: true`.


* Use `frame-NNNNNN.png` with six absolute digits, 8-bit RGB or RGBA. For
  `--sources`, put each sequence under its source ID. The viewer pairs the
  exposed original with the final picture. It offers nominal 1× and ¼× playback,
  a scrubber and consecutive frames. Browser cadence depends on decoding and
  display speed. The preview has no audio.
* The optional `--stills` folder contains `frame-NNNNNN.jpg` reference sheets
  named for the event's primary frame. These contribute zero inspected frames.
* Supply an independent sequence for `--compare`. The command returns 1 on a
  shared-time RGBA mismatch and keeps the evidence. It also measures adjacent
  changes, luma pulses and repeats at **each** rate, including intermediate
  frames. Pulse history resets at intentional edits and sampling gaps.
  Holds and identical shared samples are observations. Review motion and
  appearance separately. For a fixed pulse limit on uncut footage, use
  `direct check-vfx`.
* `report.json` records the midpoint baseline, merged plan, gaps, inspected
  intervals, exact sample times, SHA-256 pins and pending reviews. A missing
  or changed required input stops publication. Unmapped shots can still be
  inspected on the edit clock. The report identifies them when reading frames.

## Record the exposure and edit clocks

Use integer edit ticks, an integer or rational-string `fps`, and optionally
`compare_fps` at an integer multiple of that rate. Shots in order must
cover one contiguous edit. Each segment runs from the previous boundary
through the tick before `until`. The default join is an intentional edit.
Use `"join":"continuous"` at a speed change on the same camera and source.
For a hold, set `stop` equal to `first`. For forward playback the displayed
source index is the floor of the linear interpolation from `first` to `stop`.
Split a nonlinear retime at each slope change. Reverse playback is unsupported.

```json
{
  "ticks_per_second": 240, "fps": 60, "compare_fps": 120,
  "shots": [{
    "id": "orbit", "start": 6640, "end": 6800,
    "segments": [
      {"source": "turn", "camera": "arc", "first": 65, "stop": 100, "until": 6800}
    ]
  }],
  "exposures": [
    {"source": "turn", "frame": 65, "character": "lead", "part": "head", "cel": "rear"},
    {"source": "turn", "frame": 76, "character": "lead", "part": "head", "cel": "profile"}
  ],
  "cues": [
    {"tick": 6796, "kind": "flash", "effect": "scene", "note": "Inspect the face"}
  ]
}
```

For an existing `direct motion` or `direct sakuga` take, replace that
source's manual exposures with a pinned report, for example
`"takes":{"turn":{"report":"turn/report.json","sha256":"…"}}`.
Use the full 64-digit digest. The take's frame numbers are the source indices.
The tool extracts per-bone cel or drawing IDs into `exposures.json` and verifies
sampled source PNGs against the native report when `--sources` is supplied.

For a custom renderer, record increasing source-frame keys for each
character and part. Use a null cel for disappearance, followed by the
returning cel on reentry. Edit cues accept `contact`, `reentry`, `speed`,
`flash`, `title`, `subtitle`, `hold`, `edit`, `costume`, `motion`, `sound`,
`takeoff` or `landing`. Add `character`, `part`, `until` and an effect origin
of `scene`, `lens` or `transition` as needed.

The primary event sample is the first display time on or after the event.
The planner keeps each shot midpoint and adds the event plus 0.2 seconds on
either side, rounded up to whole samples. The second clock uses the same
time interval, clipped at the edit bounds. Its first event sample can precede
the first shared sample. Check `displayed` on the primary clock and
`compare_display.displayed` on the second clock for skipped exposures.
In `report.json`, `compare_samples` includes the expected cut, camera, source
frame and exposure IDs when mapped. This is timeline evidence, not pixel-level
proof of which cel the renderer drew. Shared-time RGBA parity does not check
the identity of a cel that only appears between the shared samples.

In C10, source 76 lands at tick 46832/7 and first appears at frame 1673.
Both characters receive review entries. The red and blue inserts start at
1538 and 1615. The 60 fps plan covers 1,469 of 3,600 frames, including the
672 original midpoint samples. The other 2,131 frames remain outside the plan.

## Verify the edit against its source

Run the check on the original event plan. It uses the same input schema as
`direct review-events`. A World JSON file is outside this command's scope.

```sh
astrally verify examples/skychime-events.json
astrally --json verify examples/skychime-events.json \
  --review review/plan/report.json --out review/checked-01 \
  --lispect ../lispect/target/selfhost/lispect
astrally verify examples/skychime-events.json --trace review/checked-01/trace.jsonl
```

The first command checks every sample from the timeline compiler. An independent
interpreter walks the original spans in order and advances one cursor per
character part. It computes each source index from the two endpoint weights
using integers. It never calls `Timeline.locate` for the expected value.
For pinned native takes it reads the frame rows separately from the compiler's
exposure extraction. It checks the sample clocks, cuts, mapped cameras and
sources, retimes, holds, cel IDs, event times, display flags and review windows.
Repeated cels retain the first frame of the run. Cues include the scheduled
display frame of each sound. A skipped exposure can be a correct consequence
of sampling. Check the `displayed` fields when deciding whether to change the edit.

* `--review` checks the saved plan digest, clock headers, events, coverage and
  every recorded timeline row in a `direct review-events` report. With
  `scan_all: true`, each supplied clock must include every frame, including
  gaps between the independently checked event windows. A plan-only
  report contributes zero saved samples. The `review_samples` counts stay
  separate from the full clock counts. Pixel statistics and files are outside
  this check.
* `--trace` additionally requires a complete JSONL log, one object per absolute
  frame in order, primary rate first and then the comparison rate. Each row
  contains `fps`, `frame`, `seconds` and `cut`. Mapped rows also carry `source`,
  `camera`, `source_frame`, `source_frames_per_tick` and `cels`. Use reduced
  fraction strings for rates and times. Each cel has `character`, `part`,
  `cel` and `since`. See the generated trace for exact field types. A renderer
  can record this format at selection time. Replaying the compiler's own trace
  checks the saved decisions only.
* `--out` publishes `trace.jsonl`, `timeline.lisp` and `report.json` in a new
  directory after all requested checks succeed. The report pins the inputs
  and generated files by SHA-256. No existing directory is replaced.
* `--lispect` uses the [bundled Lispect runtime](LispectRuntime.md) or an explicit executable as above,
  with Z3 on PATH. It proves interval membership, source bounds, the retime
  floor equation, exposure thresholds and cue rounding over bounded integer
  frames. Missing tools, timeouts and incomplete proofs fail the command.
  Omitting the option leaves `proof.status` at `not_run`. To replay a proof
  use `lispect --json verify review/checked-01/timeline.lisp`.

For SkyChime the two clocks cover 3,600 and 7,200 frames. Only C10 maps
sources, with 200 and 400 frames respectively. Both characters switch at
1673 and 3346. A mismatch exits with status 1. With `--json` the first
differing sample identifies the origin, property, shot, rate, frame,
expected value and observation.

The symbolic proof covers the emitted integer formulas. The exhaustive check
connects the accepted plan to the compiler output for this edit. The schema,
input pins, checker, Lispect and Z3 remain trusted. These checks leave
rendered pixels, decoded sound, artistic review and approval open.

Run the mutation tests with the local Lispect executable to include the
deliberately early C10 theorem and its witness at frame 1672.

```sh
LISPECT=../lispect/target/selfhost/lispect python -m pytest -q tests/test_timeline_verify.py
```

### Lispect proof batching and coverage

Clock claims with the same input range share one conjunction in blocks of
up to 64. A mapped span checks membership on the whole clock and guards the
source calculation with that span's half-open interval. The floor result
must lie between the two endpoint-weight bounds. The verifier rejects
clock and retime products that could wrap signed 64-bit arithmetic.

When the segment starts exactly on a display sample and each source frame
lasts a positive integer number of display samples, the verifier can quantify
over every interior source index `k`. The proof checks the alignment and
stride equations, the original endpoint bounds and the threshold
`n >= start_sample + (k - first) * stride`. Holds and other retimes retain
their applicable floor and authored threshold checks. Cue end ticks are
checked alongside start ticks. Every display sample is still compared
against the independent interpreter.

With `--lispect`, `proof.exposure_boundaries` counts distinct interior source
indices per mapped segment per clock. `authored` counts the exposure keys
after collapsing repeats and `covered` counts the positions covered by the
proof. A 1,800-frame one-to-one segment with one interior change can cover
1,799 possible changes. This measures a timing property. It says nothing
about the appearance of an unrendered cel. The number of Lispect theorems
can decrease while the set of proven positions grows.

To benchmark a trusted pre-change checkout, provide its Python source
directory and the same Lispect executable for both versions.

```sh
python tools/benchmark_event_proof.py /path/to/old/src/astrally/direct \
  ../lispect/target/selfhost/lispect --rounds 3 --frames 1800
```

The benchmark first checks the saved trace digest, clock summaries and
event rows for equality. It then alternates the old and new Python
`verify()` calls, including JSON input, full sampling, proof generation
and fresh Lispect/Z3 runs. It reports raw times and the ratio of medians.
Python startup, evidence export and rendering are outside the timing.
The synthetic case changes drawings every frame at 60 fps. Use the
separate SkyChime result for an edit with mixed retimes.

## Check projected movement and protected areas

A separate `direct cut-report --checks checks.json --out review/blocking`
can inspect a pinned `direct world` report before rendering. Provide the same
clock and replace the digest below. Remove optional sections when those
inputs are unavailable.

```json
{
  "cut": "flight", "fps": 60, "start": 0, "endExclusive": 100,
  "blocking": {
    "report": "world/report.json", "sha256": "…",
    "tracks": {
      "head": {"direction": "right", "min_scale": 1.1,
        "views": {"front": {"yaw": 0, "pitch": 0, "radius": 25},
                  "profile": {"yaw": 90, "pitch": 0, "radius": 25}}},
      "bell": {"direction": "left", "tolerance_px": 1}
    },
    "near_to_far": ["head", "bell"],
    "most_to_least_travel": ["head", "bell"],
    "pairs": {
      "shoulders": {"root": "left", "tip": "right", "reference_m": 0.4, "tolerance_m": 0.01},
      "hair": {"root": "root", "tip": "tip", "min_motion_m": 0.003}
    }
  },
  "occlusion": {
    "eyes": {"protected": "eyes", "foreground": "glare", "kind": "lens", "threshold": 12}
  }
}
```

Track and pair endpoints are world node IDs. Specify available art as
angular cones in the node's local coordinates, with forward +Z, positive
yaw toward +X and pitch toward +Y, in degrees. Missing angles, offscreen
origins and depth order are measured per frame. Direction and travel use
net horizontal displacement. Magnification uses focal length divided by
depth at the endpoints. Pair lengths in metres, projected pixel lengths
and total tip travel in the root's local space are separate measurements.
These checks use the supplied view inventory and node transforms. They
cannot verify drawn silhouettes or infer newly exposed details.

For occlusion, supply two registered 8-bit grayscale PNG directories for
every frame in the cut. Both masks use values above the threshold.
Choose `scene`, `lens`, `transition`, `costume` or `character`. The report
lists intersections with pixels, fraction of protected area and bounding
box. Empty protected masks are listed separately. Confirm visibility and
artistic intent in the composite.
