"""Rasterize the saved multi-part Blender export, with one fixed camera per scale."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from astrally.direct.mesh_scan import surface


def geometry(path, *, expected_maps=None):
    import trimesh

    scene = trimesh.load_scene(path, process=False)
    positions, normal, triangles, colors = [], [], [], []
    regions = []
    coordinates, textures, slots = [], {}, []
    count = 0
    for name in scene.graph.nodes_geometry:
        matrix, key = scene.graph[name]
        m = scene.geometry[key]
        color = m.visual.material.baseColorFactor
        if color is None:  # glTF omits the default white factor.
            color = np.full(4, 255)
        texture = m.visual.material.baseColorTexture
        slot = -1
        uv = np.zeros((len(m.vertices), 2), dtype="f")
        if texture is not None:
            uv = m.visual.uv
            if (
                uv is None
                or not np.isfinite(uv).all()
                or np.ptp(uv, axis=0).min() < 1e-6
                or uv.min() < -1e-6
                or uv.max() > 1.000001
            ):
                raise ValueError(f"Missing or invalid texture coordinates in {key}")
            label = m.visual.material.name
            rgb = np.asarray(texture.convert("RGB"))
            if label in textures and not np.array_equal(textures[label], rgb):
                raise ValueError(f"Conflicting images for {label}")
            if label not in textures:
                textures[label] = rgb
                if expected_maps is not None:
                    filename = f"{label}.png"
                    if filename not in expected_maps or filename != Path(filename).name:
                        raise ValueError(f"Unexpected embedded image for {key}")
                    with Image.open(
                        path.parent / "textures" / filename, formats=["PNG"]
                    ) as external:
                        if not np.array_equal(rgb, np.asarray(external.convert("RGB"))):
                            raise ValueError(f"Embedded pixels differ for {label}")
            slot = list(textures).index(label)
        coordinates.append(uv)
        slots.append(np.full(len(m.faces), slot, dtype=np.int32))
        if not np.isfinite(m.vertices).all() or len(m.faces) == 0:
            raise ValueError(f"Unsupported material or geometry in {key}")
        positions.append(trimesh.transform_points(m.vertices, matrix))
        normal.append(m.vertex_normals @ np.linalg.inv(matrix[:3, :3]))
        triangles.append(m.faces + count)
        colors.append(np.tile((color[:3] / 255.0) ** (1 / 2.2), (len(m.faces), 1)))
        # A small label plane suffices to catch detached ink visible behind the temple.
        region = next(
            (
                i
                for i, prefix in enumerate(
                    (
                        "Pupil.",
                        "Sclera.",
                        "Lash.",
                        "Upper liner",
                        "Lower lid",
                        "Groom",
                        "Head •",
                        "Neck",
                        "Outsole",
                        "Skin",
                    ),
                    1,
                )
                if key.startswith(prefix)
            ),
            0,
        )
        regions.append(np.full(len(m.faces), region, dtype=np.uint8))
        count += len(m.vertices)
    if expected_maps is not None and {f"{name}.png" for name in textures} != set(expected_maps):
        raise ValueError("Missing embedded texture")
    if not positions:
        raise ValueError("No visible geometry")
    return (
        *[np.vstack(a) for a in (positions, normal, triangles, colors)],
        np.concatenate(regions),
        (np.vstack(coordinates), np.concatenate(slots), list(textures.values())),
    )


def sample_texture(rgb, uv):
    """Bilinear, repeating base color. Trimesh exposes bottom-origin UVs."""
    height, width = rgb.shape[:2]
    xy = uv * [width, -height] - 0.5
    ij = np.floor(xy).astype(np.int64)
    t = xy - ij
    x, y = ij[:, 0] % width, ij[:, 1] % height
    x1, y1 = (x + 1) % width, (y + 1) % height
    u, v = t[:, :1], t[:, 1:]
    low = (1 - u) * rgb[y, x] + u * rgb[y, x1]
    high = (1 - u) * rgb[y1, x] + u * rgb[y1, x1]
    return (1 - v) * low + v * high


def render(model, yaw, *, face=False, center=1.595, clay=False, tilt=0, resolution=1024):
    xyz, normals, faces, palette, regions, mapping = model
    h = resolution
    w = h if face else h // 2
    scale = h / (0.38 if face else 1.96)
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    u, v = np.cos(np.radians(tilt)), np.sin(np.radians(tilt))
    rotation = np.array([[1, 0, 0], [0, u, -v], [0, v, u]]) @ np.array(
        [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    )
    pos = np.einsum("ij,kj->ki", rotation, xyz - [0, center if face else 0.87, 0])
    pixel = pos[:, :2] * [scale, -scale] + [w / 2, h / 2]
    result = surface(pixel[faces], -pos[:, 2], faces, w, h, False)
    if result is None:
        raise RuntimeError("Astrally CPU mesh rasterizer unavailable")
    owners, weights = result
    hit = owners >= 0
    if not hit.any():
        raise ValueError("Empty model capture")
    img = np.full((h * w, 3), 247, np.uint8)
    ids = owners[hit]
    visible = np.bincount(regions[ids], minlength=11)
    if face and yaw in (135, 180, 225) and visible[1:6].sum():
        raise ValueError(f"Eye layers visible through rear contour at {yaw} degrees")
    if face and (not visible[6] or not visible[7]):
        raise ValueError(f"Missing hair or head at {yaw} degrees")
    if not face and (not visible[9] or not visible[10]):
        raise ValueError(f"Missing shoes or skin at {yaw} degrees")
    if face and yaw in (90, 270):
        # These two designs have visible profile eyes. A flat temple can
        # satisfy rear occlusion by collapsing the eye to a thin line.
        ocular = np.isin(regions[ids], [1, 2])
        cols = np.flatnonzero(hit)[ocular] % w
        if not visible[1] or not len(cols) or np.ptp(cols) < w * 0.02:
            raise ValueError(f"Collapsed profile eye at {yaw} degrees")
    if face and yaw == 0 and (not visible[1] or not visible[2]):
        raise ValueError("Missing pupil or sclera in front view")
    normal = np.einsum("ij,ijk->ik", weights.reshape(-1, 3)[hit], normals[faces[ids]])
    light = rotation.T @ [-0.44, 0.54, 0.71]
    diffuse = (normal * light).sum(axis=1)
    shade = 0.79 + 0.17 * np.clip((diffuse + 0.08) * 6, 0, 1) + 0.085 * np.maximum(diffuse, 0)
    if clay:
        rgb = np.array([167, 190, 209]) * (0.55 + 0.55 * np.maximum(diffuse[:, None], 0))
    else:
        rgb = 255 * palette[ids] * shade[:, None]
        uv, slots, textures = mapping
        if textures:
            selected = slots[ids]
            bary = weights.reshape(-1, 3)[hit]
            for slot in np.unique(selected):
                if slot < 0:
                    continue
                idx = np.flatnonzero(selected == slot)
                coords = np.einsum("ij,ijk->ik", bary[idx], uv[faces[ids[idx]]])
                rgb[idx] *= sample_texture(textures[slot], coords) / 255
    img[hit] = np.clip(rgb, 0, 255)
    return Image.fromarray(img.reshape(h, w, 3))


def capture(out, center, *, verify=False, expected_maps=None):
    def output(image, path):
        if verify:
            with Image.open(path) as previous:
                if not np.array_equal(np.asarray(image), np.asarray(previous)):
                    raise ValueError(f"Capture does not match the saved mesh: {path.name}")
        else:
            image.save(path)

    model = geometry(out / "look.glb", expected_maps=expected_maps)
    for framing in ("head", "body"):
        folder = out / framing
        if not verify:
            folder.mkdir()
        for angle in range(0, 360, 45):
            im = render(model, angle, face=framing == "head", center=center, resolution=1536)
            output(
                im.resize((1024 if framing == "head" else 512, 1024), Image.Resampling.LANCZOS),
                folder / f"{angle:03d}.png",
            )
    for angle in (0, 90, 270, 315):
        output(
            render(model, angle, clay=True, face=True, center=center),
            out / f"neutral-{angle:03d}.png",
        )
