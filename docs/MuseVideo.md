# Muse Video 2 techniques in Astrally

Use `direct muse-distill` to study an authorized local export. Use
`direct muse-plan` to direct new material on a measured or hand-written clock.
Both run locally. They read no account credentials, send no requests and grant no
artistic approval. Keep reference frames and audio private with the source.

## Direct a sequence

The [two-shot example](../examples/muse-video/direction.json) adapts a workshop
exercise discussed with Muse. A wide shot ends with a red ball dropping off a
bench. The closer view must continue the fall. The bounce lands three frames
after the cut. At 24 fps, that places the thump at frame 123, sample 246000
on a 48 kHz mix. The final twelve frames let the eye settle.

```sh
astrally direct muse-plan examples/muse-video/timing.json examples/muse-video/direction.json work/plan
astrally docs japanimation --director-brief work/plan/close.brief.json
astrally direct review-events work/plan/events.json work/windows
astrally finish render work/plan/edit.json work/render --estimate
```

The example ships with instructions and timing only. The asset names describe
where to bind your own inputs. Inspect `shots.json` for the prompt, reference
order, preceding clip, exact timing, handoffs and request notes.

* Give each shot one visible purpose. Name the subject in the action. Separate
  the camera, light, action and audible details from checks and production notes.
  In a blocking video, specify whether it controls just the camera, the staging
  and timing, or the exact performance. Map each stand-in to one subject.
* Put stable references in the top-level list. Add shot-specific references
  locally. Each has an asset ID, kind and role. Tags are numbered independently
  by kind in attachment order. Keep the same reference for the same design
  across shots. The planner assigns tags. The operator binds the actual files.
* Set `continue_previous` only when the preceding ending should drive the next
  opening. Astrally names the prior shot separately from numbered video inputs.
  Avoid a competing first-frame reference. Give every join a visible or audible
  test in `join_check`, even for independent shots. Inspect both sides for
  direction, motion phase, occlusion, light, identity and level changes.
* Supply `speaker` and `line` together for verbatim dialogue. Use `sound` for
  an audible beat. A prompt with no lines requests no speech. The default
  `music` instruction requests no score so a continuous track can span the edit.
  Override it for an intended musical performance. Listen to the result. Put
  exact sounds in the edit's `audio` array. Text cues alone produce no samples.
* To isolate a failure, change just one beat or one reference role, keep the
  clock and protected details fixed, and compile into a fresh directory.
  Compare the same interval and both joins. Keep other passing takes. Recheck
  any continuation that used a changed ending.

[Meta's prompting guide](https://dev.meta.ai/docs/skills/muse-video-2-guide.md)
discusses these techniques, including shorter blocks for dense action. The
[provider specification](https://dev.meta.ai/docs/muse-video) governs an actual
submission. A Muse request uses whole seconds from 4 to 30. A finished shot may
be much shorter. Keep its exact edit points and provide handles or group shots
deliberately. Astrally never rounds the edit to fit a request. Request notes
are advisory and do not check file contents, rights or provider eligibility.

## Measure a reference

```sh
astrally direct muse-distill clip.mp4 work/estimated --backend lispect
astrally direct muse-distill clip.mp4 work/reviewed --cut 58/24 --cut 90/24
astrally direct review-events work/reviewed/events.json work/reference-windows
```

The manual example replaces **all** estimated cuts with two boundaries. Supply
the actual edit times in seconds from the first picture, or `--single-shot`.
Review the first, middle and last stills in `reference/storyboard*.png` and
play through every proposed join. A flash, exposure step or sudden camera move
can resemble an edit. The default scene threshold is 0.30.

* `reference/analysis.json` preserves the source SHA-256, timestamps, segmentation
  and audio measurements. The edit requires a constant presentation interval
  including the last frame, square pixels and baked rotation. For variable
  timestamps use [reference review](ReferenceVideo.md) before choosing an edit rate.
* `frames.json` gives arithmetic mean RGB and mean absolute channel change on
  FFmpeg's review pictures, up to 960 pixels on the long edge. The first change
  is null. `study.json` separates each entry change from the largest change
  **inside** the shot. These values include light, composition and effects.
  They cannot identify an action, a camera path or the original prompt.
* `events.json` marks cuts, peak changes and quiet boundaries. The first audio
  stream's start timestamp offsets the measured quiet intervals onto the picture
  clock, rounded up to the first display sample. Unknown origins leave quiet
  cues pending. Silence detection uses −40 dB for at least 0.25 seconds.
* Copy `timing.json` into a new project. Write a direction entry for each shot
  ID as in the example. Keep shot starts and exclusive ends in absolute frames
  starting at zero. Beat frames are local, strictly increasing from zero.
  The planner regenerates events from your direction. Reference peaks stay in
  the study so an incidental flash never becomes a required beat.
* Both commands produce a [finish edit](Finishing.md) for independent shot
  plates. Each shot starts at `plates/SHOT/frame-000000.png` beside `edit.json`.
  Supply same-size plates and 48 kHz PCM stems, then render without `--estimate`
  into a new take. Audio spans are absolute frames. A study imports no source
  pictures or sound into the edit. Preserve board, source matching and
  [cel checks](StandRigCels.md) for film work. Use the guarded workflow for
  Japanimation cels. See [motion repair](MuseMotionRepair.md) for hair and lips.

## Check speed and correctness

```sh
lispect verify src/astrally/direct/muse_rgb.lisp
python tools/benchmark_muse_rgb.py clip.mp4
python -m pytest -q tests/test_muse_rgb_parity.py tests/test_muse_video.py tests/test_reference_video.py
```

The default `auto` uses Lispect, Z3 and Clang when the verified build loads.
Use `--backend lispect` to require it or `--backend numpy` for the fallback.
Lispect checks the channel distance for byte inputs. C sums the values for
bounded review pictures. The benchmark alternates both implementations on
identical decoded bytes and stops at any mismatch. Its ratio covers the scan
alone. Decoding, audio, stills and report writing also affect total runtime.
