"""Scalp parting, lateral sections, nape and free locks for the design gateway."""

import bpy
import numpy as np
from _design_face import groom, material, smooth
from mathutils import Vector


def spline(knots, count=36):
    p = np.asarray(knots)
    p = np.concatenate([p[:1], p, p[-1:]])
    pos = np.linspace(0, len(p) - 3, count)
    i = np.minimum(pos.astype(int), len(p) - 4)
    u = (pos - i)[:, None]
    a, b, c, d = p[i], p[i + 1], p[i + 2], p[i + 3]
    return b + 0.5 * u * ((c - a) + u * ((2 * a - 5 * b + 4 * c - d) + u * (3 * b - a - 3 * c + d)))


def hairstyle(body, style):
    rng = np.random.default_rng(351)
    hair = style["hair"]
    if hair == "short":
        return cropped(body, style)
    lift = style["volume"]
    part = style["part"]
    dark = material("Hair · blue black", (0.012, 0.008, 0.012), 0.36)
    satin = material("Hair · mulberry", (0.026, 0.014, 0.019), 0.41)
    silk = material("Hair · specular filaments", (0.052, 0.029, 0.021), 0.37)
    for m in [dark, satin, silk]:
        node = m.node_tree.nodes["Principled BSDF"]
        node.inputs["Specular IOR Level"].default_value = 0.29
    # Close the hairline and nape with an independently editable undercoat.
    verts = []
    faces = []
    nr = 96
    for k, f in enumerate(np.linspace(0.003, 1, 32)):
        for j, a in enumerate(np.arange(nr) * 2 * np.pi / nr):
            b = f * (1.68 - 0.79 * np.cos(a) + 0.05 * np.cos(3 * a))
            verts.append(
                (
                    0.082 * np.sin(a) * np.sin(b),
                    -0.046 - 0.101 * np.cos(a) * np.sin(b),
                    1.536 + 0.113 * np.cos(b),
                )
            )
            if k:
                index = nr * k + j
                nxt = nr * k + (j + 1) % nr
                faces.append([index - nr, index, nxt, nxt - nr])
    mesh = bpy.data.meshes.new("Hairline")
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new("Scalp · foundation", mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(dark)
    smooth(obj)
    ref = body.evaluated_get(bpy.context.evaluated_depsgraph_get())

    def root(x, y):
        hit, v, _, _ = ref.ray_cast(Vector([x * 0.001, y * 0.001, 1.76]), Vector([0, 0, -1]))
        if not hit:
            raise ValueError("No scalp beneath guide")
        return np.array(v) * 1000

    for side in [-1, 1]:
        strands = []
        loose = []
        for k in range(265):
            u = (k + rng.uniform()) / 265
            a = -1.15 + 2.65 * u
            angle = side * np.sin(np.linspace(0, 1, 36) * np.pi)
            depth = -46 + 101 * np.sin(a)
            rim = 5 * np.sin(19 * u) + rng.normal(0, 3)
            origin = root(part + side * rng.uniform(0.2, 9), np.clip(-110 + 137 * u, -116, 27))
            envelope = lift + rim
            t = np.linspace(0, np.pi / 2, 14)
            x = part * np.cos(t) + side * (86 + envelope) * np.sin(t)
            y = depth + (origin[1] - depth) * np.cos(t) ** 2
            z = 1537 + np.sqrt(np.maximum(0.15, 1 - ((y + 46) / 114) ** 2)) * (
                118 + envelope
            ) * np.cos(t)
            start = np.stack([x, y, z], axis=1)
            start[0] = origin
            if hair in ("bun", "pony"):
                end = [
                    [side * 81, depth * 0.56 + 14, 1539],
                    [side * 56, 35, 1556],
                    [side * 25, 62, 1572],
                    [0, 78, 1578],
                ]
                if hair == "pony":
                    end += [
                        [side * 22, 98, 1530],
                        [side * 28, 112, 1420],
                        [side * 44, 135, 1250 + rim * 4],
                    ]
            else:
                length = {"short": 1460, "bob": 1428, "long": 1175}.get(hair, 1430)
                length += rim * 2 + np.sin(u * 14) * 7
                if u < 0.18:
                    length += 25
                dx = side * (88 + envelope)
                end = [
                    [dx, depth, 1500],
                    [dx * 0.98, depth + 5, (1500 + length) / 2],
                    [dx * 0.86, depth + 9, length + 13],
                    [dx * 0.78, depth + 9, length],
                ]
                if hair == "long":
                    end = [
                        [dx, depth, 1470],
                        [dx * 1.18, depth - 15, 1390],
                        [dx * 1.4, depth * 1.6 - 70, 1310],
                        [dx * 1.15, depth - 115, length],
                    ]
            line = spline([*start, *end])
            # Move fibers at the temples behind the brow rather than across the eye.
            line[:, 0] += angle * (2.3 * np.sin(17 * u) + rng.normal())
            line[:, 1] += angle * 2.4 * np.sin(u * 23)
            strands.append(line)
        for _ in range(55):
            f = rng.uniform(0, 1)
            origin = root(part + side * (4 + f * 25), -109 + f * 17)
            x = side * (61 + f * 14)
            line = spline(
                [
                    origin,
                    [part + side * 26, -133, 1620 + lift + f * 4],
                    [side * 48, -142 + f * 8, 1585 + f * 13],
                    [x, -132 + f * 13, 1550],
                    [x * 0.94, -114 + f * 6, 1505],
                    [x * 0.82, -116 + f * 20, 1460 - 45 * f],
                ]
            )
            phase = rng.uniform(0, 2 * np.pi)
            line[:, 0] += np.linspace(0, 1, 36) ** 1.2 * (4 * np.sin(phase + np.linspace(0, 9, 36)))
            loose.append(line)
        suffix = "L" if side > 0 else "R"
        for k, (m, rows, n, rad) in enumerate(
            [
                (dark, strands[0::2], 40, 0.133),
                (satin, strands[1::2], 26, 0.108),
                (silk, strands[::9], 7, 0.064),
                (dark, loose, 6, 0.078),
            ]
        ):
            groom(
                f"Locks.{suffix}.{k}",
                rows,
                "bob" if hair == "bob" else "straight_long",
                m,
                rad,
                1,
                n,
            )
    if style["fringe"] != "open":
        full = style["fringe"] == "straight"
        guides = []
        for _ in range(160 if full else 48):
            u = rng.uniform(-1, 1)
            x = 52 * u if full else part - 18 + 29 * u
            root_x = 0.50 * x + 0.50 * part
            start = root(root_x, -70)
            depth = -151 + 12 * u * u + rng.normal(0, 2)
            height = (1555 if full else 1535) + rng.normal(0, 2.3) + 5 * abs(u)
            guides.append(
                spline(
                    [
                        start,
                        [root_x, -98, 1642 + lift * 0.55],
                        [x * 0.82 + part * 0.18, -134 + 7 * u * u, 1612],
                        [x * 0.92, depth - 2, 1578],
                        [x, depth, height],
                    ]
                )
            )
        groom("Fringe", guides, "bob", dark, 0.094, 0.8, 24 if full else 5)
    # Cover the back centerline from the crown down, without flattening the side sections.
    tracks = []
    for _ in range(205):
        u = rng.uniform(-1, 1)
        x = 72 * u
        z = 1431 + rng.normal(0, 8) if hair != "long" else 1160 + rng.normal(0, 30)
        rear = 63 - 38 * u * u + rng.normal(0, 3)
        start = root(u * 24, 16)
        if hair in ("bun", "pony"):
            end = [[x, rear, 1540], [u * 30, 66, 1560], [0, 80, 1575]]
        else:
            end = [[x, rear, 1520], [x * 0.98, rear - 4, 1475], [x * 0.78, rear - 9, z]]
            if hair == "long":
                end = [[x, rear, 1520], [x, 68, 1420], [x * 1.2, 136, 1300], [x * 1.14, 140, z]]
        tracks.append(
            spline([start, [x * 0.52, 34, 1621 + lift], [x * 0.84, rear - 4, 1580], *end])
        )
    groom("Occipital fall", tracks, "straight_long", dark, 0.128, 1, 42)
    if hair == "bun":
        coil = []
        for i in range(260):
            phase = 2 * np.pi * i / 260
            t = np.linspace(0, 2.7 * np.pi, 48)
            r = 41 + 17 * np.cos(phase) + rng.normal(0, 1.6)
            coil.append(
                np.stack([r * np.cos(t), 68 + 20 * np.sin(phase) + t * 4, 1600 + r * np.sin(t)], 1)
            )
        groom("Crown · chignon", coil, "wavy", satin, 0.118, 0.85, 28)


def cropped(body, style):
    """Generate short curved guides on a sampled scalp with a swept front section."""
    rng = np.random.default_rng(722)
    ref = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    center = np.array([0.0, -46.0, 1530.0])
    scale = np.array([76.0, 96.0, 112.0])
    n = 144
    step = 0.023

    def direction(a, b):
        return np.stack([np.sin(a) * np.sin(b), -np.cos(a) * np.sin(b), np.cos(b)], axis=-1)

    # Only the cranial arc is sampled. The lower edge turns above the pinna.
    def limit(a):
        return np.interp(
            abs(a),
            [0, 0.35, 0.68, 0.91, 1.02, 1.17, 1.52, 1.83, 2.2, 2.65, np.pi],
            [1.03, 1.08, 1.20, 1.36, 1.51, 1.43, 1.36, 1.48, 1.95, 2.22, 2.30],
        )

    def ray(v):
        origin = Vector((center + 2 * v) * 0.001)
        hit, p, _, _ = ref.ray_cast(origin, Vector(-v))
        if not hit:
            raise ValueError("Invalid scalp attachment")
        return np.array(p) * 1000

    def norm(v):
        return np.linalg.norm(v, axis=-1, keepdims=True)

    az = np.arange(n) * 2 * np.pi / n - np.pi
    aa, bb = np.meshgrid(az, np.arange(109) * step)
    unit = direction(aa, bb) * scale
    field = np.array([[np.linalg.norm(ray(v) - center) for v in row] for row in unit])

    def surface(v, height):
        a = (np.arctan2(v[..., 0], -v[..., 1]) + np.pi) * n / (2 * np.pi)
        b = np.arccos(np.clip(v[..., 2] / norm(v)[..., 0], -1, 1)) / step
        b = np.clip(b, 0, len(field) - 1.001)
        i, j = a.astype(int), b.astype(int)
        f, g = a - i, b - j
        d = (1 - f) * ((1 - g) * field[j, i % n] + g * field[j + 1, i % n]) + f * (
            (1 - g) * field[j, (i + 1) % n] + g * field[j + 1, (i + 1) % n]
        )
        vec = v * scale
        return center + vec / norm(vec) * (d + height)[..., None]

    def lock_surface(axis, h):
        paths = surface(axis, h)
        # No frontal guide may run down across the brows. Redirect excess
        # inclination above a rounded contour from the centre to the temple.
        x, y, z = paths.transpose(2, 0, 1)
        low = 1577 - 17 * (np.abs(x) / 52) ** 2
        mask = (y < -108) & (np.abs(x) < 55) & (z < low)
        if np.any(mask):
            axis = axis.copy()
            axis[:, :, 2][mask] += (low[mask] - z[mask]) / 83
            axis /= norm(axis)
            paths = surface(axis, h)
        return paths

    # A continuous, softly contoured hairline supports the fine individual locks.
    angles, t = np.meshgrid(az, np.linspace(0.001, 1, 46))
    coords = direction(angles, t * limit(angles))
    pts = surface(coords, 1.62 + 3.8 * (1 - t))
    faces = [
        (k, k // n * n + (k + 1) % n, k // n * n + (k + 1) % n + n, k + n) for k in range(45 * n)
    ]
    mesh = bpy.data.meshes.new("Fitted hairline")
    # Weld the converging polar ring and keep a single continuous cap.
    faces = [tuple(k - n if k >= n else 45 * n for k in face) for face in faces[n:]]
    faces.extend([(45 * n, (j + 1) % n, j) for j in range(n)])
    shell = np.vstack([pts[1:].reshape(-1, 3), pts[0].mean(axis=0)])
    mesh.from_pydata((shell * 0.001).tolist(), [], faces)
    cap = bpy.data.objects.new("Scalp · foundation", mesh)
    bpy.context.collection.objects.link(cap)
    dark = material("Ebony roots", (0.006, 0.0035, 0.004), 0.54)
    dark.node_tree.nodes["Principled BSDF"].inputs["Specular IOR Level"].default_value = 0.08
    mesh.materials.append(dark)
    smooth(cap)
    shades = [
        material("Ebony", (0.009, 0.006, 0.006), 0.41),
        material("Chestnut glints", (0.023, 0.013, 0.010), 0.43),
        material("Satin black", (0.014, 0.009, 0.008), 0.37),
    ]
    for m in shades:
        tree = m.node_tree
        shader = tree.nodes["Principled BSDF"]
        shader.inputs["Specular IOR Level"].default_value = 0.154
        random = tree.nodes.new("ShaderNodeHairInfo")
        ranges = tree.nodes.new("ShaderNodeMapRange")
        ranges.inputs["To Min"].default_value = 0.36
        ranges.inputs["To Max"].default_value = 0.61
        tree.links.new(random.outputs["Random"], ranges.inputs["Value"])
        tree.links.new(ranges.outputs["Result"], shader.inputs["Roughness"])
    part = style["part"] / 76
    if "construction" in style:
        part = np.clip(style["construction"]["part"] * 1.79, -0.45, 0.45)
    for sign, suffix in [(-1, "R"), (1, "L")]:
        bundles = [[], [], []]
        for layer in range(3):
            # Longer crown guides overlap a second row at the temples and a short lower row.
            count = [650, 520, 350][layer]
            u = (np.arange(count) + rng.random(count)) / count
            a = sign * np.pi * u
            front = np.exp(-((a / 0.77) ** 2))
            drift = np.sin(a * 17) * 0.029 + rng.normal(0, 0.015, count)
            tip = limit(a) + drift + (front * 0.025) - 0.092 * layer
            target = direction(a, tip)
            x = part * (1 - u) ** 1.8 + sign * (-0.065 + rng.random(count) * 0.16)
            y = -0.81 + 1.57 * u + rng.normal(0, 0.07, count)
            roots = np.stack([x, y, np.sqrt(np.maximum(0.01, 1 - x * x - y * y))], axis=1)
            start = [0.0, 0.34, 0.60][layer] + rng.random(count) * 0.12
            w = np.linspace(0, 1, 28)[None, :]
            s = start[:, None] + (1 - start[:, None]) * w
            axis = (1 - s[..., None]) * roots[:, None, :] + s[..., None] * target[:, None, :]
            arc = np.sin(w * np.pi)
            axis[:, :, 0] += arc * (0.08 * sign - 0.075 * front[:, None])
            axis[:, :, 1] += arc * (0.12 - 0.34 * front[:, None])
            axis[:, :, 2] += arc * 0.105
            axis /= norm(axis)
            lift = (
                np.clip(style["volume"], 7, 14) + 2.3 * np.sin(23 * a) + rng.normal(0, 1.1, count)
            )[:, None]
            h = 1.7 + (0.95 - 0.14 * layer) * lift * arc**0.75 + 1.8 * w**3
            paths = lock_surface(axis, h)
            for j, path in enumerate(paths):
                path[0] = ray(axis[j, 0] * scale)
                bundles[int(rng.choice(3, p=[0.64, 0.07, 0.29]))].append(path)
        for k, paths in enumerate(bundles):
            groom(
                f"Locks.{suffix}.{k}",
                paths,
                "straight_long",
                shades[k],
                0.093 if k != 1 else 0.063,
                0.31,
                10,
            )

    # Build an interleaved root veil over the parting from both sides.
    t = np.linspace(0, 1, 26)[None, :]
    u = np.linspace(0, 1, 540)[:, None]
    for sign in (-1, 1):
        a = part + 0.13 * sign + 0.065 * rng.normal(size=u.shape) - sign * (0.42 + 0.31 * u) * t
        b = 0.22 + 0.63 * u + (0.36 - 0.23 * u) * t + 0.04 * np.sin(27 * u)
        axis = direction(a, b)
        h = 2 + (7 + 1.4 * np.cos(31 * u)) * np.sin(t * np.pi) ** 0.77 + 1.6 * t
        strands = lock_surface(axis, h)
        for i, path in enumerate(strands):
            path[0] = ray(axis[i, 0] * scale)
        groom("Parting " + str(sign), strands, "straight_long", shades[0], 0.068, 0.21, 8)

    # Cross-fill the common root area with short staggered guide fans.
    w = np.linspace(0, 1, 32)[None, :]
    arc = np.sin(np.pi * w)
    for section in ("Crown", "Sweep", "Nape"):
        u = np.linspace(0, 1, 810)[:, None]
        j = rng.normal(0, 0.019, u.shape)
        if section == "Crown":
            x = 0.47 + 0.09 * np.sin(6 * u) + j - (0.91 + 0.14 * np.sin(12 * u)) * w
            y = -0.60 + 1.21 * u + 0.065 * arc + 0.085 * w + j
            z = np.sqrt(np.maximum(0.19, 1 - x * x - y * y))
            axis = np.stack([x, y, z], axis=-1)
            lift = 6.9
        elif section == "Sweep":
            # Azimuthal locks fan towards the left temple, above the eyelid.
            azimuth = (part + 0.32 * u + j) * (1 - w) - (
                0.22 + 0.84 * u + 0.046 * np.sin(47 * u) + j
            ) * w
            polar = 0.36 + 0.19 * u + (0.65 + 0.024 * u + 0.038 * np.sin(39 * u) + j) * w
            axis = direction(azimuth, polar)
            lift = 7.6
        else:
            x = (u - 0.5) * (0.72 + 0.64 * w) + j + 0.06 * arc
            y = 0.49 + 0.50 * w + 0.24 * arc
            z = 0.97 - 1.75 * w + 0.6 * np.abs(u - 0.5) * w + 0.04 * np.sin(38 * u) * w
            axis = np.stack(np.broadcast_arrays(x, y, z), axis=-1)
            lift = 6.6
        axis /= norm(axis)
        h = (
            1.9
            + (lift + 1.3 * np.sin(55 * u) + rng.normal(0, 0.74, u.shape)) * arc**0.93
            + 2.1 * w**2
        )
        paths = lock_surface(axis, h)
        for i, path in enumerate(paths):
            path[0] = ray(axis[i, 0] * scale)
        for k in range(3):
            groom(
                section + "." + str(k),
                paths[k::3],
                "straight_long",
                shades[k if k != 1 else 0],
                0.077,
                0.23,
                8,
            )
