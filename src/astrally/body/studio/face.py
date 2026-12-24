"""Editable head sections and surface-bound eyes. Local units are millimetres."""

import numpy as np


def norm(x):
    return x / np.linalg.norm(x)


def frame(joints):
    origin = joints[3:5].mean(0)
    x = norm(joints[3] - joints[4])
    z = norm(np.cross(x, origin - joints[1:3].mean(0)))
    return origin, np.stack([x, np.cross(z, x), z])


def build(style, joints, mesh, *, rounded=False):
    from . import portrait

    o, basis = frame(np.asarray(joints))
    basis = basis * 0.001

    def emit(name, v, f, c):
        if name == "Face":
            name = "Head • cheek, nose and jaw"
        if name[:2] in ("L.", "R."):
            side = name[0]
            stem = name[2:]
            label = {
                "White": "Sclera",
                "Liner": "Upper liner",
                "Lower": "Lower lid",
                "Wing": "Lash.wing",
            }.get(stem, stem)
            if stem.startswith("Lash"):
                label = "Lash." + stem[4:]
            name = label + "." + side
        mesh(name, (o + np.asarray(v).reshape(-1, 3) @ basis).tolist(), f, c)

    a = style == "A"
    skin = "#f7cda5" if a else "#dc9567"
    pale = "#e5a67c" if a else "#ba6842"
    ink = "#16121b" if a else "#24151a"
    shadow = "#995c40" if a else "#813f29"
    # z, half-width, forehead/front, rear, orbital contribution
    keys = np.array(
        [
            [-87, 0.5, -75, -74, 0],
            [-85, 9, -80, -64, 0],
            [-81, 16, -85, -50, 0],
            [-73, 27, -90, -26, 0.1],
            [-62, 40, -95, 1, 0.4],
            [-50, 49, -99, 24, 0.7],
            [-30, 56, -104, 50, 0.9],
            [-10, 61, -105, 69, 1],
            [10, 63, -105, 78, 1],
            [30, 64, -106, 82, 1],
            [55, 64, -105, 81, 0.9],
            [78, 61, -99, 74, 0.6],
            [98, 54, -88, 64, 0.25],
            [116, 42, -70, 49, 0],
            [128, 26, -47, 30, 0],
            [134, 0.5, -10, -9, 0],
        ]
    )
    if not a:
        keys[3:8, 1] += [3, 3, 2, 1, 0]

    if rounded:
        keys = portrait.SECTIONS.copy()
    # Continuous tangent at each horizontal face station. Limit slopes at
    # extrema so jaw thickness cannot overshoot the keyed profiles.
    steps = np.diff(keys[:, 0])
    slopes = np.diff(keys, axis=0) / steps[:, None]
    first, second = slopes[:-1], slopes[1:]
    middle = np.zeros_like(first)
    np.divide(2 * first * second, first + second, out=middle, where=first * second > 0)
    tangents = np.vstack((slopes[0], middle, slopes[-1]))

    def interp(z, i):
        ix = np.clip(np.searchsorted(keys[:, 0], z) - 1, 0, len(steps) - 1)
        t = np.clip((z - keys[ix, 0]) / steps[ix], 0.0, 1.0)
        a, b = keys[ix, i], keys[ix + 1, i]
        d, e = tangents[ix, i] * steps[ix], tangents[ix + 1, i] * steps[ix]
        return a + t * (d + t * (3 * (b - a) - 2 * d - e + t * (2 * (a - b) + d + e)))

    def depth(x, z):
        if rounded:
            return portrait.face_depth(x, z, interp)
        b = interp(z, 4)
        d = np.sqrt(x * x + 16) - 4
        return (
            interp(z, 2)
            + (0.26 * d + 0.003 * x * x) * b
            + (1 - b) * (interp(z, 3) - interp(z, 2)) * 0.22 * (x / interp(z, 1)) ** 2
            - np.exp(-((x / 6) ** 2))
            * (
                5 * np.exp(-(((z + 17) / 18) ** 2))
                + (12 if a else 10) * np.exp(-(((z + 34) / 7) ** 2))
            )
        )

    def grid(n, m):
        i = np.arange(n - 1)[:, None] + np.arange(m - 1)[:, None, None] * n
        return (i + [0, 1, n + 1, n]).reshape(-1, 4).tolist()

    # Continuous rings from front to back on each side
    z = np.unique(np.r_[np.arange(keys[0, 0], keys[-1, 0] + 0.5, 1.0), keys[:, 0]])[:, None]
    w, back = interp(z, 1), interp(z, 3)
    if not rounded:
        back = np.minimum(back, 65.0 - 0.002 * (z - 36) ** 2)
    if rounded:
        blend = portrait.temple(z)
        limit = w * 0.916
        limit += blend * np.maximum(0, 74 - limit)
        w += blend * np.maximum(0, 76 - w)
        x = limit * np.linspace(0, 1, 97)
    else:
        x = w * np.linspace(0, 0.88, 70)
    y = depth(x, z)
    t = np.linspace(0, 1, 29)[1:]
    p = x[:, -1:]
    q = y[:, -1:]
    slope = (q - depth(p - 0.1, z)) / 0.1
    h = w - p
    end = 0.5 * (q + back)
    xx = p + h * (1 - (1 - t) ** 3)
    yy = q + 3 * h * slope * t * (1 - t) ** 2 + (end - q) * t * t * (2 - t)
    t = np.linspace(0, np.pi / 2, 41)[1:]
    x = np.c_[x, xx, w * np.cos(t)]
    y = np.c_[y, yy, end + (back - end) * np.sin(t)]
    x = np.c_[x, -x[:, -2:0:-1]]
    y = np.c_[y, y[:, -2:0:-1]]
    m, n = x.shape
    v = np.stack([x, y, np.broadcast_to(z, x.shape)], axis=-1)
    f = grid(n, m) + [[k - 1, k - n, k, k + n - 1] for k in range(n, m * n, n)]
    f.extend([list(range(n))[::-1], list(range(n * (m - 1), n * m))])
    emit("Face", v, f, skin)

    def strip(name, x, lo, hi, c, push, side=1):
        lo, hi = np.broadcast_to(lo, x.shape), np.broadcast_to(hi, x.shape)
        valid = np.where(hi > lo + 1e-5)[0]
        if not len(valid):
            return
        sl = slice(valid[0], valid[-1] + 1)
        x = side * x[sl]
        lo = lo[sl]
        hi = hi[sl]
        if side < 0:
            x, lo, hi = x[::-1], lo[::-1], hi[::-1]
        x, z = np.broadcast_arrays(x, lo + (hi - lo) * np.linspace(0, 1, 7)[:, None])
        emit(name, np.stack([x, depth(x, z) - push, z], axis=-1), grid(x.shape[1], len(z)), c)

    def stroke(name, xs, zs, r, c, push=0.18, side=1):
        x = np.linspace(xs[0], xs[-1], 100)
        z = np.interp(x, xs, zs)
        d = np.interp(x, xs, r)
        strip(name, x, z - d, z + d, c, push, side)

    def eye(s):
        label = "L." if s > 0 else "R."
        xs = np.linspace(16, 47, 7)
        up = np.array([-5, 0, 2.7, 4, 4.8, 5.2, 5.6] if a else [-3, 2.7, 5.5, 6, 6, 5, 2])
        low = np.array(
            [-5, -5.6, -6.6, -6.6, -5.5, -2, 5.6] if a else [-3, -4, -5, -6.5, -6.5, -4.9, 2]
        )
        x = np.linspace(16, 47, 157)
        bottom, u = np.interp(x, xs, low), np.interp(x, xs, up)
        strip(label + "White", x, bottom, u, "#fff9ef", 0.11, s)

        def oval(name, cx, cz, rx, rz, c, push):
            t = np.linspace(-0.999, 0.999, 97)
            xx = cx + t * rx
            h = rz * np.sqrt(1 - t * t)
            strip(
                label + name,
                xx,
                np.maximum(cz - h, np.interp(xx, xs, low)),
                np.minimum(cz + h, np.interp(xx, xs, up)),
                c,
                push,
                s,
            )

        cx = 30.1 if a else 31
        oval("Limbus", cx, 0.65, 6.65 if a else 7.45, 7.6, ink, 0.18)
        oval("Iris", cx, 0.9, 5.6 if a else 6.1, 6.8, "#be793a" if a else "#78412c", 0.25)
        oval("Amber", cx, -2.4, 4.7, 2.8, "#efb65a" if a else "#ad6239", 0.32)
        oval("Pupil", cx, 0.9, 3.2 if a else 3.8, 4.4, ink, 0.39)
        strip(label + "Shade", x, np.maximum(bottom, u - 1.5), u, "#362628", 0.46, s)
        oval("Catchlight", cx - 2.1 * s, 1.65, 1.15, 1.18, "#fffef6", 0.53)
        strip(
            label + "Liner",
            x,
            u - 0.42,
            u + np.interp(x, xs, [0.03, 1.4, 1.9, 2.3, 2.7, 3.4, 3.1]),
            ink,
            0.58,
            s,
        )
        stroke(
            label + "Wing",
            [42, 46, 48, 51],
            [6.4, 6.8, 7.5, 10] if a else [6, 4.7, 5.3, 7.4],
            [0.4, 2.25, 1.4, 0.01],
            ink,
            0.63,
            s,
        )
        if not a:
            for i in range(2):
                stroke(
                    label + "Lash" + str(i),
                    [38 + 4 * i, 40 + 4 * i, 43 + 4 * i],
                    [7 - i, 8 - i, 11 - i],
                    [0.8, 1.1, 0.02],
                    ink,
                    0.62,
                    s,
                )
        strip(
            label + "Lower",
            x,
            bottom - np.interp(x, xs, [0, 0, 0.2, 0.3, 0.5, 1.1, 1.3]),
            bottom + 0.1,
            ink,
            0.2,
            s,
        )
        stroke(
            label + "Brow",
            [10, 14, 22, 32, 40, 45, 50],
            [5, 8, 11, 15, 18, 19, 19] if a else [11, 12, 15, 21, 27, 25, 21],
            [0.1, 2.1, 2, 1.4, 1, 0.7, 0.01],
            ink,
            0.2,
            s,
        )
        stroke(
            label + "Nostril",
            [4, 5, 7, 8],
            [-38, -37, -37, -38],
            [0.01, 0.58, 0.55, 0.01],
            shadow,
            0.21,
            s,
        )
        if not a:
            for i in range(6):
                xx = 6 + i * 5
                stroke(
                    label + "Dot" + str(i),
                    [xx - 0.74, xx, xx + 0.74],
                    [-15 + i % 3 * 2] * 3,
                    [0.1, 0.83, 0.1],
                    "#b46746",
                    0.18,
                    s,
                )

    if rounded:
        portrait.features(style, strip, stroke)
    else:
        eye(-1)
        eye(1)
        stroke(
            "Mouth",
            [-16, -13, -5, 0, 5, 13, 16] if a else [-26, -23, -9, 1, 11, 21, 26],
            [-55, -55, -54.5, -55, -54.5, -55, -55] if a else [-47, -49, -47, -45, -45, -44, -40],
            [0.3, 0.85, 0.83, 0.73, 0.83, 0.85, 0.3],
            shadow if a else "#542b23",
            0.24,
        )
        stroke("Lip", [-6, 0, 6], [-61, -62, -61], [0.01, 0.82, 0.01], shadow, 0.21)

    for side in (-1, 1):
        label = ".L" if side == 1 else ".R"
        # Tapered exposed ear rim, with separate concha.
        for layer, col in enumerate([skin, pale, skin]):
            q = np.linspace(0, 2 * np.pi, 54, endpoint=False)[None, :]
            v = np.linspace(-1.556, 1.556, 19)[:, None]
            x = side * (62 + layer * 2 + [11, 6, 3][layer] * np.cos(q) * np.cos(v) + 4 * np.sin(v))
            z = -11 + [20, 14, 9][layer] * np.sin(v)
            if rounded:
                x = side * (
                    74 + layer * 2 + [14.6, 8, 4][layer] * np.cos(q) * np.cos(v) + 5 * np.sin(v)
                )
                z = -9 + [22.5, 16, 10][layer] * np.sin(v)
            d = 8 + [9, 6, 3][layer] * np.sin(q) * np.cos(v) + layer * 5
            i = np.arange((len(v) - 1) * 54).reshape(-1, 54)
            j = np.roll(i, -1, axis=1)
            f = np.stack([i, j, j + 54, i + 54], axis=-1).reshape(-1, 4)
            emit(
                "Ear" + label + str(layer),
                np.stack(np.broadcast_arrays(x, -d, z), -1),
                f if side < 0 else f[:, ::-1],
                col,
            )
