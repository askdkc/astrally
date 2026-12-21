"""Reconstruct, train, reopen and evaluate a static face radiance field."""

from __future__ import annotations

import argparse
import base64
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import sha256

from .gaussians import Raster, fit
from .multiview import hull_seeds, load_views, stereo


def write_ply(path, model):
    """Graphdeco degree-one SH layout. Units match the normalized cameras."""
    import cv2

    axes, sigma, _ = np.linalg.svd(model[:, 3:12].reshape(-1, 3, 3))
    axes[:, :, 2] *= np.sign(np.linalg.det(axes))[:, None]
    rot = np.array([cv2.Rodrigues(r.astype(float))[0].ravel() for r in axes])
    angle = np.linalg.norm(rot, axis=1, keepdims=True)
    quat = np.column_stack((np.cos(angle / 2), rot * np.sinc(angle / (2 * np.pi)) * 0.5))
    sh = model[:, 16:].reshape(-1, 3, 3)[:, :, [1, 2, 0]] * [-1, 1, -1] / 0.4886025119029199
    values = np.column_stack(
        (
            model[:, :3],
            np.zeros((len(model), 3)),
            (model[:, 13:16] - 0.5) / 0.28209479177387814,
            sh.reshape(-1, 9),
            model[:, 12],
            np.log(sigma.clip(1e-9)),
            quat,
        )
    )
    names = (
        ["x", "y", "z", "nx", "ny", "nz"]
        + [f"f_dc_{i}" for i in range(3)]
        + [f"f_rest_{i}" for i in range(9)]
    )
    names += ["opacity"] + [f"scale_{i}" for i in range(3)] + [f"rot_{i}" for i in range(4)]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        f"element vertex {len(model)}",
        *["property float " + name for name in names],
        "end_header",
        "",
    ]
    with path.open("xb") as f:
        f.write("\n".join(header).encode("ascii"))
        values.astype("<f4").tofile(f)


def assess(raster, model, views, out=None):
    rows = {}
    for v in views:
        pred = raster.render(model, v)[0]
        residual = pred - v.rgba
        error = residual[:, :, :3]
        if not np.isfinite(residual).all():
            raise ValueError("Invalid render")

        def psnr(delta):
            return -10 * math.log10(max(1e-12, float(np.mean(delta**2))))

        mask = v.rgba[:, :, 3] > 0.5
        if not mask.any():
            raise ValueError("Empty reference mask")
        rows[v.name] = dict(
            rgb_psnr=psnr(error),
            foreground_psnr=psnr(error[mask]),
            rgb_mae=float(np.mean(abs(error))),
            alpha_mae=float(np.mean(abs(residual[:, :, 3]))),
        )
        if out:
            panels = [v.rgba[:, :, :3], pred[:, :, :3], abs(error) * 4]
            Image.fromarray(np.round(np.clip(np.hstack(panels), 0, 1) * 255).astype("uint8")).save(
                out / f"{v.name}.png"
            )
    return rows


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_viewer(out, model, cameras, credit, first, rig=None):
    template = Path(__file__).with_name("splat.html").read_text(encoding="utf-8")
    if rig:
        script = Path(__file__).with_name("performance.js").read_text(encoding="utf-8")
        template = template.replace("/* actor controls */", script).replace(
            "3D Gaussian reconstruction", "Gaussian performance"
        )
    payload = dict(
        model=base64.b64encode(model.astype("<f4").tobytes()).decode("ascii"),
        cameras=cameras,
        credit=credit,
        first=first,
        rig=rig,
    )
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    (out / "viewer.html").write_text(template.replace("__MODEL__", data), encoding="utf-8")


