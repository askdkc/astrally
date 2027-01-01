"""Local diffusion previews, isolated from Astrally's other PyTorch dependencies."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# width, height, frames, playback fps
MODELS = {
    "wan": (832, 480, 81, 16),
    "hunyuan_video": (640, 480, 65, 24),
    "minimax_h3": (672, 384, 124, 24),
    "flux": (1024, 1024, 1, 0),
    "qwen_image": (1024, 1024, 1, 0),
}
DEVICES = ("auto", "mps", "cuda", "cpu")


def _home() -> Path:
    return Path(
        os.environ.get("ASTRALLY_LITECA_HOME", "~/.local/share/astrally/liteca")
    ).expanduser()


def _models() -> Path:
    return Path(os.environ.get("ASTRALLY_LITECA_MODELS", _home() / "models")).expanduser()


def _run(job: dict) -> dict:
    python = _home() / ".venv/bin/python"
    if not python.is_file():
        raise ValueError(f"Missing {python}. See docs/LiteCa.md for setup.")
    result = subprocess.run(
        [python, "-I", "-B", Path(__file__).with_name("_liteca.py")],
        input=json.dumps(job),
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "HF_HUB_OFFLINE": "1",
            "HF_HUB_DISABLE_PROGRESS_BARS": "1",
            "PYTORCH_ENABLE_MPS_FALLBACK": "0",
        },
    )
    if result.returncode:
        reason = result.stderr.strip()[-2000:] or f"worker exited {result.returncode}"
        raise ValueError(f"LiteCa failed: {reason}")
    return json.loads(result.stdout)


def _index(name: str) -> Path:
    index = "modular_model_index.json" if name == "minimax_h3" else "model_index.json"
    return _models() / name / index


def _missing(name: str) -> list[str]:
    """Check local weight files without loading tensors or contacting the Hub."""
    index = _index(name)
    if not index.is_file():
        return [index.name]
    missing = []
    components = ["text_encoder", "transformer", "vae"]
    if name in ("flux", "hunyuan_video"):
        components.append("text_encoder_2")
    for component in components:
        folder = index.parent / component
        manifests = list(folder.glob("*.safetensors.index.json"))
        if not manifests and not any(
            p.is_file() and p.stat().st_size and "-of-" not in p.name
            for p in folder.glob("*.safetensors")
        ):
            missing.append(f"{component}/*.safetensors")
        for path in manifests:
            try:
                shards = set(json.loads(path.read_text())["weight_map"].values())
                if not shards or any(Path(s).name != s for s in shards):
                    raise ValueError("Invalid shard paths")
            except (ValueError, AttributeError, KeyError, TypeError):
                missing.append(f"{component}/{path.name}")
                continue
            for shard in sorted(shards):
                file = folder / shard
                if not file.is_file() or not file.stat().st_size:
                    missing.append(f"{component}/{shard}")
    return missing


def status() -> dict:
    return {
        **_run({}),
        "models_dir": str(_models()),
        "missing_weights": {name: _missing(name) for name in MODELS},
    }


def generate(
    out: Path,
    *,
    model: str,
    prompt: str | None = None,
    negative_prompt: str | None = None,
    device: str = "auto",
    steps: int = 50,
    seed: int | None = None,
    width: int | None = None,
    height: int | None = None,
    frames: int | None = None,
    rank: int | None = None,
    cache: bool = True,
    shot: Path | None = None,
) -> dict:
    if model not in MODELS or device not in DEVICES:
        raise ValueError("Unsupported LiteCa model or device")
    preflight_report = None
    if shot is not None:
        from astrally.production.h3_preflight import preflight

        if model != "minimax_h3" or prompt is not None or negative_prompt is not None:
            raise ValueError("Use an H3 shot recipe with MiniMax-H3 and omit raw prompts")
        preflight_report = preflight(shot, force_backend="liteca")
        if preflight_report["status"] != "ready":
            problems = [
                item["action"] for item in preflight_report["findings"] if item["level"] == "block"
            ]
            raise ValueError("MiniMax H3 preflight blocked: " + " ".join(problems))
        if seed is not None and seed != preflight_report["seed"]:
            raise ValueError("The requested seed differs from the H3 shot seed")
        seed = preflight_report["seed"]
        prompt = preflight_report["prompt"]
    elif seed is None:
        seed = 123
    if not prompt or not prompt.strip() or len(prompt) > 2000:
        raise ValueError("Supply a prompt of 1–2000 characters")
    if negative_prompt is not None and (
        model not in ("wan", "qwen_image") or len(negative_prompt) > 2000
    ):
        raise ValueError("Negative prompts require Wan or Qwen-Image and at most 2000 characters")
    if not 1 <= steps <= 150 or not 0 <= seed < 2**32:
        raise ValueError("Expected 1–150 steps and an unsigned 32-bit seed")
    if rank is not None and (not cache or not 0 <= rank <= 3):
        raise ValueError("Rank requires caching and must be 0–3")
    w, h, n, fps = MODELS[model]
    width = w if width is None else width
    height = h if height is None else height
    frames = n if frames is None else frames
    multiple = 32 if model == "minimax_h3" else 16
    if any(v % multiple or not 32 <= v <= 4096 for v in (width, height)):
        raise ValueError(f"Width and height must be multiples of {multiple} in 32–4096")
    if model == "minimax_h3":
        if frames % 17 != 5 or not 120 <= frames <= 360:
            raise ValueError("MiniMax-H3 requires 17n+5 frames at 24 fps, 5–15 seconds")
    elif fps:
        if frames % 4 != 1 or not 5 <= frames <= 257:
            raise ValueError("Expected 4n+1 frames in 5–257")
    elif frames != 1:
        raise ValueError("Image models require one frame")
    suffix = ".mp4" if fps else ".png"
    if out.suffix.lower() != suffix or out.exists() or out.is_symlink():
        raise ValueError(f"Choose a new {suffix} path")
    index = _index(model)
    missing = _missing(model)
    if missing:
        raise ValueError(f"Missing {index.parent / missing[0]}. See docs/LiteCa.md for setup.")
    job = dict(
        model=model,
        prompt=prompt,
        negative_prompt=negative_prompt,
        device=device,
        steps=steps,
        seed=seed,
        width=width,
        height=height,
        frames=frames,
        fps=fps,
        rank=rank,
        cache=cache,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        preview = Path(folder).resolve() / ("preview" + suffix)
        report = _run(dict(**job, weights=str(index.parent.resolve()), out=str(preview)))
        os.link(preview, out)
    result = {**job, **report, "out": str(out), "visual_review": "pending"}
    if preflight_report is not None:
        result["preflight"] = preflight_report
    return result


def command(args: argparse.Namespace) -> int:
    try:
        if args.action == "status":
            report = status()
        elif args.action == "preflight":
            from astrally.production.h3_preflight import preflight

            report = preflight(args.source, baseline=args.baseline)
        elif args.action == "motion-proxy":
            from astrally.production.h3_preflight import motion_proxy

            report = motion_proxy(args.source, args.out)
        else:
            report = generate(
                args.out,
                model=args.model,
                prompt=args.prompt,
                negative_prompt=args.negative_prompt,
                device=args.device,
                width=args.width,
                height=args.height,
                frames=args.frames,
                steps=args.steps,
                seed=args.seed,
                rank=args.rank,
                cache=args.cache,
                shot=args.shot,
            )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False))
    return 1 if args.action == "preflight" and report["status"] == "blocked" else 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("liteca", help="Local diffusion video and image previews")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="Check the isolated runtime, devices and model weights")
    check = actions.add_parser("preflight", help="Check MiniMax H3 shot recipes with Lispect")
    check.add_argument("source", type=Path)
    check.add_argument("--baseline", type=Path, help="Compare with a previous single-shot report")
    proxy = actions.add_parser("motion-proxy", help="Prepare a low-detail H3 motion reference")
    proxy.add_argument("source", type=Path)
    proxy.add_argument("-o", "--out", required=True, type=Path)
    run = actions.add_parser("generate", help="Generate a new silent MP4 or PNG offline")
    run.add_argument("--model", choices=MODELS, required=True)
    brief = run.add_mutually_exclusive_group(required=True)
    brief.add_argument("--prompt")
    brief.add_argument("--shot", type=Path, help="Preflight and use a MiniMax H3 shot JSON recipe")
    run.add_argument("--negative-prompt", help="Features to avoid (Wan and Qwen-Image)")
    run.add_argument("-o", "--out", required=True, type=Path)
    run.add_argument("--device", choices=DEVICES, default="auto")
    run.add_argument("--width", type=int)
    run.add_argument("--height", type=int)
    run.add_argument("--frames", type=int)
    run.add_argument("--steps", type=int, default=50)
    run.add_argument("--seed", type=int, help="Seed (default 123 or the H3 shot seed)")
    run.add_argument("--rank", type=int, choices=range(4), help="Override the LiteCa preset")
    run.add_argument("--no-cache", dest="cache", action="store_false", help="Full-step baseline")
