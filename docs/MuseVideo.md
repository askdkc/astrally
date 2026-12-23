# Muse Video 2 techniques in Astrally

Use `direct muse-distill` to study an authorized local export. Use
`direct muse-plan` to direct new material on a measured or hand-written clock.
Both run locally. They read no account credentials, send no requests and grant no
artistic approval. Keep reference frames and audio private with the source.

## Direct a sequence

For candid footage, start with the [shot and playback guide](CandidFootage.md).
The [bicycle bell example](../examples/muse-video/candid/direction.json)
separates the action, camera response, sound and identity checks on one clock.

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

## Character voices and background music

[Meta's audio guide, sections 4 and 8](https://dev.meta.ai/docs/skills/muse-video-2-guide.md)
and the [Muse Video 2 API](https://dev.meta.ai/docs/muse-video#voice) describe three
ways to direct sound. They document controls and failure modes. The internal
speech and music models, training data, stems and original generation prompts
cannot be inferred from a finished mix.

| Goal | What to supply | What to check |
| --- | --- | --- |
| Generate a performance with the picture | Identify the speaker, write each exact line once and give its delivery, reaction and audible environment. For a musical shot, describe the instrumentation, pulse, entrance, change and ending. | Listen for omissions, repeated words, extra voices, accidental music and the wrong mouth moving. |
| Keep a character's voice | Use an authorized, clean solo recording, ideally around 10–12 seconds. Bind its audio tag beside that character's words. Reuse it on later speaking shots. Avoid competing timbre descriptions. | Check identity and acting independently from words and sync. Separate similar speakers into individual takes if they blend. At a speaker change, mute the previous input's audio on a copy if it leaks into the extension. |
| Animate to an existing performance | Supply one authorized soundtrack for a new clip or edit. Use timed words to identify speakers. End with the provider's exact copy instruction. Restore the original recording during finishing. | Check the file, duration, first audible sample and lip closures against the original. The API rejects an audio-copy instruction on a continuation. |

### A repeatable production sequence

1. Decide what changes emotionally at each beat. Mark the first and last
   picture, speaker, line, breath, gesture, contact, music entry and intentional
   silence on one clock. Use the approved character, costume and location
   references. Preserve board GO, world staging and the
   [character animation workflow](JAPANIMATION-WORKFLOW.md).
2. Audition the dialogue before locking mouth keys. Separate an off-screen
   line from the picture request and put it back in post. For singing, rehearse
   and record the actual performance to the score. A spoken scratch reading
   cannot establish sung vowels or note lengths.
3. Compile the shots. Review the attachment list and the previous clip at
   every join. Keep one visual action per shot. For a continuous score, request
   music-free clips, listen for stray music and keep dialogue, ambience,
   effects and music editable separately. An already mixed clip may require
   a new clean dialogue or effects take.
4. Stage the approved action and camera. Check dry speech against faces and
   the contact stem against the world events before restoring music. Use
   [mouth tracking](MuseMotionRepair.md) with editor-marked vowel openings
   and closures. Never drive a mouth with the mixed soundtrack's amplitude.
5. Score the joined timeline. Pick a recurring phrase, change its register
   or harmony with the story, make space for speech and let a held note cross
   a cut. At a planned silence, end the reverb tail too. Replace one line or
   one music cue in a fresh take, check adjacent cuts and replay the whole
   decoded edit with sound. Review and final approval remain separate.

### Run a local sound rehearsal

The [workshop sound example](../examples/muse-video/sound.json) uses the same
ten-second picture clock as the ball exercise. Nao warns Ren, Ren answers,
then Nao comments from off screen. One chord carries over the edit, the impact
lands at frame 123, and the score drops out before the last line. The example
contains original words and notes. Reference filenames are placeholders.
No voice reference or source movie is sampled for the rehearsal.

```sh
astrally direct muse-plan examples/muse-video/timing.json examples/muse-video/sound.json work/script
astrally finish voice-preview work/script/dialogue.json work/voices \
  --engine /path/to/chibi-tts --model /path/to/chibi-tts-small \
  --yomi /path/to/chibi-yomi-base --yomi-words /path/to/words.tsv
astrally direct muse-plan examples/muse-video/timing.json examples/muse-video/sound.json work/listen \
  --voice-take work/voices
```

For the [Japanese speech engine](VoicePreview.md), use the same local models
for each audition. All speakers need a `chibi` selection for `dialogue.json`.
The rehearsal checks the script digest, take status and individual WAV hashes.
An overrun needs a new line or window. The planner never shortens speech.

Alternatively run the following on macOS with FFmpeg. Match the `say` names to
the installed list from `say -v '?'`. A score without lines needs only Python
and Astrally. Omitting both flags leaves the plan silent.

```sh
astrally direct muse-plan examples/muse-video/timing.json examples/muse-video/sound.json work/mac --preview-sound
```

* The optional `voices` table is keyed by the exact speaker name. Once present
  it must cover every speaking character. `reference` names an authorized asset
  for the generator. The planner numbers these references after the ordinary
  attachments, once per on-screen speaker in order of first use. The local
  `chibi` and `say` settings select stock voices independently.
* A beat's `frame` and optional exclusive `line_end` are local to the shot.
  The next beat or shot end supplies the default end. Lines may span action
  beats. Keep them within the shot and avoid overlapping speech in this
  rehearsal. `delivery` directs acting in the prompt. `offscreen: true` keeps
  the words and timing in the handoff and removes them from the prompt.
* For exact soundtrack direction, set `copy_audio` on a shot to the asset
  name of one ordinary Audio or Video reference with sound. It replaces the
  music request and automatic voice references in that prompt. Check that
  the file contains all intended sound. This field neither imports nor
  replaces a local stem. Keep `continue_previous` false on this shot.
* `music` directs the generator. The local `score` is an array of notes with
  absolute start and exclusive end frames, MIDI pitch, linear gain and
  instrument. The rehearsal synthesizes `keys` and `pad` on the music stem.
  It lowers them to 35% over each dialogue window, with a 100 ms lead-in
  and 250 ms release. `impact` goes to the effects stem at full cue gain.
  Leave gaps for rests. Text alone never creates a local sound effect.
* During a sound rehearsal existing `audio` WAV paths resolve beside the
  direction file for both edits. Supply complete 48 kHz PCM. Plan-only
  edits retain the original paths relative to the edit. To finish, use
  approved recordings and score stems in `audio` and check levels again.

Inspect `sound.json` for absolute dialogue windows. Listen to the separate
stems and `preview/mix.wav`. The 48 kHz, 24-bit stereo files use centered
mono for synthesized sources. `preview/report.json` includes the mix peak,
sample offsets, file hashes and the first through last dry speech samples
reaching −40 dBFS as half-open ranges. A null range means no crossing.
Use these as listening cues only. Check consonants and lip positions by ear
and eye. The scratch edit is limited to ten minutes. With your plates in
place, use `astrally finish render work/listen/preview-edit.json work/proxy --proxy`.
The separate `edit.json` excludes generated scratch tracks.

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