def train(
    root,
    out,
    holdout,
    *,
    width=384,
    planes=128,
    steps=1800,
    points=16000,
    hull_points=0,
    maximum=40000,
    seed=42,
    sfm=False,
    credit="",
):
    if not (
        96 <= width <= 1024
        and 32 <= planes <= 512
        and 1 <= steps <= 100000
        and 100 <= points <= points + hull_points <= maximum <= 500000
        and 0 <= seed < 2**32
    ):
        raise ValueError("Invalid image width, planes, step count, point limits or seed")
    out.mkdir(parents=True, exist_ok=False)
    if sfm:
        from .sfm import recover

        root = recover(root, out, holdout)
    views, test, normalization = load_views(root, holdout, width)
    if steps < len(views):
        raise ValueError("Need at least one training step per training camera")
    cameras = {}
    for v in views + test:
        name = v.name
        paths = [
            root / "color_image" / f"{name}.png",
            root / "cameras_json" / f"{name}.json",
            root / "foreground_mask" / f"{name}.png",
            root / "occlusion_mask" / f"{name}.png",
        ]
        cameras[name] = dict(
            split="test" if name in holdout else "train",
            hashes={str(p.relative_to(root)): sha256(p) for p in paths if p.exists()},
            K=v.K.tolist(),
            R=v.R.tolist(),
            centre=v.centre.tolist(),
            size=list(v.rgba.shape[1::-1]),
        )
    dump(out / "cameras.json", dict(normalization=normalization, cameras=cameras))
    cloud, counts = stereo([v.resized(min(256, width)) for v in views], planes, points, seed)
    np.save(out / "stereo.npy", cloud)
    dump(out / "support.json", counts)
    if hull_points:
        hull = hull_seeds(views, hull_points, seed, cloud)
        np.save(out / "hull.npy", hull)
        cloud = np.vstack((cloud, hull))
    raster = Raster()

    def progress(record):
        with (out / "training.jsonl").open("a") as log:
            print(json.dumps(record), file=log)

    initial, trained = fit(raster, cloud, views, steps, maximum, seed, progress)
    np.save(out / "initial.npy", initial)
    np.save(out / "gaussians.npy", trained)
    model = np.load(out / "gaussians.npy", allow_pickle=False)
    if not len(model) or not np.isfinite(model).all():
        raise ValueError("Invalid trained checkpoint")
    write_ply(out / "model.ply", model)
    write_viewer(out, model, cameras, credit, holdout[0])
    report = dict(
        version="astrally.face-train/1",
        diagnostic_only=True,
        source=str(root),
        seed=seed,
        width=width,
        planes=planes,
        hull_points=len(hull) if hull_points else 0,
        steps=steps,
        initial_points=len(initial),
        credit=credit,
        trained_points=len(model),
        training_views=len(views),
        test_views=len(test),
        checkpoint_sha256=sha256(out / "gaussians.npy"),
        ply_sha256=sha256(out / "model.ply"),
    )
    for group, data in [("training", views), ("held_out", test)]:
        folder = out / group
        folder.mkdir()
        before = assess(raster, initial, data)
        after = assess(raster, model, data, folder)
        scores = {n: dict(initial=before[n], trained=after[n]) for n in before}
        dump(folder / "metrics.json", scores)
        report[group] = {
            stage + "_mae": float(np.mean([r[stage]["rgb_mae"] for r in scores.values()]))
            for stage in ("initial", "trained")
        }
        report[group]["improved_views"] = [
            n for n, r in scores.items() if r["trained"]["rgb_mae"] < r["initial"]["rgb_mae"]
        ]
    dump(out / "report.json", report)
    return report


def command(args):
    try:
        result = train(
            args.dataset,
            args.output,
            args.holdout,
            width=args.width,
            planes=args.planes,
            steps=args.steps,
            points=args.points,
            hull_points=args.hull_points,
            maximum=args.max_points,
            seed=args.seed,
            sfm=args.sfm,
            credit=args.credit,
        )
    except (
        ImportError,
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        subprocess.CalledProcessError,
    ) as exc:
        print(json.dumps(dict(error=str(exc))) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    elif not args.quiet:
        print(f"Trained {result['trained_points']} Gaussians. Inspect {args.output}/report.json")
    return 0


def register(commands: argparse._SubParsersAction):
    p = commands.add_parser(
        "face-train", help="Reconstruct and train a static multi-view 3D Gaussian head"
    )
    p.add_argument("dataset", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument(
        "--holdout", nargs="+", required=True, help="Camera names reserved for evaluation"
    )
    p.add_argument("--credit", default="", help="Attribution displayed in the viewer and report")
    p.add_argument(
        "--sfm", action="store_true", help="Estimate a shared pinhole camera and poses with COLMAP"
    )
    for name, default in [
        ("width", 384),
        ("planes", 128),
        ("steps", 1800),
        ("points", 16000),
        ("hull-points", 0),
        ("max-points", 40000),
        ("seed", 42),
    ]:
        p.add_argument("--" + name, type=int, default=default)
    p.set_defaults(func=command)
