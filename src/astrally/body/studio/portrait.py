"""Rounded head study. Local mm relative to the ear line; front is -Y."""

import numpy as np

# Height, half width, bridge without nose, back, orbital influence.
# Horizontal sections registered to a 222 mm crown-to-chin distance.
SECTIONS = np.array(
    [
        [-80, 0.5, -85, -84, 0],
        [-79, 3.5, -88, -79, 0],
        [-77, 7, -91, -71, 0],
        [-72, 14, -93, -58, 0],
        [-67, 23, -95, -43, 0.04],
        [-62, 33, -99, -18, 0.12],
        [-59, 38, -101, -5, 0.24],
        [-57, 41, -103, -1, 0.29],
        [-54, 45, -108, 5, 0.34],
        [-50, 49, -110, 10, 0.42],
        [-44, 53, -110.5, 14, 0.54],
        [-37, 57, -110, 17, 0.64],
        [-29, 60, -109, 20, 0.78],
        [-20, 64, -108, 27, 0.89],
        [-10, 68, -107.5, 36, 0.98],
        [0, 72, -110, 44, 1],
        [10, 76, -115, 51, 0.98],
        [22, 81, -122, 56, 0.9],
        [32, 83, -127, 59, 0.67],
        [45, 85, -130, 60, 0.33],
        [60, 85, -130, 60, 0.13],
        [75, 84, -127, 56, 0],
        [90, 79, -121, 51, 0],
        [105, 71, -111, 43, 0],
        [115, 64, -102, 35, 0],
        [125, 54, -91, 25, 0],
        [133, 39, -74, 13, 0],
        [138, 25, -60, 1, 0],
        [140, 18, -52, -9, 0],
        [142, 0.4, -31, -30, 0],
    ]
)


# Columns are absolute x, lower lid, upper lid, upper ink edge and lower ink edge.
# First and last STATIONS meet. Taper wing separately on same shell.
STATIONS = [
    (19.8, -2.65, -2.65, -2.55, -2.65),
    (23, -5.1, 0, 2.4, -5.1),
    (28, -7.25, 2.9, 6.9, -7.25),
    (34, -9, 4.95, 9.65, -9.2),
    (40, -9.85, 5.96, 11.1, -10.35),
    (45, -9.68, 5.85, 11.43, -10.34),
    (50, -8.85, 5.24, 11.48, -9.52),
    (55, -7.1, 4.1, 11.2, -7.9),
    (58, -5.2, 3.0, 10.3, -6.05),
    (60, -3, 1.65, 9.58, -4.4),
    (60.8, -0.6, -0.6, 9.1, -3.64),
    (63, 0.25, 0.25, 8.2, -1.55),
    (66, 1.7, 1.7, 6.2, 0.9),
    (70, 3.3, 3.3, 3.35, 3.22),
]


def interpolate(i, j, t):
    # Shape-preserving Hermite avoids oscillation around lash roots.
    def slope(n):
        a, b = STATIONS[n], STATIONS[n + 1]
        return (b[j] - a[j]) / (b[0] - a[0])

    def deriv(n):
        if n == 0 or n == len(STATIONS) - 1:
            return slope(i)
        a, b = slope(n - 1), slope(n)
        return 2 * a * b / (a + b) if a * b > 0 else 0.0

    a, b = STATIONS[i], STATIONS[i + 1]
    return (
        a[j]
        + (b[j] - a[j]) * t * t * (3 - 2 * t)
        + (b[0] - a[0]) * t * (1 - t) * ((1 - t) * deriv(i) - t * deriv(i + 1))
    )


