"""Fit the pinned Mint bob and realistic female bust to the canonical head."""

from __future__ import annotations

import numpy as np

from .gate import DATA


def _surface(vertices, triangles, count, seed):
    """Sample by surface area and build locally tangent covariance factors."""
    rng = np.random.default_rng(seed)
    tri = vertices[triangles]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(cross, axis=1)
    choice = rng.choice(len(area), count, p=area / area.sum())
    normal = cross[choice] / area[choice, None]
    uv = rng.random((count, 2))
    uv[uv.sum(1) > 1] = 1 - uv[uv.sum(1) > 1]
    points = np.einsum("ni,nij->nj", np.column_stack((1 - uv.sum(1), uv)), tri[choice])
    result = np.zeros((count, 25), "f")
    result[:, :3] = points
    result[:, 12] = 2.6
    return result, normal


def _axes(rows, n, guide, width, length, depth):
    tangent = np.cross(n, guide)
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-8)
    rows[:, 3:12] = np.stack(
        (tangent * width, np.cross(tangent, n) * length, n * depth), axis=2
    ).reshape(-1, 9)


def bob(vertices):
    with np.load(DATA / "bob.npz", allow_pickle=False) as mesh:
        rows, n = _surface(vertices, mesh["tri"], 29500, 17)
    x, h, z = rows[:, :3].T
    # The portrait already supplies the bangs. Retain the side locks, rounded
    # crown and nape from the Blender mesh without crossing the eyelids.
    rows = rows[(z < -0.005) | ((abs(x) > 0.078) & (z < 0.024)) | ((h > 0.066) & (z < 0.051))]
    x, h, z = rows[:, :3].T
    n = np.column_stack((x, (h - 0.027).clip(0) * 0.77, z + 0.042))
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 0.0001)
    phi = np.arctan2(x, -z - 0.042)
    flow = phi + 0.13 * np.sin(h * 15 + phi) + 0.07 * np.sin(phi * 3 + h * 11)
    stripe = (
        0.56
        + 0.09 * np.cos(35 * flow)
        + 0.13 * np.sin(112 * flow)
        + 0.16 * np.sin(197 * flow)
        + 0.12 * np.sin(271 * flow)
    )
    stripe *= 0.96 + 0.14 * np.sin(9 * phi + 19 * h)
    sheen = np.exp(-(((h - 0.083 + 0.014 * np.sin(3 * phi)) / 0.028) ** 2))
    light = np.clip(0.76 + 0.24 * n[:, 1] - 0.15 * n[:, 0], 0.3, 1.1)
    rows[:, 13:16] = (
        np.array([0.29, 0.169, 0.109]) * ((stripe + 0.36 * sheen) * light)[:, None] + 0.016
    )
    rows[:, 12] -= np.clip((z + 0.031) * 160, 0, 6) * np.clip((0.108 - h) / 0.038, 0.24, 1)
    guide = np.column_stack((0.11 * np.sin(flow * 4 + h * 13), np.ones(len(x)), h * 0.8))
    _axes(rows, n, guide, 0.00132, 0.0054, 0.0012)
    # Draw the loose side lock inward at the ear, preserving the nape length.
    rows[:, 0] = np.sign(x) * np.minimum(abs(x), 0.091 + 0.003 * np.cos(20 * h))
    rows[:, 1] *= 0.968
    return rows


