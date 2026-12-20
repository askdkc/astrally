"""Project evaluated hands at the world wrist and camera, only on drawing guides."""

from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

from astrally.movie.project import read_json, sha256

from .projection import edges, raster


def bind_guides(bindings, scene, count, inputs):
    """One held pose or a contiguous, one-to-one sequence of display samples."""
    tracks = {}
    for joint, side, source in bindings:
        if (
            side not in ("l", "r")
            or joint in tracks
            or joint not in scene.nodes
            or sum(joint in actor.joints for actor in scene.characters.values()) != 1
        ):
            raise ValueError(f"Expected unique character wrist and l/r side: {joint}")
        manifest = Path(source)
        inputs[manifest] = sha256(manifest)
        report = read_json(manifest)
        settings = report["settings"]
        if report["version"] != "astrally.hand-review/1" or not settings.get("guide_mesh"):
            raise ValueError("Use hand review --guide-mesh for the drawing reference")
        expected = settings["frames"]
        samples = [row["frame"] for row in report["reviews"] if row["side"] == side]
        if side not in settings["sides"] or (
            len(samples) != 1 if expected is None else samples != expected
        ):
            raise ValueError("Incomplete hand frame coverage")
        series = []
        for item in report["reviews"]:
            if item["side"] != side:
                continue
            frame = item["frame"]
            if type(frame) is not int or (series and frame != series[-1][0] + 1):
                raise ValueError("Expected continuous Blender hand samples")
            folder = manifest.parent / f"{frame:06}" / side
            detail = folder / "review.json"
            if folder.resolve().parent.parent != manifest.parent.resolve():
                raise ValueError("Hand evidence outside review")
            inputs[detail] = sha256(detail)
            hand = read_json(detail)
            if (
                hand["frame"] != frame
                or hand["side"] != side
                or hand["blend_sha256"] != settings["blend_sha256"]
                or hand["body"] != settings["body"]
                or any(
                    hand[k + "_review"] != "passed"
                    for k in (
                        "rig",
                        "bone_length",
                        "joint_connection",
                        "bone_containment",
                        "self_collision",
                    )
                )
                or hand["joint_axis_review"] == "flagged"
                or (settings["props"] and hand["prop_collision_review"] != "passed")
            ):
                raise ValueError(f"Unresolved hand geometry or inconsistent record at {frame}")
            mesh = folder / "guide.npz"
            inputs[mesh] = sha256(mesh)
            if inputs[mesh] != hand["guide_mesh_sha256"]:
                raise ValueError(f"Hand mesh changed at {frame}")
            series.append(
                (
                    frame,
                    mesh,
                    dict(
                        side=side,
                        source_frame=frame,
                        blend_sha256=hand["blend_sha256"],
                        review_sha256=inputs[detail],
                        mesh_sha256=inputs[mesh],
                        artwork_review="pending",
                    ),
                )
            )
        if len(series) not in (1, count):
            raise ValueError("Use one held hand or one sample per display frame")
        tracks[joint] = series
    return tracks


def project_guides(canvas, tracks, row, index):
    """Combine all explicit hands and their props in the same perspective depth buffer."""
    from astrally.direct.world import project

    projection = np.asarray(row["projection"])
    vertices, faces, labels = [], [], []
    offset = 0
    row["hand_guides"] = {}
    for joint, series in tracks.items():
        _, path, record = series[0 if len(series) == 1 else index]
        pose = np.asarray(row["nodes"][joint])
        with np.load(path, allow_pickle=False) as data:
            points, triangles, ids, joints = (
                data[k] for k in ("vertices", "faces", "ids", "joints")
            )
        if (
            points.ndim != 2
            or points.shape[1] != 3
            or triangles.shape != (len(ids), 3)
            or not len(ids)
            or triangles.dtype.kind not in "iu"
            or ids.ndim != 1
            or triangles.min() < 0
            or triangles.max() >= len(points)
            or joints.shape != (21, 3)
            or np.any(joints[0] != 0)
        ):
            raise ValueError("Invalid hand guide topology")
        xyz = np.vstack((points, joints)) @ pose[:, :3].T + pose[:, 3]
        screen = project(xyz, projection, row["frame"])
        row["hand_guides"][joint] = dict(**record, joints_xy_depth=screen[-21:].tolist())
        vertices.append(screen[:-21])
        faces.append(triangles + offset)
        labels.append(ids)
        offset += len(points)
    points = np.concatenate(vertices)
    points[:, :2] *= 2
    depth, _, _ = raster(
        points,
        np.concatenate(faces),
        np.concatenate(labels),
        (2 * canvas.height, 2 * canvas.width),
        perspective=True,
    )
    ink = edges(depth, max(3, canvas.width / 480))
    layer = Image.new("RGBA", canvas.size, "#159c98")
    layer.putalpha(ImageChops.invert(ink).resize(canvas.size, Image.Resampling.LANCZOS))
    canvas.alpha_composite(layer)
