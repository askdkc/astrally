"""Paired, upright standing pose correction of saved ViT-H studies."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from astrally.movie.project import sha256

from .body_benchmark import AXES, render
from .sam3d import MHR, SOURCE, check_weights


def read_study(folder, image, model):
    report = json.loads((folder / "report.json").read_text())
    p = report["provenance"]
    raw = folder / "prediction.npz"
    if (
        p["engine"] != "sam-3d-body"
        or p["variant"] != "vith"
        or p["source_sha256"] != SOURCE
        or p["mhr_sha256"] != MHR
        or p["checkpoint_sha256"] != model["checkpoint_sha256"]
        or sha256(raw) != p["raw_sha256"]
        or sha256(image) != report["sha256"]["source"]
        or sha256(folder / "body.glb") != report["sha256"]["glb"]
    ):
        raise ValueError(f"Changed source or incompatible ViT-H study in {folder}")
    with np.load(raw, allow_pickle=False) as data:
        for k, shape in (
            ("pred_keypoints_3d", (70, 3)),
            ("pred_vertices", (18439, 3)),
            ("shape_params", (45,)),
            ("mhr_model_params", (204,)),
        ):
            if data[k].shape != shape or not np.isfinite(data[k]).all():
                raise ValueError(f"Invalid {k} in {raw}")
    return report


def transfer_texture(source, original, corrected, path):
    """Recover exact corner correspondence including UV seams, without nearest neighbours."""
    import trimesh

    textured = trimesh.load_mesh(source, process=False)
    if (
        not hasattr(textured.visual, "uv")
        or textured.visual.uv is None
        or not np.array_equal(textured.triangles, original.triangles)
    ):
        raise ValueError("Expected a textured export of the front study in original face order")
    ids = np.full(len(textured.vertices), -1, dtype=int)
    ids[textured.faces] = original.faces
    if np.any(ids < 0) or not np.array_equal(ids[textured.faces], original.faces):
        raise ValueError("Ambiguous UV seam correspondence")
    textured.vertices = corrected.vertices[ids]
    textured.vertex_normals = corrected.vertex_normals[ids]
    textured.export(path)
    reopened = trimesh.load_mesh(path, process=False)
    if (
        not np.array_equal(reopened.triangles, corrected.triangles)
        or not np.allclose(textured.visual.uv, reopened.visual.uv, atol=1e-6)
        or not np.array_equal(
            np.asarray(textured.visual.material.baseColorTexture),
            np.asarray(reopened.visual.material.baseColorTexture),
        )
    ):
        raise ValueError("Changed geometry or texture in the exported GLB")


def write_result(args, front, oblique):
    import trimesh

    with np.load(args.out / "pose.npz", allow_pickle=False) as data:
        vertices = data["pred_vertices"] * AXES
        faces = data["faces"]
        if not np.isfinite(vertices).all() or not np.isfinite(data["pred_keypoints_3d"]).all():
            raise ValueError("Non-finite MHR result")
        original = trimesh.load_mesh(args.front / "body.glb", process=False)
        if not np.array_equal(original.faces, faces):
            raise ValueError("Unexpected input topology")
        mesh = trimesh.Trimesh(vertices, faces, process=False)
        path = args.out / "body.glb"
        mesh.export(path)
        saved = trimesh.load_mesh(path, process=False)
        if (
            not np.array_equal(saved.vertices, vertices)
            or not np.array_equal(saved.faces, faces)
            or not saved.is_watertight
            or not saved.is_winding_consistent
            or np.any(saved.area_faces <= 0)
        ):
            raise ValueError("Failed corrected mesh round trip")
        fields = (
            "ear_cm",
            "eye_height_cm",
            "trunk_cm",
            "ankle_cm",
            "knee_deg",
            "forward_bend",
            "ankle_width",
            "yaw_deg",
        )
        measurements = {
            name: {k: data[k][i].tolist() for k in fields}
            for i, name in enumerate(("front", "oblique", "corrected"))
        }
        report = dict(
            version="astrally.posture-fix/1",
            diagnostic_only=True,
            sources=[
                dict(
                    image_sha256=r["sha256"]["source"],
                    prediction_sha256=r["provenance"]["raw_sha256"],
                )
                for r in (front, oblique)
            ],
            model=front["provenance"]["checkpoint_sha256"],
            parameters_rad=dict(
                zip(data["changed"].tolist(), data["delta_rad"].tolist(), strict=True)
            ),
            measurements=measurements,
            contact_heights_cm=data["soles_cm"].tolist(),
            pose_sha256=sha256(args.out / "pose.npz"),
            glb_sha256=sha256(path),
        )
        if args.textured:
            transfer_texture(args.textured, original, saved, args.out / "anime.glb")
            report.update(
                texture_source_sha256=sha256(args.textured),
                textured_glb_sha256=sha256(args.out / "anime.glb"),
            )
        # Both views inspect the same two meshes, rotated about their shared root.
        for label, ref, angle in (
            ("front", front, 0.0),
            ("oblique", oblique, data["heading_delta_deg"]),
        ):
            co, si = np.cos(np.radians(angle)), np.sin(np.radians(angle))
            rot = np.array([[co, 0, si], [0, 1, 0], [-si, 0, co]])
            cam = ref["camera"]
            size = tuple(ref["resolution"])
            for tag, body in (("before", original), ("after", saved)):
                v = np.einsum("ij,kj->ki", rot, body.vertices) * AXES
                image, _ = render(v, faces, cam["translation_xyz"], cam["focal_px"], size)
                image.save(args.out / f"{label}-{tag}.png")
        report["oblique_rotation_deg"] = data["heading_delta_deg"].item()
    (args.out / "report.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
    return report


def execute(args):
    from astrally.face.workflow import preflight

    if args.out.exists():
        raise ValueError("Choose a new output directory")
    model = check_weights(args.weights)
    if model["variant"] != "vith":
        raise ValueError("The standing-pair solver expects ViT-H weights")
    front = read_study(args.front, args.front_art, model)
    oblique = read_study(args.oblique, args.oblique_art, model)
    if front["sha256"]["source"] == oblique["sha256"]["source"]:
        raise ValueError("Expected two distinct images")
    check = preflight(args.front.resolve(), args.profile)
    args.out.mkdir(parents=True)
    (args.out / "preflight.json").write_text(json.dumps(check, indent=2))
    subprocess.run(
        [
            args.home / ".venv/bin/python",
            "-I",
            "-B",
            Path(__file__).with_name("_posture_worker.py"),
            args.weights,
            args.front / "prediction.npz",
            args.oblique / "prediction.npz",
            args.out / "pose.npz",
        ],
        check=True,
        env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"},
    )
    return write_result(args, front, oblique)


def command(args):
    try:
        result = execute(args)
        print(json.dumps(result) if args.json else args.out / "report.json")
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"posture-fix: {exc}", file=sys.stderr)
        return 2


def register(commands):
    p = commands.add_parser(
        "posture-fix", help="Correct a standing ViT-H pose from front and oblique studies"
    )
    p.set_defaults(func=command)
    p.add_argument("front", type=Path, help="Front sam-3d-body result directory")
    p.add_argument("oblique", type=Path, help="Oblique result of the same subject and stance")
    p.add_argument("--front-art", type=Path, required=True)
    p.add_argument("--oblique-art", type=Path, required=True)
    p.add_argument("--textured", type=Path, help="Optional matching front GLB with UV seams")
    p.add_argument("--home", type=Path, required=True, help="SAM checkout with its own .venv")
    p.add_argument("--weights", type=Path, required=True, help="ViT-H checkpoint directory")
    p.add_argument("--profile", choices=["portrait", "female-bob"], default="portrait")
    p.add_argument("-o", "--out", type=Path, required=True)
