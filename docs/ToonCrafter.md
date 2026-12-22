# Local ToonCrafter previews

Use two drawings and a short motion description to make a silent 16-frame H.264 preview.
Run the CLI from this checkout so that an older installed release cannot shadow it.

```sh
.venv/bin/astrally tooncrafter status
.venv/bin/astrally tooncrafter interpolate start.png end.png \
  --prompt "A red ball rolls across the floor" -o previews/ball-01.mp4
```

The worker center-crops PNG, JPEG or WebP images to 512 × 320. Use opaque 8:5 inputs
to keep the whole composition. Check both endpoints and the middle frames for changes
to the drawings. Keep the originals for production checks and review the result
before using it. Generation does not grant any art, motion or delivery approval.

The defaults are 50 DDIM steps, seed 123 and 8 fps for playback. Try `--steps 5`
for a quick diagnostic. Fewer steps can reduce quality. The model conditions on
frame stride 10 independently of `--fps`. On Apple silicon, `--device auto` uses
Metal (MPS) when visible to PyTorch. `--device mps` requires it. CPU execution can
be very slow. Use a fresh output filename for each take.

In an Astrally MCP session started from this checkout, call
`astrally_tooncrafter_status()` to check the installation. Call
`astrally_tooncrafter` with project-relative paths, for example

```json
{"start":"start.png","end":"end.png","prompt":"A red ball rolls across the floor","out":"previews/ball-01.mp4","steps":5}
```

Use `astrally_guide(name="tooncrafter")` for this guide. Allow time for model
verification and sampling in the client. Only the host sets the trusted installation
path via `ASTRALLY_TOONCRAFTER_HOME`. The default is `/Volumes/dkdata/ToonCrafter`.

## Recreate the isolated installation on Apple silicon

For a fresh directory, use the pinned [source](https://github.com/Doubiiu/ToonCrafter/tree/b0c47ff339c5e5ec45b84d0c6587850f242d41ef)
and [official checkpoint](https://huggingface.co/Doubiiu/ToonCrafter/tree/7c56c5a23d9f8a9d99398e2a2491fff4bd6cffaf).
The 10.5 GB file contains both OpenCLIP encoders. The Kijai pruned safetensors
file omits them and requires a different loader. The optional sketch models and
Gradio demo are outside this two-image workflow.

```sh
export ASTRALLY_TOONCRAFTER_HOME=/Volumes/dkdata/ToonCrafter
(
  set -e
  git clone https://github.com/Doubiiu/ToonCrafter.git "$ASTRALLY_TOONCRAFTER_HOME"
  cd "$ASTRALLY_TOONCRAFTER_HOME"
  git checkout --detach b0c47ff339c5e5ec45b84d0c6587850f242d41ef
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python torch==2.11.0 torchvision==0.26.0 \
    setuptools==80.10.2 numpy==1.26.4 opencv-python-headless==4.11.0.86 \
    pytorch-lightning==1.9.5 torchmetrics==1.6.3 open-clip-torch==2.22.0 \
    transformers==4.48.3 omegaconf==2.3.0 kornia==0.9.2 einops==0.8.2 \
    av==19.1.0 accelerate==1.5.2
  mkdir -p checkpoints/tooncrafter_512_interp_v1
  cd checkpoints/tooncrafter_512_interp_v1
  curl -fL --retry 4 -C - -o model.ckpt.part \
    https://huggingface.co/Doubiiu/ToonCrafter/resolve/7c56c5a23d9f8a9d99398e2a2491fff4bd6cffaf/model.ckpt
  echo 'e4df5aecd9919af2f41a92912bb6391e03531b269785a7448d87e964462edf53  model.ckpt.part' | shasum -a 256 -c -
  mv -n model.ckpt.part model.ckpt
)
.venv/bin/astrally tooncrafter status
```

Both commands verify the source and checkpoint hashes and load the weights
strictly. The isolated worker uses PyTorch scaled dot product attention and
loads the embedded text and vision weights offline. Keep the trusted external
drive mounted for the entire run.