def smooth(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def temple(z):
    return 1 - smooth((np.abs(z) - 15) / 19)


def face_depth(x, z, interp):
    """Blend the oval skull into gently receding sockets, then raise the short nasal tip."""
    front = interp(z, 2)
    radii = (interp(z, 3) - front) / 2
    arc = radii * (1 - np.sqrt(np.clip(1 - (x / interp(z, 1)) ** 2, 0, 1)))
    orbit = 0.33 * (np.hypot(x, 4) - 4) + 0.0034 * x * x
    bridge = np.exp(-((x / 8) ** 2)) * np.interp(
        z, [-47, -43, -39, -36, -34, -29, -22, -14, -8], [0, 4, 12, 14.6, 14, 9.5, 4, 1, 0]
    )
    mix = interp(z, 4)
    skull = front + arc * (1 - mix) + orbit * mix - bridge
    # Share a developable section between the lid, pigment and temple.
    # The final 4 mm beyond the lash tip occlude it from the rear.
    r = np.abs(x)
    shell = -94 + 0.47 * (r - 20) + 0.002 * (r - 40) ** 2
    weight = smooth((r - 9) / 9) * temple(z)
    return skull + weight * (shell - skull)


def features(style, strip, stroke):
    """Fitted ribbons follow the surface, including the sclera and iris clipping line."""
    gold = style == "A"
    ink = "#371c29" if gold else "#351825"
    hair = "#44384c" if gold else "#563029"
    rim = "#9f4546" if gold else "#893638"
    for sign in (-1, 1):
        lid(sign, gold, strip, stroke, ink, rim, hair)
    smile = (
        [-54.3, -54.2, -53.8, -54, -53.9, -54, -54.2]
        if gold
        else [-53.4, -54.3, -53.4, -52.3, -52.1, -50.5, -49.1]
    )
    stroke(
        "Mouth",
        [-16, -11, -5, 0, 5, 11, 16] if gold else [-21, -17, -9, 0, 8, 17, 21],
        smile,
        [0.04, 0.55, 0.66, 0.67, 0.65, 0.55, 0.04]
        if gold
        else [0.18, 0.94, 0.91, 0.88, 0.86, 1.22, 0.21],
        "#733c38" if gold else "#502525",
        0.24,
    )
    stroke(
        "Lip",
        [-6, 0, 6],
        [-56.7, -57, -56.4],
        [0.01, 0.45, 0.01],
        "#ffe2be" if gold else "#ffbb8a",
        0.2,
    )


def lid(sign, gold, strip, stroke, ink, rim, hair):
    prefix = "L." if sign > 0 else "R."
    rows = [
        [interpolate(i, j, k / 12) for j in range(5)]
        for i in range(len(STATIONS) - 1)
        for k in range(12)
    ] + [STATIONS[-1]]
    xs, low, high, ink_top, ink_bottom = np.asarray(rows).T
    opening = xs <= 60.8
    x, lower, upper = xs[opening], low[opening], high[opening]
    strip(prefix + "White", x, lower, upper, "#fff7ef", 0.035, sign)

    def oval(name, cx, cz, rx, rz, col, layer):
        u = np.linspace(-0.999, 0.999, 135)
        xx = cx + rx * u
        half = rz * np.sqrt(1 - u * u)
        lo = np.maximum(cz - half, np.interp(xx, x, lower))
        hi = np.minimum(cz + half, np.interp(xx, x, upper))
        strip(prefix + name, xx, lo, hi, col, layer, sign)

    center = 39.5
    oval("Limbus", center, 2.5, 12.7, 12.6, ink, 0.048)
    oval("Iris", center, 2.4, 11.75, 11.8, "#bf8746" if gold else "#a46140", 0.062)
    oval("Amber", center, -3.1, 9.4, 5.8, "#efb664" if gold else "#ce7850", 0.074)
    oval("Pupil", center, 2.5, 5, 7, "#57301f" if gold else "#432126", 0.086)
    strip(prefix + "Shade", x, np.maximum(lower, upper - 1.4), upper, "#4e2530", 0.098, sign)
    oval("Catchlight", center - 3.7 * sign, 3.45, 1.85, 1.85, "#fffdf6", 0.112)
    oval("Spark", center + 2.1 * sign, 4.1, 0.91, 0.95, "#fffbe8", 0.115)
    oval("Lower glow", center + 3.7 * sign, -7.3, 2.3, 0.81, "#fff2b6", 0.111)
    strip(prefix + "Liner", xs, high - 0.03, ink_top, ink, 0.13, sign)
    strip(prefix + "Lower", xs, ink_bottom, low, rim, 0.13, sign)
    t = np.linspace(0, 1, 33)
    for i, (root, end, z, tip, w) in enumerate(
        [
            (51.4, 58.9, 10.9, 13.0, 1.7),
            (58.4, 67.9, 8.2, 9.65, 2.25),
            (38.3, 39.4, -10.0, -12.3, 0.54),
            (41, 42.9, -9.92, -12.05, 0.57),
            (44, 46.3, -9.92, -11.62, 0.5),
        ]
    ):
        mid = z + (tip - z) * t * t
        strip(
            prefix + f"Lash{i}",
            root + (end - root) * t,
            mid - w * (1 - t),
            mid + w * (1 - t),
            ink,
            0.149,
            sign,
        )
    stroke(
        prefix + "Crease",
        [21, 25, 34, 42, 48, 53],
        [11, 15, 17, 17, 16, 14],
        [0.02, 0.4, 0.53, 0.5, 0.25, 0.02],
        rim,
        0.21,
        sign,
    )
    b = np.linspace(16, 63, 65)
    f = (b - 16) / 47
    brow = (
        34 + (4 if gold else 8) * smooth(f / 0.75) - (5 if gold else 6) * smooth((f - 0.75) / 0.25)
    )
    stroke(
        prefix + "Brow",
        b,
        brow,
        np.interp(
            f,
            [0, 0.17, 0.52, 0.92, 1],
            [0.1, 1.87, 1.55, 0.78, 0.01] if gold else [0.36, 3.15, 2.52, 1.01, 0.01],
        ),
        hair,
        0.24,
        sign,
    )
    if not gold:
        for i in range(5):
            c = 11 + 5 * i
            stroke(
                prefix + "Dot" + str(i),
                [c - 0.78, c, c + 0.78],
                [-17 + i % 3 * 1.35] * 3,
                [0.02, 0.64, 0.02],
                "#bd714a",
                0.22,
                sign,
            )


def shading_normals(vertices, joints):
    """Analytic oval normals in the ear frame for broad, stable cel shadows."""
    from .face import frame

    origin, axes = frame(joints)
    local = (np.asarray(vertices) - origin) @ axes.T * 1000
    direction = (local - [0, -33, 25]) / [85**2, 94**2, 117**2]
    return (direction / np.linalg.norm(direction, axis=1, keepdims=True)) @ axes