def bust(fitted):
    with np.load(DATA / "female.npz", allow_pickle=False) as mesh:
        x, y, z = fitted.T
        vertices = np.column_stack((x, z - 1.53, -y - 0.092))
        tris = mesh["tri"]
        tris = tris[(vertices[tris, 1].max(1) < -0.12) & (vertices[tris, 1].min(1) > -0.30)]
        rows, n = _surface(vertices, tris, 17800, 29)
        cheek = np.column_stack((x, z - 1.508, (-y - 0.102) * 0.85))
        c = cheek[mesh["tri"]].mean(1)
        selected = (
            (c[:, 1] > -0.13)
            & (c[:, 1] < 0.029)
            & (c[:, 2] > -0.037)
            & ((abs(c[:, 0]) > 0.020) | (c[:, 1] < -0.067))
        )
        support, face_normal = _surface(cheek, mesh["tri"][selected], 4000, 49)
        # Follow the actual frontal bone under the fringe. The support is
        # recessed so the named eye and brow targets stay unobstructed.
        cap = (c[:, 1] > 0.042) & (c[:, 2] > 0.002)
        scalp, scalp_normal = _surface(cheek, mesh["tri"][cap], 2200, 55)
    x, h, z = rows[:, :3].T
    front = z > -0.08
    shirt = (abs(x) < (0.039 + (-h - 0.115) * 0.03)) & front
    sleeve = abs(x) > 0.153
    collar = (h > -0.141) & (h < -0.103)
    skin = h > -0.115
    fabric = np.where((shirt | sleeve | collar)[:, None], [0.94, 0.91, 0.88], [0.065, 0.104, 0.178])
    fabric[skin] = [0.78, 0.515, 0.38]
    light = np.clip(0.83 + 0.17 * (n @ np.array([-0.3, 0.75, 0.56])), 0.58, 1)
    rows[:, 13:16] = fabric * light[:, None]
    _axes(rows, n, [0.1, 1, 0.1], 0.004, 0.004, 0.0013)
    support[:, 13:16] = np.array([0.97, 0.704, 0.529]) * (0.92 + 0.08 * face_normal[:, 1, None])
    support[:, 12] = np.clip((0.01 - support[:, 1]) * 95, -2, 1.8)
    _axes(support, face_normal, [0.1, 1, 0.1], 0.003, 0.003, 0.0015)
    scalp[:, 13:16] = np.array([0.20, 0.111, 0.058]) * (0.84 + 0.16 * scalp_normal[:, 1, None])
    scalp[:, 12] = np.clip((scalp[:, 1] - 0.058) * 250, -6, 3)
    _axes(scalp, scalp_normal, [0.1, 1, 0.1], 0.0027, 0.0035, 0.0018)
    result = np.vstack([rows, support, scalp])
    result[:, 1] *= 0.968
    return result


def assemble(model, geometry):
    hair, body = bob(geometry["bob"]), bust(geometry["female"])
    model = model.copy()
    x, h, z = model[:, :3].T
    hair_band = np.clip((h + 0.135) / 0.034, 0, 1)
    model[:, 12] -= hair_band * np.clip((-z - 0.083) * 130, 0, 12)
    model[:, 0] *= 1 - 0.18 * hair_band * np.clip((abs(x) - 0.075) / 0.037, 0, 1)
    model[:, 12] -= (
        np.clip((abs(x) - 0.07) * 320, 0, 10) * np.clip((-z - 0.01) * 28, 0, 1) * hair_band
    )
    model[:, 2] = np.maximum(z, -0.126)
    model[:, 1] = np.minimum(h, 0.138)
    model[:, 1] *= 0.968
    model[:, 12] -= np.clip((-h - 0.13) * 160, 0, 10) * np.clip((abs(x) - 0.045) * 20, 0, 1)
    model[(abs(x) > 0.075) & (h < -0.115), 12] = -12

    # Portrait splats remain attached to their original expression targets.
    # Behind the face the fitted templates provide independent occlusion.
    parts = {}
    start = len(model)
    for name, cloud in [("bob", hair), ("female", body)]:
        parts[name] = (start, start + len(cloud))
        start += len(cloud)
    return np.vstack((model, hair, body)), parts


def measure(model, parts, raster, cameras, geometry):
    """Recreate each pinned contribution and measure its visible pixel footprint."""
    import hashlib

    from .multiview import View

    result = {}
    for name, source, view in [("bob", bob, "yaw+180"), ("female", bust, "front")]:
        start, end = parts[name]
        block = model[start:end]
        if not np.array_equal(block, source(geometry[name])):
            raise ValueError(f"Changed template geometry: {name}")
        camera = cameras[view]
        v = View(
            view,
            np.zeros((512, 512, 4), "f"),
            np.array(camera["K"]),
            np.array(camera["R"]),
            np.array(camera["centre"]),
            "",
        )
        full = raster.render(model, v)[0]
        omitted = raster.render(np.vstack((model[:start], model[end:])), v)[0]
        difference = np.max(abs(full - omitted), axis=2)
        result[name] = dict(
            start=start,
            points=len(block),
            opaque=int((block[:, 12] > 0).sum()),
            pixels=int((difference > 1 / 255).sum()),
            camera=view,
            block_sha256=hashlib.sha256(block.tobytes()).hexdigest(),
        )
    return result
