"""Private inference worker. Run with the isolated ToonCrafter interpreter only."""

import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np
import torch
from accelerate import init_empty_weights
from omegaconf import OmegaConf
from PIL import Image, ImageOps


def attention(q, k, v, *, attn_bias, op):
    """The upstream spatial layers fold batch and heads into one dimension."""
    if attn_bias is not None or op is not None:
        raise ValueError("Expected unmasked ToonCrafter attention")
    # Bound temporary attention scores even for the decoder's two-reference keys.
    batch = max(1, 2**28 // (q.size(1) * k.size(1)))
    parts = []
    for start in range(0, len(q), batch):
        section = slice(start, start + batch)
        query, key, value = (x[section].unsqueeze(0) for x in (q, k, v))
        parts.append(torch.nn.functional.scaled_dot_product_attention(query, key, value)[0])
    return torch.cat(parts) if len(parts) > 1 else parts[0]


def configure():
    from lvdm.models import autoencoder_dualref
    from lvdm.modules import attention as spatial
    from scripts.evaluation import inference

    # Limit these compatibility changes to the single-job process. Both modules
    # call the same xFormers operation, including in the dual-reference decoder.
    # Use the basic API, without the xFormers >=0.0.21 batching workaround.
    backend = SimpleNamespace(
        __version__="0+sdpa", ops=SimpleNamespace(memory_efficient_attention=attention)
    )
    spatial.xformers = autoencoder_dualref.xformers = backend
    spatial.XFORMERS_IS_AVAILBLE = True  # spelling in upstream CrossAttention

    class SinglePassSampler(inference.DDIMSampler):
        def register_buffer(self, name, value):
            # DDIM creates some schedules in NumPy float64. Metal needs float32.
            tensor = torch.as_tensor(value, dtype=torch.float32, device=self.model.device)
            setattr(self, name, tensor)

        def sample(self, *args, **kwargs):
            # One pair per process. Free each stage before allocating the next.
            self.model.embedder = self.model.cond_stage_model = self.model.image_proj_model = None
            self.model.first_stage_model.encoder = None
            result = super().sample(*args, **kwargs)
            self.model.model = None
            return result

    inference.DDIMSampler = SinglePassSampler
    encode = inference.get_latent_z_with_hidden_states

    def endpoints(model, pair):
        # The interpolation branch discards all but the first and last latent.
        # Encode two frames instead of eight copies of each.
        z, hidden = encode(model, pair)
        latents = z.new_zeros((1, 4, 16, 40, 64))
        latents[:, :, 0] = z[:, :, 0]
        latents[:, :, -1] = z[:, :, -1]
        return latents, hidden

    inference.get_latent_z_with_hidden_states = endpoints
    return inference


def build(inference, device):
    import open_clip

    def empty_clip(arch, **kwargs):
        # Bypass the factory's eager CPU transfer until strict weight assignment.
        return open_clip.CLIP(**open_clip.get_model_config(arch)), None, None

    open_clip.create_model_and_transforms = empty_clip
    config = OmegaConf.load("configs/inference_512_v1.0.yaml").model
    config.params.unet_config.params.use_checkpoint = False
    # The official state dict already includes both OpenCLIP encoders.
    for encoder in (config.params.cond_stage_config, config.params.img_cond_stage_config):
        encoder.params.version = None
        encoder.params.device = device
    with init_empty_weights():
        return inference.instantiate_from_config(config)


def frame(path):
    with Image.open(path) as source:
        image = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"), (512, 320))
        return torch.from_numpy(np.array(image)).permute(2, 0, 1).float() / 127.5 - 1


def save(video, path, fps):
    pixels = video.float().cpu()
    if pixels.shape != (3, 16, 320, 512) or not torch.isfinite(pixels).all():
        raise ValueError("Invalid ToonCrafter output")
    frames = ((pixels.clamp(-1, 1) + 1) * 127.5).byte().permute(1, 2, 3, 0).numpy()
    with av.open(path, "w") as container:
        stream = container.add_stream("libx264", rate=fps, options={"crf": "10"})
        stream.width, stream.height, stream.pix_fmt = 512, 320, "yuv420p"
        for rgb in frames:
            container.mux(stream.encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")))
        container.mux(stream.encode())
    with av.open(path) as container:
        sizes = [(f.width, f.height) for f in container.decode(video=0)]
    if sizes != [(512, 320)] * 16:
        raise ValueError("Incomplete ToonCrafter MP4")


def release_cache(*_):
    # The decoder runs twice with different temporal lengths. Release cached
    # Metal allocations between resolutions without splitting the sequence.
    torch.mps.synchronize()
    torch.mps.empty_cache()


def run(job):
    # Upstream inference.py computes its import root relative to sys.path[0].
    sys.path[:0] = [str(Path.cwd() / "scripts/evaluation"), str(Path.cwd())]
    inference = configure()
    device = job.get("device", "auto")
    if device == "auto":
        device = "mps" if torch.backends.mps.is_available() else "cpu"
    report = {"model": "Doubiiu/ToonCrafter", "device": device, "torch": torch.__version__}
    model = build(inference, device)
    weights = torch.load(job["checkpoint"], map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(weights["state_dict"], strict=True, assign=True)
    del weights
    if "out" not in job:
        return report
    if device == "mps":
        if not torch.backends.mps.is_available():
            raise ValueError("Metal is unavailable in this process")
        decoder = model.first_stage_model.decoder
        decoder.register_forward_pre_hook(release_cache)
        for layer in decoder.attn_refinement:
            layer.register_forward_hook(release_cache)
    model.eval().to(device)
    torch.manual_seed(job["seed"])
    pair = torch.stack([frame(job["start"]), frame(job["end"])], dim=1)[None].to(device)
    with (
        torch.inference_mode(),
        torch.autocast(device, enabled=device == "mps", dtype=torch.float16),
    ):
        video = inference.image_guided_synthesis(
            model,
            [job["prompt"]],
            pair,
            [1, 4, 16, 40, 64],
            ddim_steps=job["steps"],
            unconditional_guidance_scale=7.5,
            fs=10,
            text_input=True,
            interp=True,
            timestep_spacing="uniform_trailing",
            guidance_rescale=0.7,
        )
    save(video[0, 0], job["out"], job["fps"])
    return {**report, "frames": 16, "fps": job["fps"], "steps": job["steps"], "seed": job["seed"]}


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = run(json.load(sys.stdin))
    print(json.dumps(result))
