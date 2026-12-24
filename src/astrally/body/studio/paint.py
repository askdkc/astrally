"""UV paint recipes for the two sports studies. Coordinates start at the hem/root."""

import numpy as np

TAU = 2 * np.pi


def grid(width, height):
    return np.meshgrid(*[(np.arange(n, dtype="f") + 0.5) / n for n in (width, height)])


def blend(base, color, weight):
    return base + (np.asarray(color, dtype="f") - base) * np.clip(weight, 0, 1)[..., None]


def band(x, half, soft=0.003):
    return np.clip((half - np.abs(x)) / soft + 0.5, 0, 1)


def smooth(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


def sample(art, x, y):
    """Bilinear samples in the design card's 627x1254 reference system."""
    x = np.clip(x * art.shape[1] / 627, 0, art.shape[1] - 1.01)
    y = np.clip(y * art.shape[0] / 1254, 0, art.shape[0] - 1.01)
    i, j = x.astype(int), y.astype(int)
    a = blend(art[j, i], art[j, i + 1], x - i)
    b = blend(art[j + 1, i], art[j + 1, i + 1], x - i)
    return blend(a, b, y - j)


def chart(v, knots):
    t, *columns = np.asarray(knots).T
    return [np.interp(v, t, c).astype("f") for c in columns]


def reference_panel(art, name, side, u, v):
    """Map the front fold linework to panel-local sections, excluding adjoining pieces."""
    angle = TAU * (u - 0.5)
    x = np.sin(angle)
    if name == "Flight jacket":
        # This panel opens at U=0 and U=1. The placket and trim have separate geometry.
        angle = TAU * u
        y, outer, gap = chart(
            v,
            [
                (0, 459, 91, 9),
                (0.1, 423, 104, 8),
                (0.28, 374, 103, 9),
                (0.46, 322, 110, 30),
                (0.65, 267, 121, 51),
                (0.79, 242, 76, 60),
                (1, 195, 80, 74),
            ],
        )
        px = 305 + np.where(u < 0.5, 1, -1) * (gap + (outer - gap) * abs(np.sin(angle)))
    elif name == "Velocity jersey":
        y, r = chart(
            v,
            [
                (0, 553, 103),
                (0.13, 500, 88),
                (0.34, 424, 61),
                (0.62, 330, 81),
                (0.81, 258, 95),
                (0.9, 235, 64),
                (1, 204, 29),
            ],
        )
        px = 314 + x * r
    elif name == "Base layer":
        y, r = chart(v, [(0, 558, 105), (0.31, 454, 77), (0.53, 383, 75), (1, 252, 43)])
        px = 303 + x * r
    elif name in ("Balloon sleeve", "Cap sleeve"):
        if name == "Balloon sleeve":
            y, dx, r = chart(
                v,
                [
                    (0, 593, 217, 15),
                    (0.07, 554, 202, 33),
                    (0.18, 508, 188, 61),
                    (0.27, 473, 180, 62),
                    (0.47, 410, 151, 39),
                    (0.70, 335, 130, 33),
                    (0.86, 287, 115, 27),
                    (1, 248, 104, 10),
                ],
            )
            px = 303 + side * dx + x * r
        else:
            y, dx, r = chart(v, [(0, 343, 113, 21), (0.5, 294, 106, 20), (1, 249, 95, 13)])
            px = 314 + side * dx + x * r
    elif name == "Joggers":
        y, dx, r = chart(
            v,
            [
                (0, 1098, 118, 20),
                (0.054, 1069, 118, 24),
                (0.17, 1000, 112, 49),
                (0.31, 916, 102, 45),
                (0.425, 831, 96, 48),
                (0.62, 710, 76, 64),
                (0.73, 645, 73, 69),
                (0.85, 567, 60, 51),
                (1, 487, 45, 38),
            ],
        )
        px = 303 + side * (dx + x * r)
    else:
        y, dx, r = chart(
            v,
            [
                (0, 1106, 104, 14),
                (0.24, 974, 96, 32),
                (0.43, 828, 73, 27),
                (0.51, 773, 69, 30),
                (0.73, 618, 61, 48),
                (0.85, 556, 54, 47),
                (1, 489, 50, 40),
            ],
        )
        px = 314 + side * (dx + x * r)
    paint = sample(art, px, y)
    red, green, blue = paint.transpose(2, 0, 1)
    # Reject foreign colors at garment boundaries (skin, zipper, trim, background).
    if name in ("Flight jacket", "Balloon sleeve"):
        keep = (red > 90) & (green < 0.58 * red) & (blue < 0.32 * red)
    elif name in ("Velocity jersey", "Cap sleeve", "Compression tights"):
        keep = (green > 1.3 * red) & (blue > 1.35 * red) & (blue < 180)
    else:
        keep = (red < 88) & (green < 85) & (blue < 95)
    weight = keep * smooth((np.cos(angle) - 0.10) / 0.45)
    if name in ("Joggers", "Compression tights"):
        weight *= smooth((0.884 - v) / 0.052)
    if name in ("Base layer", "Velocity jersey", "Flight jacket"):
        weight *= smooth((0.84 - v) / 0.08)
    if name == "Velocity jersey":
        weight *= 1 - smooth((v - 0.67) / 0.035) * smooth((0.087 - abs(x)) / 0.04)
    return paint, weight


def garment(art, name, color, side):
    u, v = grid(1024, 768 if name in ("Joggers", "Compression tights") else 512)
    ink, weight = reference_panel(art, name, side, u, v)
    a = TAU * (u if name == "Flight jacket" else u - 0.5)
    x = np.sin(a)
    # Designed crease bands continue around the sides and back independently.
    phase = side * 0.63
    recess = 0.14 * abs(x) ** 4 + 0.10 * (1 - np.cos(a)) * 0.5
    highlight = 0.06 * np.sin(a * 3 + v * 4)
    if name in ("Balloon sleeve", "Flight jacket", "Joggers"):
        # A gathered hem and folds radiating from the two side seams.
        # The shoulder and collar stay quiet, without disconnected shadow marks.
        yoke = 0.70 + 0.055 * x * x
        if name == "Flight jacket":
            recess += 0.22 * band(v - yoke, 0.004) + 0.10 * smooth((v - yoke) / 0.06)
            highlight += 0.10 * band(v - yoke + 0.009, 0.004)
        for y, slope, depth in (
            (0.14, 0.094, 0.24),
            (0.200, -0.061, 0.19),
            (0.42, 0.125, 0.14),
            (0.48, -0.068, 0.12),
        ):
            amount = np.clip((abs(x) - 0.23) / 0.77, 0.0, 1.0)
            line = v - y - (1 - amount) * slope - 0.01 * np.sin(5 * a + phase)
            recess += depth * band(line, 0.022 * amount, 0.006) * amount
            highlight += 0.06 * band(line - 0.022 * amount, 0.009 * amount) * amount
        recess += 0.16 * smooth((0.18 - v) / 0.10) * np.maximum(0, np.cos(a * 13 + v * 12)) ** 3
    else:
        for y in (0.18, 0.28, 0.41, 0.7):
            recess += 0.24 * band(v - y - 0.04 * np.sin(3 * a + 11 * y), 0.018 * abs(x)) * abs(x)
    shade = np.clip(1 - recess + highlight, 0.49, 1.09)
    base = shade[..., None] * color
    painted = blend(base, ink, weight * 0.96)
    # Topstitching, edge roll, woven twill.
    seam_distance = abs(np.cos(a))
    painted *= 1 - 0.32 * band(seam_distance - 0.045, 0.009, 0.013)[..., None]
    stitches = band(seam_distance - 0.011, 0.008, 0.009) * (np.sin(v * TAU * 65) > -0.5)
    painted = blend(painted, [255, 227, 187], stitches * 0.28)
    weave = np.sin(TAU * (u * 184 + v * 42)) * np.sin(TAU * (v * 173 - u * 31))
    return painted * (1 + 0.027 * weave - 0.15 * band(v - 0.021, 0.003))[..., None]


def hair(color, variant):
    u, v = grid(256, 512)
    # Across a lenticular strand, then along the guide, with tapering glints.
    a = u * TAU
    q = a + variant * 1.9 + 0.08 * np.sin(5 * v + 2 * a)
    value = 0.84 + 0.25 * np.sin(np.pi * v) + 0.1 * np.cos(a * 3) - 0.18 * np.cos(q)
    for freq, w, amt in [(8, 0.55, 0.18), (17, 0.23, 0.23), (31, 0.2, 0.13), (59, 0.1, 0.07)]:
        value -= amt * band(np.sin(freq * q + v * 2), w, 0.15) * np.sin(np.pi * v) ** 0.7
    mid = 0.42 + 0.075 * np.sin(q * 2 + 0.4) + 0.027 * np.sin(q * 6) + 0.026 * np.sin(q * 13)
    gleam = band(v - mid, 0.049 + 0.017 * np.cos(q * 9), 0.011) * (0.5 + 0.5 * np.cos(5 * q)) ** 0.6
    value += 0.34 * gleam + 0.17 * band(v - mid - 0.084, 0.012, 0.004) * np.maximum(
        np.sin(q * 7), 0
    )
    value += 0.16 * band(np.sin(q * 11 + 0.5 * v), 0.18, 0.1) * np.sin(v * np.pi)
    rgb = color * value[..., None]
    return blend(rgb, [150, 184, 226] if color[2] > color[0] else [255, 161, 100], gleam * 0.21)


def complexion(color):
    u, v = grid(1024, 512)
    x, z = abs(u - 0.5) * 2, v

    def spot(cx, cy, rx, ry):
        return np.exp(-(((x - cx) / rx) ** 2 + ((z - cy) / ry) ** 2))

    rgb = blend(color, [224, 78, 85], 0.31 * spot(0.136, 0.305, 0.075, 0.075))
    rgb = blend(rgb, [140, 63, 48], 0.30 * spot(0.131, 0.445, 0.070, 0.049))
    rgb = blend(rgb, [255, 225, 175], 0.13 * spot(0.101, 0.335, 0.047, 0.032))
    nose = band(x + 0.26 * abs(z - 0.205), 0.011, 0.005) * band(z - 0.205, 0.017, 0.007)
    rgb = blend(rgb, [163, 69, 49], 0.115 * nose + 0.08 * spot(0, 0.204, 0.019, 0.039))
    # Cheek edge and lip coloration; do not duplicate the eyes or mouth.
    rgb = blend(rgb, [178, 69, 72], 0.24 * spot(0, 0.122, 0.035, 0.02))
    return rgb * (1 - 0.065 * smooth((0.12 - z) * 9))[..., None]


def trim(name, color):
    u, v = grid(512, 256)
    if name in ("Trainer upper", "Foam midsole", "Outsole"):
        x = abs(u - 0.5) * 2
        line = v - 0.49 - 0.22 * np.cos(x * 5)
        seam = band(line, 0.009, 0.009) + band(v - 0.77 + 0.06 * x, 0.008)
        # The runner chart goes heel to toe. Side panels belong on the
        # dark upper only. Soles keep their own garment palette.
        side = band(x - 0.5, 0.158, 0.025) * band(v - 0.38 + 0.11 * x, 0.135, 0.025)
        cloth = blend(color, [43, 36, 35], 0.43 * seam)
        if name == "Trainer upper" and color[0] < 150:
            cloth = blend(cloth, [248, 231, 204], side * 0.95)
        return (
            cloth
            * (1 - 0.085 * band(np.sin(46 * TAU * u), 0.36) * band(np.sin(27 * TAU * v), 0.63))[
                ..., None
            ]
        )
    if name in ("Iris", "Amber"):
        a = np.arctan2(v - 0.5, u - 0.5)
        radius = np.hypot((u - 0.5) * 1.8, (v - 0.5) * 1.12)
        glint = 0.05 * np.cos(29 * a) + 0.035 * np.cos(19 * a + 1.4)
        return (
            color
            * (0.72 + 0.42 * (1 - v) + glint * radius - 0.17 * smooth((radius - 0.68) * 4))[
                ..., None
            ]
        )
    if name == "Neck":
        return color * (1 - 0.11 * v - 0.08 * np.sin(TAU * u) ** 4)[..., None]
    if name == "Skin":
        return color * (1 - 0.09 * band(v - 0.26, 0.14, 0.17) + 0.04 * np.cos(TAU * u))[..., None]
    if name == "Zip teeth":
        return color * (1 - 0.55 * band(np.sin(32 * TAU * v), 0.43, 0.19))[..., None]
    ribs = 86 if name == "Waist rib" else 32
    return (
        color
        * (
            0.9
            + 0.1 * np.cos(TAU * u * ribs)
            - 0.18 * band(v - 0.14, 0.02)
            - 0.16 * band(v - 0.86, 0.02)
        )[..., None]
    )


def loop_uv(indices, cols, rows, wrap=True, shift=0.5, poles=False):
    """Use per-corner UVs at the longitudinal seam and the poles of swept locks."""
    idx = np.asarray(indices)
    u = ((idx % cols) / cols + shift) % 1 if wrap else (idx % cols) / (cols - 1)
    v = (idx // cols) / (rows - 1)
    if poles:
        # A cap triangle starts with the pole. Only its two rim corners
        # determine which side of the seam the texture occupies.
        u[:, 0] = u[:, 1]
    if wrap:
        seam = (np.ptp(u, axis=1) > 0.5)[:, None]
        u = np.where(seam & (u < 0.5), u + 1, u)
    if poles:
        u[:, 0] = u[:, 1:].mean(1)
        v[:, 0] = idx[:, 0] - rows * cols
    return np.stack([u, v], -1).reshape(-1, 2).astype("f")


def locks_uv(faces, cols, count):
    rows = (count - 2) // cols
    if rows * cols != count - 2:
        raise ValueError("Invalid hair guide section")
    uv = np.vstack(
        [
            loop_uv(faces[: -2 * cols], cols, rows, shift=0),
            loop_uv(faces[-2 * cols :], cols, rows, shift=0, poles=True),
        ]
    )
    uv[:, 1] = (1 + uv[:, 1] * (rows - 1)) / (rows + 1)
    caps = uv[-6 * cols :].reshape(-1, 3, 2)
    caps[::2, 0, 1] = 0.0
    caps[1::2, 0, 1] = 1.0
    return uv


PANELS = {
    "Flight jacket",
    "Base layer",
    "Velocity jersey",
    "Joggers",
    "Compression tights",
    "Balloon sleeve",
    "Cap sleeve",
}
TRIMS = {
    "Sleeve cuff",
    "Ankle binding",
    "Trainer upper",
    "Foam midsole",
    "Outsole",
    "Waist rib",
    "Zip teeth",
    "Neck binding",
    "Hem binding",
    "Neck",
}


def mapping(name, vertices, faces, joints, layout):
    """Return texture family, panel or hair variation, and UV per face corner."""
    count = len(vertices)
    if name.startswith("Groom"):
        if name.endswith((".gleam", ".split")):
            return None
        cols = 128 if name.endswith("hairline") else 13
        return "Hair", sum(map(ord, name)) % 4, locks_uv(faces, cols, count)
    if name.startswith("Head"):
        from .face import frame

        origin, axes = frame(joints)
        x, y, z = ((np.asarray(vertices) - origin) @ axes.T).T
        # Face details use the frontal half only. Back is a continuous skin border.
        u = 0.5 + np.arctan2(x, 0.018 - y) / TAU
        v = np.clip((z + 0.08) / 0.222, 0.003, 0.997)
        # Keep the two sides of the angular seam on separate corners.
        idx = np.asarray(faces[:-2])
        a = u[idx].copy()
        a[(a < 0.5) & (np.ptp(a, axis=1)[:, None] > 0.5)] = 1.0
        uv = np.stack([a, v[idx]], -1).reshape(-1, 2)
        poles = np.vstack([np.tile([0.02, v[row[0]]], (len(row), 1)) for row in faces[-2:]])
        return "Face", 0, np.vstack([uv, poles])
    if name == "Skin":
        x, _, z = np.asarray(vertices).T
        uv = np.stack([abs(x) / 0.52, z / 1.75], 1)
        return name, 0, np.clip(uv[np.asarray(faces).ravel()], 0, 1)
    if name.startswith(("Iris.", "Amber.")):
        return name.split(".")[0], 0, loop_uv(faces, count // 7, 7, False)
    if name not in PANELS | TRIMS:
        return None
    if name == "Neck":
        coords = loop_uv(faces, 64, count // 64)
    else:
        rows, cols, wrap, ids = layout
        indices = faces if ids is None else ids[faces]
        coords = loop_uv(indices, cols, rows, wrap)
    side = 0
    if name in {"Cap sleeve", "Balloon sleeve", "Joggers", "Compression tights"}:
        side = 1 if np.mean(np.asarray(vertices)[:, 0]) > 0 else -1
    return name, side, coords


def pixels(art, family, color, variant):
    if family in PANELS:
        rgb = garment(art, family, color, variant)
    elif family == "Face":
        rgb = complexion(color)
    elif family == "Hair":
        rgb = hair(color, variant)
    else:
        rgb = trim(family, color)
    return np.clip(np.rint(rgb), 0, 255).astype("u1")
