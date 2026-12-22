# Create music with Mirli (Soundbox)

Use this workflow to audition a song or instrumental before the first
[movie plan](MovieWorkflow.md). Astrally keeps the edit clock and the take
files. [Mirli](https://github.com/mirli-ai/soundbox) runs separately and
manages its local models. Existing scores and movie projects work without it.

## Plan a cue offline

Save a copy of [harbor.music.json](../examples/harbor.music.json) as
`cue.json`. For an installed CLI, the same example is below.

```json
{
  "version": "astrally.music/1",
  "model": "audiocpp-ace-step",
  "prompt": "Instrumental chamber score, 90 BPM, felt piano playing a flowing three-note motif, a warm bowed cello answers in a lower register. Intimate live performance, gentle sustained harmony, no vocals.",
  "seed": 174,
  "frames": 192,
  "fps": 24,
  "rate": 48000,
  "extra_seconds": 8,
  "fade_in_frames": 1,
  "fade_out_frames": 24
}
```

```sh
astrally music plan cue.json
```

Use the full cut length for `frames` and match the project’s integer `fps`
and sample `rate` (default 48000 Hz). The end must land on a whole sample.
This example asks Mirli for sixteen seconds and takes the first eight seconds
(384000 stereo sample frames). The optional `extra_seconds` defaults to zero.
It gives the model room to finish if Mirli trims silence. The example fades
in over one frame and out over the final second. Both fades default to zero
and affect only the edit copy. Listen for a cut-off release at the edit point.
A prompt about tempo or a hit point is a musical
direction. Measure actual beats before entering sample markers in the movie.

For a song, add a `lyrics` string with your own words and line breaks encoded
as `\n`. Choose a model supporting lyrics. Use a different integer `seed`
(0 through 2147483647) for each variation. Keep the original audio because a
later model or runtime can change the result for the same seed.

## Render and compare

1. Open the separately installed [Mirli desktop app](https://mirli.app/download/).
   Some releases appear as Soundbox. Run `astrally music status` to see local
   music models, installation state, license details and duration limits.
2. In Mirli’s Models page review the terms and install the model and audio.cpp
   runtime. Astrally never installs weights or selects a hosted endpoint.
   Install FFmpeg on the shell path for the PCM conversion.
3. Run the render from the project directory, choosing a fresh take path.

```sh
astrally music render cue.json -o music/take-01
```

Only `status` and `render` contact Mirli, at `127.0.0.1:17494`. If you configured
authentication, supply `MIRLI_API_TOKEN` in the environment. The prompt and
lyrics are saved in both the take and Mirli’s local library. The
[render API](https://github.com/mirli-ai/soundbox/blob/v0.10.0/docs/API-GENERATE.md)
returns one WAV per request. Leave Mirli running until the command finishes.

| File | Purpose |
| --- | --- |
| `cue.json` | Editable settings to copy for the next variation |
| `source.wav` | Unchanged Mirli audio, including any extra tail |
| `music.wav` | Stereo PCM16 at the requested rate and exact duration |
| `take.json` | Generation settings, job and sound IDs, license metadata, WAV hashes, sample peak and pending review |

If a take is short or silent, Astrally records the error and source details
in `failure.json` and leaves the take out of the edit. Inspect the saved source,
increase the extra time within the model limit or change the prompt, and use
a new directory. No silence is appended. Listen to the entrance, dialogue
balance, transitions and ending in context. Compare takes before selecting one.

For a music-only cut, use the selected file as `master` in a new movie JSON,
for example `"master": "music/take-01/music.wav"`. For a mix, export the
finished full-length mix as the master and reference the music in `stems`.
The first successful movie plan locks the master. This command never updates
a project, switches a locked master or approves a take.

For agents, `astrally_guide` with name `music` returns this guide.
`astrally_check` validates the cue offline. Use the CLI for generation.
