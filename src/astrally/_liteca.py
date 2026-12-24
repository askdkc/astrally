"""One offline generation per isolated interpreter. No hooks survive the request."""

import json
import sys
import time
from collections import deque
from contextlib import contextmanager, nullcontext, redirect_stdout
from dataclasses import replace
from importlib.metadata import distribution
from types import SimpleNamespace

import diffusers
import imageio_ffmpeg
import liteca
import numpy as np
import torch
from PIL import Image

REVISION = "b123ec141e023b89f1a28c8f408c64fd35113e9e"


def runtime():
    info = json.loads(distribution("liteca").read_text("direct_url.json") or "{}")
    if info.get("vcs_info", {}).get("commit_id") != REVISION or diffusers.__version__ != "0.43.0":
        raise ValueError("Expected pinned LiteCa and Diffusers. See docs/LiteCa.md")
    devices = ["cpu"]
    if torch.backends.mps.is_available():
        devices.insert(0, "mps")
    if torch.cuda.is_available():
        devices.insert(0, "cuda")
    return dict(
        liteca=REVISION, torch=torch.__version__, diffusers=diffusers.__version__, devices=devices
    )


def enable_mps():
    """Keep model and cache on Metal. Isolate LiteCa's FP64 operations on CPU."""
    from liteca.core.calibration import TTCCalibrator
    from liteca.framework import denoising, packed_streams

    build = denoising.build_basis
    reference = denoising.reference_basis
    pooled = packed_streams.pooled_reference_basis
    calibrate = TTCCalibrator.build_system

    def basis(table, **kwargs):
        result = build(tuple(t.cpu() for t in table), **kwargs)
        return replace(
            result,
            coordinates=result.coordinates.float().to("mps"),
            module_weights=tuple(t.float().to("mps") for t in result.module_weights),
        )

    def reference_basis(table, *args):
        coords, weights = reference(tuple(t.cpu() for t in table), *args)
        return coords.to("mps"), tuple(tuple(t.to("mps") for t in group) for group in weights)

    def pooled_basis(table, rank):
        coords, weights = pooled(tuple(t.cpu() for t in table), rank)
        return coords.to("mps"), tuple(t.to("mps") for t in weights)

    def system(self, prediction, observation, readout):
        # Transfer only the projected directions, before the FP64 Gram reduction.
        def project(hidden, direction):
            return readout.jvp_at(hidden, direction).cpu()

        return calibrate(self, prediction, observation, SimpleNamespace(jvp_at=project))

    denoising.build_basis = basis
    denoising.reference_basis = reference_basis
    packed_streams.pooled_reference_basis = pooled_basis
    TTCCalibrator.build_system = system


def pipeline(job, device, dtype):
    model = job["model"]
    path = job["weights"]
    if model == "minimax_h3":
        from diffusers.modular_pipelines.minimax_h3.modular_blocks_minimax_h3 import MiniMaxH3Blocks

        # The joint denoiser needs both schedules. Decode the video stream only.
        blocks = MiniMaxH3Blocks().get_workflow("t2va")
        del blocks.sub_blocks["decode.audio"]
        pipe = diffusers.MiniMaxH3ModularPipeline(
            blocks=blocks, pretrained_model_name_or_path=path, local_files_only=True
        )
        pipe.load_components(dtype=dtype, local_files_only=True)
    else:
        cls = getattr(
            diffusers,
            {
                "flux": "FluxPipeline",
                "qwen_image": "QwenImagePipeline",
                "wan": "WanPipeline",
                "hunyuan_video": "HunyuanVideoPipeline",
            }[model],
        )
        precision = {"default": dtype, "vae": torch.float32} if model == "wan" else dtype
        pipe = cls.from_pretrained(
            path, dtype=precision, local_files_only=True, use_safetensors=True
        )
        if job["fps"]:
            pipe.vae.enable_tiling()
    pipe.to(device)
    return pipe


@contextmanager
def cached(pipe, config, counts):
    from liteca.backends.model_hooks import PATCH_ATTRIBUTE

    with liteca.apply_patch(pipe, config):
        region = getattr(pipe.transformer, PATCH_ATTRIBUTE)
        original = region.commit_step
        history = deque(maxlen=config.max_order + 1)

        def count(prepared):
            full = bool(region.proposals)
            original(prepared)
            counts["full_steps" if full else "skipped_steps"] += 1
            if full:
                # Bytes in committed residuals and banks across all CFG branches.
                # Excludes weights, scratch buffers, gate tables and allocator overhead.
                history.append(
                    sum(
                        t.nbytes
                        for update in prepared[1]
                        for t in (update.node.residual, *update.node.banks)
                    )
                )
                counts["peak_feature_bytes"] = max(counts["peak_feature_bytes"], sum(history))

        region.commit_step = count
        yield


