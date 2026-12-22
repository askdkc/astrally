# Face reconstruction and avatar studies

## Open the bundled female-12 sample

```sh
astrally face-actor --sample female-12 -o output/uniform-study
```

Open `output/uniform-study/viewer.html` and drag to orbit. The template includes
the fitted 157,674-point Gaussian model, ten cameras, separate garment parts,
51 facial controls and the eyelid correction. Add `--audio line.wav` when
copying it to a new directory to generate speech cues. Use
`astrally face-actor output/uniform-study --live` for Live Link Face.

MCP clients can discover the sample with `astrally_face_inventory` and call
`astrally_face_sample` with `sample="female-12"` and a new relative `out`
directory. This reopens the saved candidate and verifies its original Humanoit
fit evidence with Lispect. It needs the MCP and OpenCV dependencies and
Lispect with Z3. No inference checkpoint or Humanoit checkout is needed to
copy it. The original screenshots and speech recording are excluded.

The study adapts the director-supplied references from
[@koukiwf's FaceAvatar demonstration](https://x.com/koukiwf/status/2134687991570567173)
using [LAM-20K](https://huggingface.co/3DAIGC/LAM-20K), the Mint bob and
Dan Ulrich's female base mesh. It remains a diagnostic candidate.

## Make a speaking Gaussian head from one portrait

### Required order

The `face-actor` CLI starts a private Astrally MCP stdio session. It checks
the server identity, sends a ping and checks the tool list. The server pings
the initialized client before inspecting the pinned character, body and hair
libraries. Lispect verifies the measured inventory counts. A failed connection,
missing tool, missing asset or rejected proof stops the build.

Use Node 22.12 or newer, Lispect and Z3 on PATH. Set
`ASTRALLY_HUMANOIT_HOME` to a local checkout of
[Humanoit at 7c9c898](https://github.com/azakhary/humanoit/tree/7c9c8984a696cb7cc65d9bc0a5bf421b79cc6da4)
with Three.js 0.181.2 available to its modules. The CLI also accepts
`--humanoit PATH`. For a persistent MCP server, set `ASTRALLY_ACTOR_MODELS`
to the local model folder as well. Call `astrally_face_inventory` followed
by `astrally_face_actor` with project-relative source, out and optional audio
paths, a profile and a device. Both tools check the client connection.

Astrally runs the pinned Humanoit character morph, anatomical mask,
scalp radius and wig placement modules locally before neural inference.
It saves the fit in `humanoit-fit.npz`. This uses the upstream geometry
code with Astrally assets. The separate Humanoit editor, Companion, private
Petite assets and hand-rig import command are outside this path.

For the female bob, select `--profile female-bob`. This fits the CC0
Mint Bob Haircut mesh and Dan Ulrich's realistic female anatomy from
`gym-fitness-ladies`. The portrait supplies the face and bangs. The
template supplies the nape, side locks and bust support. The white collar
and navy vest are specific to this profile. The original `portrait` profile
uses the network and FLAME head surface. Do not substitute that profile
for a requested haircut. The extra meshes are derived with
`tools/export_face_templates.py` from verified copies. Keep both source
hashes and the geometry hashes in `face/gate.py` together when updating.

The server reopens the fitted cloud, compares the named rows with the
templates and measures the effect of omitting the hair and body separately.
Lispect rejects a missing contribution. The program and measurements are
in `mcp-lispect.json`. These checks establish the stated numerical
conditions. Likeness, gaze and the quality of the hair still need visual review.
Live playback checks these receipts and the model, rig and viewer hashes.

The default `--device metal` uses MLX for prediction, CPU projection and
depth-ordered tile lists, then a native 8×8 Metal compositing kernel for
generated views. `--device cpu` selects reference compositing. The neural
model still needs Apple silicon. Interactive playback uses WebGL 2.

### Portrait and controls

The `face-actor` command runs the [LAM-20K network](https://github.com/aigc3d/LAM)
locally on Apple silicon using MLX. Choose one well-lit front-facing neutral
portrait with open eyes, closed lips and a complete hair contour. A transparent
background is supported. The output contains a working interactive viewer,
a rig, a neutral PLY and ten generated camera views.

This is single-image inference. The network predicts a canonical Gaussian cloud.
The program renders new views of the same 3D cloud. Regions the camera cannot
see are inferred. In particular, the posterior surface is an approximation
using the head template and appearance estimates propagated from the front.
The back, hair, ears, sharp profiles and shoulder boundaries can be inaccurate.
Do not use these images as additional observed photographs for evaluation or
as independent evidence of a person's likeness.

### Build

Install the project with the `face-actor` optional dependencies on an Apple
silicon Mac with Metal and a C++17 compiler. Supply the following four files
in one local model directory. The command never downloads models or uploads
portraits. Use the source links for terms and attribution.

| File | Source |
| --- | --- |
| model.safetensors | [3DAIGC/LAM-20K](https://huggingface.co/3DAIGC/LAM-20K/tree/f489b1a8cc06ad48e9833c0324f3f4708c38dbd5) |
| human.tar | [LAM_human_model.tar](https://huggingface.co/3DAIGC/LAM-assets/tree/main), saved under the shorter name |
| yunet.onnx | [OpenCV YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), face_detection_yunet_2023mar.onnx |
| segment.onnx | [OpenCV PP-HumanSeg](https://github.com/opencv/opencv_zoo/tree/main/models/human_segmentation_pphumanseg), human_segmentation_pphumanseg_2023mar.onnx |

Checksums of the files tested, in the same order, use SHA-256.

```text
f527e6e78fd9743aad95cb15b221b864d8b6d356c1d174c0ffad5d74b9a95925
f8a1e10301937ac9d6169bf46d1bb9a1e73725a31e380f67d5fca3f12f92ef24
8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4
552d8a984054e59b5d773d24b9b12022b22046ceb2bbc4c9aaeaceb36a9ddf24
```

```sh
.venv/bin/astrally --json face-actor portrait.png --models /path/to/models \
  --humanoit /path/to/humanoit --profile female-bob --device metal \
  --audio speech.wav --credit 'Source credit' -o output/actor-01
```

Open `viewer.html` in a WebGL 2 browser and choose **Play voice**. Use the
slider to seek through the detected phones. Try **Blink**, **Smile**, an
individual control and **Rest**. Choose a generated camera or drag to orbit.
The viewer contains the model, facial controls and any supplied speech.
Share it only with permission to share those inputs.

The optional WAV can contain up to two minutes of mono or stereo signed
16-bit PCM at 8–96 kHz, up to 48 MB. PocketSphinx estimates phone intervals
using the English acoustic model. These drive overlapping jaw, lip, rounding,
stretch and closure weights on the browser audio clock. Recognition errors
are possible. Other languages are approximate. This mode handles a recorded
line and does not listen to the microphone.

### Live Link Face

```sh
.venv/bin/astrally face-actor output/actor-01 --live \
  --bind 192.168.1.10 --port 11111 --http-port 8765
```

Replace the example IP with the Mac's interface on a trusted LAN. Leave
`--bind` unset for a loopback-only test. In Live Link Face use the ARKit
streaming mode, add the Mac address and matching UDP port as a target, and
start streaming. Open the printed loopback URL on the Mac and choose
**Connect Live Link Face**. Opening the standalone file supports offline
controls only. Use `--subject NAME` to filter a stream. Stop with Ctrl-C.

The listener accepts the [v6 binary layout](https://github.com/JimWest/PyLiveLinkFace)
with 61 big-endian float values. The browser receives the latest sample via
a local event stream. It poses 51 nonzero ARKit targets and three head angles.
The upstream tongueOut displacement is zero. Gaze uses the eyeLook channels.
The six additional raw eye angles are unused. The rig applies weighted
translations and local rotation derivatives to Gaussian centers, covariance
frames and directional color. The neck attenuates head rotations. Local
playback and streaming are mutually exclusive. The viewer returns to rest
after approximately 400 ms without fresh data. Physical-device calibration,
axis conventions and latency require a check with the target phone.

### Inspect the files

- `prediction.npy` holds the network's 20,018 rows of position, color,
  opacity logit, scale and WXYZ rotation.
- `gaussians.npy` is the bind cloud, including inferred support samples.
  `neutral.ply` exports that neutral pose. The PLY alone has no animation.
- `rig.json` contains sparse pose targets and the optional audio with timings.
  Each little-endian record contains a uint16 point index and six signed
  int16 values multiplied by the channel scales for XYZ motion and angular
  change. Rest restores the untouched bind cloud.
- `generated/` and `cameras.json` contain ten derived PNGs and their cameras.
  `input.png` is the aligned image. `report.json` records the input hash,
  processing times, peak MLX allocation, active controls and checkpoint hash.

Compare captures at fixed camera poses. A direct network prediction and a
multi-camera optimization have different inputs and costs. Compare runtimes
only for the same work. Run the protocol, timing and projection tests with
`.venv/bin/python -m pytest tests/test_face_actor.py`.

## Refine the bob and uniform from registered references

Use the MCP tool `astrally_face_refine` with an original `female-bob` actor,
a reference folder, a new output folder and a step count. The reference
folder contains `cameras.json` and the original PNG files. The client must
initialize and answer a ping. The server checks the actor hashes, runs the
Humanoit fit and replays the pinned template construction before optimization.
It requires Metal. Keep the original actor intact for future revisions.

The reference manifest has six fit crops named `front`, `left`, `right`,
`left34`, `right34` and `back34`. Use `close` and `speaking` for review on
separate source images. Each entry records the source filename and SHA-256,
crop bounds, a foreground outline in original pixels, estimated yaw, pitch
and roll in degrees, principal point, scale in pixels per metre, a torso
registration, black level, exposure, blink weight and role. The two small
insets in this study have an estimated tint correction. The camera and
costume parameters are specific to the supplied reference set. They are
estimates, especially on partly occluded areas.

The shirt, vest, collar, shoulder tabs, buttons, pocket, neck, ear and
additional hair guides have separate point ranges in `parts.json`. The
Metal compositor also computes loss derivatives for a constrained fit.
The native code propagates them to the 3D Gaussian parameters. The rig's
existing control indices remain fixed. Geometry and appearance changes
are bounded so the optimizer cannot freely move points to match one angle.

Review `before/`, `seed/` and `step-N/` with the same calibration. Each
comparison contains the registered target, rendered prediction and four-times
absolute RGB residual. `scores.json` includes normalized RGB mean absolute
error on black and silhouette intersection over union. The Lispect check
requires lower RGB error on every fit crop and visible contributions from
the fitted assemblies. Review crops, silhouette quality, animation continuity
and approval remain separate. Open `viewer.html` for the interactive result.
The neutral PLY carries no motion. Keep the whole output folder for live use.

## Train a multi-view 3D Gaussian head

Use `astrally face-train` with overlapping photographs of the same static
subject in the same expression. Include both cheeks, ears, hairline, neck and
rear coverage. Keep the lighting and exposure fixed. Set aside cameras before
training. Their images stay out of stereo, seed selection, density control and
optimization. The trainer has no single-image fallback.

Use Python 3.10 or later, a C++17 compiler and OpenCV. The optional
`face-train` extra includes OpenCV and PyCOLMAP. A calibrated run only uses
OpenCV and the base dependencies. The renderer and optimizer run on the CPU
without CUDA or a model download.

### Calibrated capture

Supply one PNG per view in `capture/color_image`. Use matching file stems
composed of letters, digits, underscores and hyphens. For example, pair
`color_image/front.png` with `cameras_json/front.json`. Use this structure
for each camera, substituting its own calibration.

```json
{
  "K": [[950, 0, 255.5], [0, 950, 255.5], [0, 0, 1]],
  "world2cam": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0.82]],
  "image_size_x": 512,
  "image_size_y": 512
}
```

The undistorted camera looks down positive Z with X right and Y down.
The first pixel center is (0, 0). The world-to-camera transform can be 3×4
or homogeneous 4×4. Supply calibration for the actual image dimensions.
Use the same world units for every camera. A rig with converging axes is
required. The median distance to the intersection of the training camera
axes defines one normalized unit. The stereo sweep searches ±0.22 units
along each camera's optical axis around the estimated target.

Use PNG alpha or matched grayscale `foreground_mask/NAME.png` files to
isolate the subject. White means foreground. In optional
`occlusion_mask/NAME.png` files, white means the camera cannot observe that
area, for example behind a headrest. The mask excludes those samples from
training and silhouette carving. Evaluation still compares complete frames.
Keep obstructions out of the evaluation views where possible.

```sh
.venv/bin/astrally --json face-train capture -o output/head-01 \
  --holdout front right45 profile --width 384 --steps 1900 --planes 176 \
  --points 16000 --hull-points 8000 --max-points 44000
```

Use a fresh output directory. The holdout names omit the extension. At least
three other cameras must supply consistent stereo observations. In practice,
collect many more. Start with 20–40 views, small angular steps and enough
texture for matching. Each view needs at least two overlapping neighbors for
its own depth map. `--hull-points` adds samples from the intersection of
training silhouettes, useful for poorly textured areas. This needs at least
three masks. It cannot replace stereo. Inspect hair and occluded surfaces
where silhouette geometry can overestimate volume.

### Recover cameras from photographs

For undistorted images from a moving camera with a single fixed focal length,
one resolution and a centered principal point, add `--sfm` instead of providing
calibration JSON. Keep the subject still. Mask the background if any part of
the setup moves independently.

```sh
.venv/bin/astrally face-train capture -o output/head-02 --holdout front --sfm
```

PyCOLMAP extracts SIFT features and finds image matches. Incremental mapping
and bundle adjustment use training cameras only. Held-out poses use PnP with
RANSAC against the frozen tracks. Held-out pixels therefore participate in
camera localization in this mode. Check `calibration/sfm.json` for the track
count, reprojection error and test inliers. An unregistered camera blocks the
run. Use measured intrinsics and extrinsics with a multi-camera rig.

### Inspect the result

- Open `viewer.html` locally in a WebGL 2 browser. It contains the trained
  parameters and calibrated cameras. Drag to orbit or select a held-out view.
- `model.ply` contains the splats in Graphdeco field order with degree-one
  spherical harmonics, log scales, opacity logits and WXYZ rotations.
  `gaussians.npy` is the native float32 checkpoint. The 25 columns are XYZ,
  a row-major 3×3 covariance factor B, opacity logit, RGB and three direction
  coefficients per color channel. The 3D covariance is B times its transpose.
- `cameras.json` records input hashes, calibration, normalization and splits.
  `support.json` counts depth-consistent samples by training camera before
  subsampling. Zero indicates no direct stereo support from that camera.
  `stereo.npy` and optional `hull.npy` retain XYZ and color seeds separately.
- `training.jsonl` records optimization blocks. The loss includes a smooth
  absolute residual and squared error on premultiplied RGB and alpha.
  Resolution changes during training. Compare the initial and reopened final
  models at the same resolution using `report.json` and each split's
  `metrics.json`. Inspect each PNG from left to right for reference, prediction
  and four-times absolute RGB residual. Full-frame RGB uses black outside the
  foreground. The foreground PSNR uses target alpha above 0.5.
- Use `--credit` to preserve attribution in the report and local viewer.
  The viewer embeds the reconstruction. Keep it under the same sharing
  restrictions as the subject data.

This implementation uses plane-sweep stereo, geometric depth consistency,
perspective covariance projection, depth-sorted alpha compositing and Adam
updates of position, covariance, opacity and directional color. It splits
high-gradient Gaussians and prunes unsupported or low-opacity ones. The
[3DGS paper](https://repo-sam.inria.fr/fungraph/3d-gaussian-splatting/)
describes the original method. This is an independent CPU implementation with
a different loss and density schedule. The WebGL viewer uses 8-bit blending
and can differ slightly from the floating-point evaluation renders.

The result represents one fixed expression. It does not synthesize missing
views from a single photograph or train a facial performance rig. A static
capture does not establish how eyelids, lips, teeth or the jaw move.

### Technical fixtures

The local verification used frame 000111 of E001 on subject 6795937 from
[MultiFace](https://github.com/facebookresearch/multiface), Meta Platforms
and contributors, under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/).
The test applies the dataset color transfer, rescales the camera intrinsics,
estimates foreground masks and marks four obstructed rear views. The synthetic
fixture uses subject 00060, expression/environment 00000_001 from
[Cafca](https://github.com/syntec-research/Cafca/blob/main/Dataset.md),
Buehler et al., under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
Both studies transform the inputs into a fitted radiance field. Neither
dataset is bundled in Astrally.

## Single-portrait face avatar

Build a standalone, offline WebGL 2 study from a front-facing portrait. The
[FaceAvatar demonstration](https://x.com/koukiwf/status/2134687991570567173)
inspired the controls. This prototype samples a curved front surface with
circular Gaussian splats. A fixed depth prior supplies the skull and nose.
The original lighting stays in the colors. Separate lids and an oral cavity
cover the eyes and fill the opening between the lips.

This is a diagnostic tool. It does not train a multi-view 3DGS model, recover
hidden geometry, infer a profile, produce a relightable mesh or grant character
or rig approval. Use the production artwork and rig reviews for those decisions.

## Quick start

From the checkout, use the project environment. On macOS with the Xcode command
line tools, Apple Vision can locate one face and estimate a foreground matte.

```sh
.venv/bin/astrally --json face-avatar portrait.jpg -o output/portrait-01.html
```

Choose a level, evenly lit frontal portrait with open eyes, closed lips, a clear
face contour and no obstructions. Open the generated HTML in a WebGL 2 browser.
Drag the face or use the turn and tilt controls. Try an isolated blink, check the
lip seam at each vowel and use **Reset** for neutral. **Play** runs an eight-second
control study unless a track was supplied. **Depth view** shows the inferred
surface. L and R refer to the subject. Eyes that look closed (height under 15%
of width) have their blink control disabled. A single view cannot open them.

The output path must be new. The JSON report includes normalized landmarks,
the source hash, point count, file size and whether a foreground alpha exists.
The HTML embeds portrait colors, motion and any supplied audio. Treat it as
sensitive as those inputs. The command uses no network services.

## Manual landmarks and cutouts

Pass `--landmarks face.json` on any platform to skip Vision. This also handles
drawings and missed detections. Supply fractions of the EXIF-oriented image,
measured from the top left. Each eye uses center x, center y, width and height.
The mouth uses center x, closed lip seam y and corner-to-corner width.

```json
{
  "image_left":  [0.369, 0.508, 0.154, 0.098],
  "image_right": [0.631, 0.508, 0.154, 0.098],
  "mouth":       [0.502, 0.684, 0.106]
}
```

These numbers correspond to a technical crop of the existing J01 candidate.
Save the JSON as face.json to reproduce the study on macOS.

```sh
mkdir -p output
sips -c 412 412 --cropOffset 103 34 examples/japanimation-faces/J01/A.jpg --out output/j01-front.jpg
.venv/bin/astrally face-avatar output/j01-front.jpg --landmarks face.json --plain-background -o output/j01-face.html
```

An existing alpha channel with transparency takes precedence. For a uniform
backdrop, `--plain-background` removes connected border pixels close to the top
left color. It can lose fine strands. Otherwise the automatic path tries person
segmentation on macOS 12 or newer. Without a matte the background will turn with
the face. Use a transparent PNG for precise edges. The depth prior is intended
for small turns up to 18 degrees and tilts up to 12 degrees. Teeth, tongue and
eyelids are approximations. Check the cutout, eyelid coverage and mouth position
in the viewer before using the study to guide further work.

## Timed playback

For authored lip sync, pass a JSON file with a frame rate and Astrally dialogue
intervals. Frame numbers start at zero. The end is exclusive. Gaps close the
mouth. Supported vowels are a, i, u, e, o and closed.

```json
{
  "fps": 30,
  "intervals": [
    {"start": 3, "endExclusive": 10, "vowel": "a"},
    {"start": 11, "endExclusive": 19, "vowel": "i"},
    {"start": 21, "endExclusive": 27, "vowel": "o"}
  ]
}
```

```sh
.venv/bin/astrally face-avatar portrait.png --speech vowels.json --audio line.wav -o output/line-01.html
.venv/bin/astrally face-avatar portrait.png --capture take.csv --fps 60 -o output/take-01.html
```

Choose one motion source. A recorded Live Link Face CSV uses one row per
uniformly spaced sample. Set the actual sample rate with `--fps` (default 60).
Timecodes and unsupported columns are ignored. The supported columns are
EyeBlinkLeft, EyeBlinkRight, MouthSmileLeft, MouthSmileRight, JawOpen,
MouthPucker and MouthFunnel. Names ignore case. Provide at least one column
with weights in [0, 1]. Missing channels default to zero. The larger of pucker
and funnel drives rounding. There is no live receiver or tracking from video.

Both modes can embed a 16-bit mono or stereo PCM WAV (8–192 kHz, up to 32 MB).
Playback follows the audio clock from frame zero. Align the first sample and
the first frame before export. Audio must cover the last cue or capture frame.
A longer tail returns to neutral. The viewer does not recognize speech from
audio. Without audio, playback loops at the end of the track.

## Storage and checks

Use `--resolution 128` through `512` to control the sampling grid (default 400).
The ten-byte records contain little-endian signed XYZ in 1/8192 of the eye
spacing followed by straight RGBA8. The viewer draws the mouth interior, face
and eyelids in that order with a Gaussian point shader. File size depends on
coverage, sampling, track length and sound. There is no guaranteed size limit
for the complete viewer.

Run `.venv/bin/python -m pytest tests/test_face_avatar.py`. Set
`FACE_AVATAR_CHROME` to a Chrome executable to include the optional isolated
WebGL check. MCP clients can read this guide with `astrally_guide` and the
name `face-avatar`.
