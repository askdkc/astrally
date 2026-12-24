"""Single-person SAM 3D Body diagnostics, using a pinned external checkout."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import sha256

# facebookresearch/sam-3d-body b5c765a. Upstream loads a pickle and a TorchScript module.
SOURCE = "827c9e7969071b2fcf86dd2bc1193a8c260ae40985ed8d0b9f04d0bc0456b7f3"
DINO = "40d4acfc605bd9d0cb8e2527fddf8ecfcd3b2b58f184f7be29569b29e2d13d63"
MHR = "352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc"
CHECKPOINTS = {
    "b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf": (
        "dinov3",
        "c43c46e52f41c76094a6fdfe12aee0348213a82b",
    ),
    "3b1cb897f4bbd977bf81cbb0b30780a9582681ac642ee112865790ceb4d66056": (
        "vith",
        "47c518dfaca26dd28ab3bf94f9f76a9bc7763d50",
    ),
}
# MHR70 order, including the wrist indices after each set of finger joints.
JOINTS = {
    f"{side}-{name}": index + offset
    for name, index in (("shoulder", 5), ("elbow", 7), ("hip", 9), ("knee", 11), ("ankle", 13))
    for offset, side in enumerate(("left", "right"))
}
JOINTS.update({"left-wrist": 62, "right-wrist": 41})


def check_weights(folder):
    for name in ("model.ckpt", "model_config.yaml", "assets/mhr_model.pt"):
        if not (folder / name).is_file():
            raise ValueError(f"Missing {folder / name}. See docs/Sam3DBody.md for gated weights.")
    checkpoint = sha256(folder / "model.ckpt")
    if checkpoint not in CHECKPOINTS or sha256(folder / "assets/mhr_model.pt") != MHR:
        raise ValueError("Unknown SAM 3D Body or MHR checkpoint")
    variant, expected = CHECKPOINTS[checkpoint]
    config = (folder / "model_config.yaml").read_bytes()
    blob = f"blob {len(config)}\0".encode() + config
    if hashlib.sha1(blob, usedforsecurity=False).hexdigest() != expected:
        raise ValueError("SAM 3D Body configuration mismatch")
    return dict(variant=variant, checkpoint_sha256=checkpoint, config_blob=expected, mhr_sha256=MHR)


def stage(home, work, device, variant):
    """Copy only the reviewed Python sources. Adapt two CUDA literals for body-only CPU."""
    digest = hashlib.sha256()
    for path in sorted((home / "sam_3d_body").rglob("*.py")):
        name = path.relative_to(home)
        data = path.read_bytes()
        digest.update(name.as_posix().encode() + b"\0" + hashlib.sha256(data).digest())
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.name == "dinov3.py":
            data = data.replace(b'"facebookresearch/dinov3"', repr(str(work / "backbone")).encode())
            data = data.replace(b'source="github"', b'source="local"')
        if device == "cpu":
            if name.name == "vit.py":
                data = data.replace(b'cfg.MODEL.BACKBONE.get("FLASH_ATTN", False)', b"False")
            if name.name == "sam_3d_body_estimator.py":
                data = data.replace(
                    b'recursive_to(batch, "cuda")', b"recursive_to(batch, self.device)"
                )
            if name.name == "sam3d_body.py":
                data = data.replace(b".cuda()", b'.to(batch["img"].device)', 1)
        target.write_bytes(data)
    if digest.hexdigest() != SOURCE:
        raise ValueError("Expected SAM 3D Body checkout b5c765a. See docs/Sam3DBody.md")

    if variant == "dinov3":
        root = home / "dinov3"
        digest = hashlib.sha256()
        for path in sorted([root / "hubconf.py", *(root / "dinov3").rglob("*.py")]):
            name = path.relative_to(root)
            data = path.read_bytes()
            digest.update(name.as_posix().encode() + b"\0" + hashlib.sha256(data).digest())
            target = work / "backbone" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if digest.hexdigest() != DINO:
            raise ValueError("Expected DINOv3 checkout 6876159. See docs/Sam3DBody.md")


def infer(home, weights, device, image, output, variant):
    python = home / ".venv/bin/python"
    worker = Path(__file__).with_name("_sam3d_worker.py")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        stage(home, work, device, variant)
        np.save(work / "input.npy", np.asarray(image))
        subprocess.run(
            [python, "-I", "-B", worker, work, weights, device, work / "input.npy", output],
            env={
                **os.environ,
                "HF_HUB_OFFLINE": "1",
                "MOMENTUM_ENABLED": "0",
                **({"CUDA_VISIBLE_DEVICES": ""} if device == "cpu" else {}),
            },
            check=True,
            stdout=sys.stderr,
        )


def command(args):
    from astrally.face.workflow import preflight

    from .body_benchmark import export_study

    try:
        if args.out.exists():
            raise ValueError("Choose a new output directory")
        if args.landmarks and not args.mask:
            raise ValueError("--landmarks requires --mask for the reference height")
        model = check_weights(args.weights)
        if model["variant"] == "dinov3":
            model["backbone_sha256"] = DINO
        evidence = preflight(args.image.resolve().parent, args.profile)
        source_hash = sha256(args.image)
        with Image.open(args.image) as original:
            rgba = original.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        args.out.mkdir(parents=True)
        (args.out / "preflight.json").write_text(json.dumps(evidence, indent=2))
        raw = args.out / "prediction.npz"
        infer(args.home, args.weights, args.device, image, raw, model["variant"])
        if sha256(args.image) != source_hash:
            raise ValueError("Input image changed during inference")
        with np.load(raw, allow_pickle=False) as data:
            points = data["pred_keypoints_2d"]
            if points.shape != (70, 2) or not np.isfinite(points).all():
                raise ValueError("Invalid MHR70 landmarks")
            report = export_study(
                args.out,
                args.image,
                args.mask,
                args.landmarks,
                data["pred_vertices"],
                data["faces"],
                data["pred_cam_t"],
                data["focal_length"].item(),
                {k: points[i] for k, i in JOINTS.items()},
                dict(
                    engine="sam-3d-body",
                    device=args.device,
                    source_sha256=SOURCE,
                    inference="body",
                    seconds=data["seconds"].item(),
                    load_seconds=data["load_seconds"].item(),
                    peak_rss_bytes=data["peak_rss_bytes"].item(),
                    torch=data["torch_version"].item(),
                    raw_sha256=sha256(raw),
                    **model,
                ),
            )
        print(json.dumps(report) if args.json else args.out / "report.json")
        return 0
    except (OSError, ValueError, ImportError, subprocess.CalledProcessError) as exc:
        print(f"sam-3d-body: {exc}", file=sys.stderr)
        return 2


def register(commands):
    parser = commands.add_parser("sam-3d-body", help="Single-image 3D body study and benchmark")
    parser.set_defaults(func=command)
    parser.add_argument("image", type=Path, help="One centered person, full frame")
    parser.add_argument("--home", type=Path, required=True, help="Official checkout with .venv")
    parser.add_argument("--weights", type=Path, required=True, help="Approved local model folder")
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--profile", choices=["female-bob", "portrait"], default="portrait")
    parser.add_argument("--mask", type=Path, help="Evaluation only, white foreground")
    parser.add_argument(
        "--landmarks", type=Path, help="Evaluation only, 12 joint centers in pixels"
    )
    parser.add_argument("-o", "--out", type=Path, required=True)