def infer(pipe, job):
    kwargs = dict(
        prompt=job["prompt"],
        width=job["width"],
        height=job["height"],
        num_inference_steps=job["steps"],
        generator=torch.Generator().manual_seed(job["seed"]),
        output_type="np",
    )
    model = job["model"]
    if job["fps"]:
        kwargs["num_frames"] = job["frames"]
    if model == "minimax_h3":
        return pipe(output="videos", **kwargs)[0]
    if model == "wan":
        # Release the large UMT5 encoder before allocating video activations.
        positive, negative = pipe.encode_prompt(
            kwargs.pop("prompt"), negative_prompt=job["negative_prompt"], max_sequence_length=512
        )
        pipe.text_encoder = None
        kwargs.update(prompt_embeds=positive, negative_prompt_embeds=negative)
    if model == "qwen_image":
        kwargs.update(true_cfg_scale=2.5, negative_prompt=job["negative_prompt"] or " ")
    else:
        kwargs["guidance_scale"] = {"flux": 3.5, "wan": 5.0, "hunyuan_video": 6.0}[model]
    result = pipe(**kwargs)
    return result.frames[0] if job["fps"] else result.images


def save(job, pixels):
    size = job["width"], job["height"]
    if pixels.shape != (job["frames"], size[1], size[0], 3) or not np.isfinite(pixels).all():
        raise ValueError("Invalid output shape or non-finite pixels")
    path = job["out"]
    if not job["fps"]:
        Image.fromarray((pixels[0].clip(0, 1) * 255).round().astype("uint8")).save(path)
        with Image.open(path) as image:
            image.verify()
        return
    writer = imageio_ffmpeg.write_frames(
        path, size, fps=job["fps"], codec="libx264", macro_block_size=1, pix_fmt_out="yuv420p"
    )
    try:
        writer.send(None)
        for frame in pixels:
            writer.send((frame.clip(0, 1) * 255).round().astype("uint8").tobytes())
    finally:
        writer.close()
    reader = imageio_ffmpeg.read_frames(path)
    metadata = next(reader)
    if (
        metadata["size"] != size
        or metadata["fps"] != job["fps"]
        or sum(1 for _ in reader) != job["frames"]
    ):
        raise ValueError("Incomplete or incorrectly timed MP4")


@torch.no_grad()
def run(job):
    report = runtime()
    if not job:
        return report
    device = report["devices"][0] if job["device"] == "auto" else job["device"]
    if device not in report["devices"]:
        raise ValueError(f"Requested device unavailable: {device}")
    config = liteca.load_model_config(job["model"])
    if job["rank"] is not None:
        config = replace(config, gate_rank=job["rank"])
    if job["cache"] and config.warmup_steps >= job["steps"]:
        raise ValueError(f"LiteCa needs more than {config.warmup_steps} steps for this model")
    if device == "mps" and job["cache"]:
        enable_mps()
    dtype = torch.float32 if device == "cpu" else torch.bfloat16
    loading = time.monotonic()
    pipe = pipeline(job, device, dtype)
    if device != "cpu":
        getattr(torch, device).synchronize()
    counts = dict(full_steps=0, skipped_steps=0, peak_feature_bytes=0)
    start = time.monotonic()
    with cached(pipe, config, counts) if job["cache"] else nullcontext():
        pixels = infer(pipe, job)
    elapsed = time.monotonic() - start
    if job["cache"]:
        if (
            counts["full_steps"] + counts["skipped_steps"] != job["steps"]
            or not counts["skipped_steps"]
        ):
            raise ValueError("LiteCa did not complete the requested cached schedule")
    else:
        counts["full_steps"] = job["steps"]
    save(job, pixels)
    return dict(
        **report,
        **counts,
        device=device,
        dtype=str(dtype),
        load_seconds=start - loading,
        inference_seconds=elapsed,
        rank=config.gate_rank if job["cache"] else None,
    )


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        result = run(json.load(sys.stdin))
    print(json.dumps(result))
