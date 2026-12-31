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
