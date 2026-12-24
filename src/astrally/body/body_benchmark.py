"""Score a reopened body mesh in the original camera. Never align it to the answers."""

from __future__ import annotations

import json

import numpy as np
from PIL import Image, ImageDraw

from astrally.hand.projection import raster
from astrally.movie.project import sha256

# Camera axes (right, down, away) to glTF (right, up, towards).
AXES = np.array([1, -1, -1])


def measure(mask, predicted, points, reference):
    report = {}
    if mask is not None:
        if mask.shape != predicted.shape or not mask.any() or mask.all():
            raise ValueError("Expected a nonempty foreground and background at image resolution")
        overlap = int((mask & predicted).sum())
        report.update(
            iou=overlap / int((mask | predicted).sum()),
            precision=overlap / max(1, int(predicted.sum())),
            recall=overlap / int(mask.sum()),
        )
    if reference is not None:
        if mask is None or not isinstance(reference, dict) or reference.keys() != points.keys():
            raise ValueError("Scoring joints requires a mask and all 12 named landmarks")
        xy = np.asarray([reference[k] for k in points], dtype=float)
        if (
            xy.shape != (12, 2)
            or not np.isfinite(xy).all()
            or (xy < 0).any()
            or (xy >= mask.shape[::-1]).any()
        ):
            raise ValueError("Joint centers must be finite pixel coordinates inside the frame")
        errors = np.linalg.norm(xy - list(points.values()), axis=1)
        height = int(np.ptp(np.nonzero(mask)[0])) + 1
        report.update(
            joint_error_px=dict(zip(points, errors.tolist(), strict=True)),
            mean_joint_error_px=float(errors.mean()),
            height_px=height,
            pck_05=float((errors <= height * 0.05).mean()),
        )
    return report


def render(vertices, faces, translation, focal, size):
    camera = vertices + translation
    if (camera[:, 2] <= 0.001).any():
        raise ValueError("Body intersects the camera plane")
    screen = camera.copy()
    screen[:, :2] = camera[:, :2] * focal / camera[:, 2:] + np.array(size) / 2
    owners = np.full(size[::-1], -1, dtype=np.int32)
    raster(
        screen,
        faces,
        np.ones(len(faces), np.uint8),
        owners.shape,
        owners,
        np.arange(len(faces)),
        perspective=True,
    )
    visible = owners >= 0
    a, b, c = vertices[faces].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    normals /= np.maximum(1e-12, np.linalg.norm(normals, axis=1, keepdims=True))
    light = np.maximum(0, np.sum(normals * [-0.42, -0.54, -0.72], axis=1))
    colors = np.array([46, 63, 84]) + light[:, None] * [157, 162, 157]
    pixels = np.full((*owners.shape, 3), 250, np.uint8)
    pixels[visible] = colors[owners[visible]]
    return Image.fromarray(pixels), visible


def export_study(
    out, source, mask_path, landmarks_path, vertices, faces, translation, focal, points, provenance
):
    import trimesh

    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces)
    translation = np.asarray(translation, dtype=float)
    if (
        vertices.ndim != 2
        or vertices.shape[1] != 3
        or not np.isfinite(vertices).all()
        or faces.ndim != 2
        or faces.shape[1] != 3
        or faces.dtype.kind not in "iu"
        or not len(faces)
        or faces.min() < 0
        or faces.max() >= len(vertices)
        or translation.shape != (3,)
        or not np.isfinite(translation).all()
        or not np.isfinite(focal)
        or focal <= 0
    ):
        raise ValueError("Invalid body mesh or camera")
    path = out / "body.glb"
    mesh = trimesh.Trimesh(vertices * AXES, faces, process=False)
    mesh.export(path)
    saved = trimesh.load_mesh(path, process=False)
    if not np.array_equal(saved.faces, faces) or not np.array_equal(
        saved.vertices, mesh.vertices.astype("f4")
    ):
        raise ValueError("GLB round trip changed topology or coordinates")
    vertices = np.asarray(saved.vertices) * AXES
    with Image.open(source) as image:
        size = image.size
        overlay = image.convert("RGB")
    clay, silhouette = render(vertices, faces, translation, focal, size)
    clay.save(out / "clay.png")
    Image.fromarray(silhouette).save(out / "projection.png")
    mask = reference = None
    hashes = {"source": sha256(source), "glb": sha256(path)}
    if mask_path:
        with Image.open(mask_path) as image:
            mask = np.asarray(image.convert("L")) >= 128
        hashes["mask"] = sha256(mask_path)
    if landmarks_path:
        reference = json.loads(landmarks_path.read_text())
        hashes["landmarks"] = sha256(landmarks_path)
    scores = measure(mask, silhouette, points, reference)
    if mask is not None:
        diff = np.full((*mask.shape, 3), 250, np.uint8)
        diff[mask & silhouette] = [47, 64, 86]
        diff[mask & ~silhouette] = [243, 107, 58]
        diff[~mask & silhouette] = [36, 168, 188]
        Image.fromarray(diff).save(out / "difference.png")
    draw = ImageDraw.Draw(overlay)
    for k, (x, y) in points.items():
        if reference is not None:
            u, v = reference[k]
            draw.line([x, y, u, v], "black", width=2)
            draw.ellipse([u - 6, v - 6, u + 6, v + 6], fill="#ff7043", outline="black")
        draw.ellipse([x - 5, y - 5, x + 5, y + 5], fill="#28e0ff", outline="black")
    overlay.save(out / "joints.png")
    report = dict(
        version="astrally.body-study/1",
        diagnostic_only=True,
        provenance=provenance,
        sha256=hashes,
        resolution=size,
        vertices=len(vertices),
        triangles=len(faces),
        camera=dict(
            translation_xyz=translation.tolist(),
            focal_px=focal,
            principal_px=(np.array(size) / 2).tolist(),
            glb_to_camera_axes=AXES.tolist(),
        ),
        joints_px={k: list(map(float, v)) for k, v in points.items()},
        metrics=scores,
    )
    (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
