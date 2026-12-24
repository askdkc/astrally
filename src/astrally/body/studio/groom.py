"""Guide sweeps and a continuous scalp in a head-local frame, in mm."""

import numpy as np


def unit(a):
    return a / np.linalg.norm(a, axis=-1, keepdims=True)


def spline(points, steps=5):
    p = np.asarray(points, dtype=float)
    t = np.linspace(0, 1, steps, endpoint=False)[None, :, None]
    d = np.gradient(p, axis=0)
    a, b, c, e = [x[:, None] for x in (p[:-1], p[1:], d[:-1], d[1:])]
    y = a + t * (c + t * (3 * (b - a) - 2 * c - e + t * (2 * (a - b) + c + e)))
    return np.vstack([y.reshape(-1, p.shape[1]), p[-1]])


def solid(rings, start, end):
    """Sweep CCW sections along local tangent, closing on two poles."""
    m, n, _ = rings.shape
    verts = np.vstack([rings.reshape(-1, 3), start, end])
    faces = []
    for i in range(m - 1):
        for j in range(n):
            a, b = i * n + j, i * n + (j + 1) % n
            faces.append((a, b, b + n, a + n))
    for j in range(n):
        a, b = j, (j + 1) % n
        faces.append((m * n, b, a))
        faces.append((m * n + 1, a + (m - 1) * n, b + (m - 1) * n))
    return verts, faces


def build(style, joints, mesh, *, rounded=False):
    from .face import frame

    centre, basis = frame(joints)
    bob = style == "A"
    colors = (
        ["#111927", "#192336", "#202e44", "#2c3c56", "#394d69", "#4f688a", "#6581a4"]
        if bob
        else ["#311c1c", "#41201a", "#54291f", "#703527", "#874633", "#a55b3f", "#c57d52"]
    )

    def emit(name, geom, shade):
        verts, faces = geom
        if rounded:
            # Carry the guides outward with the wider temples. Give the
            # forehead extra room while retaining the original nape.
            verts = verts.copy()
            verts[:, 0] *= 1.21 if name == "hairline" else 1.15
            verts[:, 1] *= np.where(verts[:, 1] < 0, 1.18 if name == "hairline" else 1.215, 1.0)
            verts[:, 2] *= 1.08
            if bob:
                # Preserve roots while combing the temple behind the eye.
                comb = {"part": 36, "sideburn": 18, "rim": 12, "flyaway": 9, "sweep": 67}
                shift = comb.get(name.split(".")[0], 0.0)
                falloff = np.clip((56 - verts[:, 2]) / 42, 0, 1)
                falloff *= np.clip((verts[:, 2] + 83) / 50, 0, 1)
                amount = shift * falloff**2 * (3 - 2 * falloff)
                verts[:, 1] += amount
                verts[:, 0] -= 0.19 * amount
                if name.startswith("back.01"):
                    verts[:, 2] += np.maximum(0, -verts[:, 2] - 38) * 0.46
                if name.split(".")[0] in {"part", "sweep", "sideburn"}:
                    verts[:, 2] += np.maximum(0, -verts[:, 2] - 39) * 0.42
        mesh("Groom • " + name, centre + verts @ basis * 0.001, faces, colors[shade])

    # Sloped scalp boundary follows the temples, with a long side and a clipped side.
    angle = np.linspace(-np.pi, np.pi, 128, endpoint=False)
    a = np.degrees(angle)
    low = np.interp(
        abs(a),
        [0, 18, 39, 57, 70, 78, 90, 100, 116, 145, 180],
        [65, 67, 57, 42, 4, 15, 20, 10, -29, -46, -51]
        if bob
        else [58, 65, 57, 37, -7, 7, 15, 12, -18, -31, -34],
    )
    low -= np.exp(-(((a + 72) / 26) ** 2)) * (34 if bob else 4)
    phi = np.linspace(0.025, 1, 36)[:, None] * np.arccos((low - 40) / 100)
    r = np.sin(phi)
    x = (81 if bob else 76) * r * np.sin(angle)
    y = -(101 if bob else 96) * r * np.cos(angle) - 18
    z = 40 + (100 if bob else 96) * np.cos(phi)
    # Enclose the upper cranium even at its widest rear section.
    lift = np.clip((z - 53) / 44, 0, 1) * (0.0 if bob else 1.0)
    x *= 1 + 0.085 * lift
    y += np.maximum(0, -np.cos(angle)) * lift * 11
    z += lift * 4
    shell = np.stack((x, y, z), -1)
    emit(
        "hairline",
        solid(
            np.vstack([shell, (shell[-1] * [0.85, 0.85, 1] + [0, 0, 3])[None]])[:, ::-1],
            [0, -18, 140],
            [0, -17, 32],
        ),
        1,
    )

    def guide(name, knots, shade, normal=(0, -1, 0), ratio=0.47, shine=0.0, split=False):
        # Each control sample encodes position and the local HALF width. Long
        # flat sections transition into fine tips without a tubular end cap.
        p = spline(knots, 7)
        width = np.maximum(0.16, p[:, 3:4])
        path = p[:, :3]
        direction = unit(np.gradient(path, axis=0))
        axes = [unit(np.cross(normal, direction[0]))]
        for a, b in zip(direction[:-1], direction[1:], strict=True):
            u = axes[-1]
            axes.append(unit(u - (a + b) * (u @ b) / max(1e-7, 1 + a @ b)))
        u = np.array(axes) * width
        v = np.cross(direction, u) * ratio
        profile = [
            (1, 0),
            (0.82, 0.49),
            (0.47, 0.81),
            (0.25, 0.89),
            (0.14, 0.83),
            (0.01, 1),
            (-0.28, 0.97),
            (-0.62, 0.75),
            (-0.93, 0.34),
            (-1, 0),
            (-0.69, -0.6),
            (0, -0.82),
            (0.64, -0.55),
        ]
        rings = np.stack([path + s * u + t * v for s, t in profile], 1)
        emit(name, solid(rings[1:-1], path[0], path[-1]), shade)
        if shine:
            m = len(path)
            ts = np.linspace(0, 1, m)
            mid = shine
            for ii, (offset, lo, hi) in enumerate(
                [
                    (-0.28, mid - 0.14, mid + 0.09),
                    (0.0, mid - 0.08, mid + 0.14),
                    (0.47, mid - 0.16, mid - 0.036),
                ]
            ):
                keep = (ts > lo) & (ts < hi)
                if keep.sum() < 4:
                    continue
                main = path[keep] + offset * u[keep] + [0.985, 1.013, 0.83][ii] * v[keep]
                size = np.sin(np.linspace(0.01, 3.13, len(main)))[:, None]
                rings = np.stack(
                    [
                        main
                        + size * (0.13 * np.cos(theta) * u[keep] + 0.06 * np.sin(theta) * v[keep])
                        for theta in np.arange(8) * np.pi / 4
                    ],
                    1,
                )
                emit(name + ".gleam", solid(rings[1:-1], main[0], main[-1]), min(6, shade + 1))
        if split:
            edge = path - 0.66 * u + 0.736 * v
            t = np.sin(np.linspace(0, np.pi, len(path)))[:, None]
            tracks = np.stack(
                [
                    edge + t * (0.035 * np.cos(h) * u + 0.055 * np.sin(h) * v)
                    for h in np.arange(6) * np.pi / 3
                ],
                1,
            )
            emit(name + ".split", solid(tracks[1:-1], edge[0], edge[-1]), max(0, shade - 2))

    if bob:
        guide(
            "part",
            [
                (29, -53, 101, 4),
                (24, -75, 125, 18),
                (-7, -81, 128, 19),
                (-54, -72, 101, 22),
                (-79, -69, 61, 16),
                (-82, -77, 13, 14),
                (-69, -71, -40, 9),
                (-49, -62, -82, 0),
            ],
            3,
            shine=0.42,
            split=True,
        )
        guide(
            "sweep",
            [
                (28, -63, 106, 2),
                (7, -91, 101, 17),
                (-27, -107, 83, 26),
                (-52, -111, 53, 23),
                (-66, -105, 13, 14),
                (-63, -92, -36, 9),
                (-48, -79, -72, 0),
            ],
            3,
            shine=0.43,
            split=True,
        )
        guide(
            "blade",
            [
                (28, -83, 98, 3),
                (16, -108, 80, 10),
                (-7, -120, 46, 10),
                (-23, -122, 22, 4),
                (-27, -117, 13, 0),
            ],
            2,
            shine=0.4,
        )
        guide(
            "forelock",
            [(25, -88, 96, 1), (20, -108, 74, 12), (9, -121, 38, 10), (-14, -119, -10, 0)],
            3,
            shine=0.44,
        )
        guide(
            "tuck",
            [
                (26, -69, 80, 2),
                (42, -91, 76, 17),
                (62, -77, 53, 12),
                (72, -51, 24, 7),
                (67, -35, -6, 0),
            ],
            2,
            shine=0.56,
        )
        guide(
            "short side",
            [
                (26, -63, 94, 3),
                (50, -57, 98, 17),
                (78, -46, 57, 14),
                (88, -26, 17, 10),
                (80, -12, -14, 0),
            ],
            3,
            shine=0.49,
            split=True,
        )
        guide(
            "rim",
            [
                (17, -45, 114, 8),
                (-27, -49, 122, 22),
                (-70, -39, 92, 26),
                (-95, -49, 42, 13),
                (-99, -58, 1, 8),
                (-85, -56, -44, 0),
            ],
            2,
            shine=0.58,
        )
        guide(
            "flyaway",
            [
                (2, -43, 126, 1),
                (-49, -63, 112, 1.2),
                (-91, -67, 64, 1.2),
                (-106, -64, 14, 0.9),
                (-93, -60, -20, 0),
            ],
            1,
        )
        guide(
            "sideburn",
            [(-37, -78, 79, 7), (-72, -66, 38, 15), (-73, -56, -24, 13), (-57, -47, -66, 0)],
            1,
        )
    else:
        # The top wave sweeps from the shortened right side to the long left
        # temple. A few isolated arcs break the large groups at different heights.
        guide(
            "crown",
            [
                (18, -51, 61, 9),
                (11, -61, 86, 26),
                (-20, -77, 115, 24),
                (-18, -69, 140, 14),
                (0, -69, 153, 7),
                (20, -65, 151, 2.8),
                (27, -60, 143, 0),
            ],
            4,
            shine=0.48,
            split=True,
        )
        guide(
            "lift", [(20, -26, 72, 13), (30, -35, 100, 22), (22, -34, 125, 11), (6, -46, 136, 0)], 3
        )
        guide(
            "S fringe",
            [
                (19, -73, 61, 4),
                (10, -101, 80, 16),
                (-8, -115, 85, 17),
                (-17, -118, 64, 13),
                (-10, -121, 40, 8),
                (-15, -129, 29, 5),
                (-26, -116, 28, 0),
            ],
            4,
            shine=0.49,
            split=True,
        )
        guide(
            "left wave",
            [
                (9, -72, 92, 8),
                (-22, -91, 91, 20),
                (-51, -86, 98, 17),
                (-64, -77, 111, 7),
                (-57, -68, 122, 0),
            ],
            3,
            shine=0.46,
            split=True,
        )
        guide(
            "left break",
            [
                (-16, -73, 100, 4),
                (-44, -83, 85, 14),
                (-77, -66, 84, 16),
                (-87, -55, 107, 8),
                (-77, -43, 120, 0),
            ],
            4,
            shine=0.53,
        )
        guide(
            "hook",
            [
                (-12, -95, 72, 7),
                (-34, -109, 64, 19),
                (-45, -108, 47, 11),
                (-52, -103, 35, 5),
                (-43, -98, 23, 0),
            ],
            3,
            shine=0.48,
        )
        guide(
            "temple",
            [
                (-32, -76, 64, 10),
                (-60, -91, 57, 17),
                (-75, -83, 33, 17),
                (-91, -71, 12, 6),
                (-81, -61, 4, 0),
            ],
            2,
            shine=0.42,
            split=True,
        )
        guide(
            "low wave",
            [
                (-52, -39, 64, 6),
                (-71, -65, 48, 17),
                (-92, -65, 27, 12),
                (-104, -59, 12, 6),
                (-101, -57, -1, 0),
            ],
            3,
            shine=0.56,
        )
        guide(
            "low tip",
            [(-47, -38, 73, 4), (-70, -46, 65, 22), (-99, -49, 53, 7), (-113, -46, 32, 0)],
            4,
        )
        guide(
            "long point",
            [(-48, -43, 78, 6), (-63, -48, 67, 20), (-89, -45, 66, 10), (-106, -39, 74, 0)],
            3,
        )
        guide(
            "right curl",
            [
                (22, -71, 64, 5),
                (41, -91, 78, 15),
                (65, -73, 74, 17),
                (79, -61, 59, 10),
                (90, -58, 57, 5),
                (96, -57, 68, 0),
            ],
            4,
            shine=0.48,
            split=True,
        )
        guide(
            "ripple",
            [(33, -53, 87, 12), (56, -52, 90, 18), (71, -40, 102, 6), (66, -36, 115, 0)],
            3,
            shine=0.4,
        )
        guide(
            "short fringe",
            [(23, -82, 64, 4), (41, -92, 64, 9), (55, -83, 56, 10), (49, -88, 45, 0)],
            3,
        )
        guide(
            "right temple",
            [(41, -48, 79, 9), (66, -48, 53, 19), (84, -45, 46, 11), (88, -40, 32, 0)],
            2,
            shine=0.53,
        )
        guide(
            "side kick",
            [(-52, -24, 49, 8), (-75, -26, 38, 19), (-96, -34, 36, 7), (-110, -36, 44, 0)],
            2,
        )
        guide(
            "parting fan",
            [
                (12, -43, 72, 13),
                (-12, -79, 94, 20),
                (-40, -70, 104, 18),
                (-42, -68, 119, 6),
                (-32, -64, 123, 0),
            ],
            3,
            shine=0.49,
            split=True,
        )
        guide(
            "lift right",
            [(16, -66, 77, 12), (26, -66, 110, 16), (23, -62, 129, 10), (8, -55, 141, 0)],
            4,
            shine=0.40,
        )
        guide(
            "curl left",
            [
                (-23, -80, 79, 6),
                (-31, -103, 61, 14),
                (-56, -101, 53, 9),
                (-62, -92, 40, 5),
                (-54, -83, 29, 0),
            ],
            3,
            shine=0.38,
        )
        guide(
            "low left",
            [(-51, -68, 50, 10), (-76, -64, 36, 15), (-87, -52, 8, 9), (-74, -56, -9, 0)],
            2,
            split=True,
        )
        guide(
            "side right",
            [
                (42, -41, 72, 19),
                (64, -47, 64, 14),
                (73, -54, 45, 9),
                (90, -50, 30, 6),
                (90, -46, 19, 0),
            ],
            3,
            shine=0.37,
        )
        guide(
            "up flick",
            [(18, -34, 114, 6), (36, -37, 137, 7), (38, -46, 146, 2.6), (32, -46, 151, 0)],
            3,
        )
        guide(
            "outward left",
            [
                (-16, -47, 112, 5),
                (-60, -65, 105, 17),
                (-83, -65, 90, 11),
                (-95, -63, 89, 6),
                (-107, -59, 102, 0),
            ],
            3,
            shine=0.55,
        )
        guide(
            "swept left",
            [
                (-35, -84, 63, 6),
                (-66, -96, 61, 14),
                (-95, -74, 46, 10),
                (-105, -62, 25, 6),
                (-102, -57, 10, 0),
            ],
            3,
            shine=0.54,
        )
        guide(
            "short right",
            [
                (45, -46, 80, 10),
                (69, -61, 68, 15),
                (86, -61, 60, 10),
                (100, -52, 64, 3),
                (103, -48, 74, 0),
            ],
            3,
            shine=0.49,
        )
        guide(
            "back left",
            [
                (-20, 31, 102, 13),
                (-59, 60, 83, 20),
                (-82, 45, 54, 16),
                (-101, 20, 43, 8),
                (-106, 18, 51, 0),
            ],
            2,
            (-0.6, 0.8, 0.2),
            shine=0.52,
        )
        guide(
            "back right",
            [
                (21, 25, 115, 8),
                (62, 36, 97, 18),
                (77, 34, 68, 21),
                (87, 22, 49, 10),
                (88, 17, 38, 0),
            ],
            3,
            (0.7, 0.6, 0.25),
            shine=0.55,
        )
        guide(
            "nape fringe",
            [
                (14, 55, 104, 6),
                (7, 83, 75, 17),
                (-22, 86, 49, 16),
                (-44, 71, 30, 11),
                (-48, 65, 20, 3),
                (-44, 68, 12, 0),
            ],
            3,
            (0, 1, 0.2),
            shine=0.54,
        )
    if bob:
        guide(
            "central fall",
            [
                (24, -12, 129, 4),
                (18, 42, 125, 15),
                (6, 82, 78, 21),
                (-8, 91, 28, 17),
                (-17, 73, -24, 10),
                (-13, 52, -52, 0),
            ],
            3,
            normal=(0, 1, 0),
            ratio=0.39,
            shine=0.46,
            split=True,
        )
    else:
        guide(
            "central crest",
            [
                (21, -72, 60, 5),
                (27, -99, 79, 14),
                (16, -98, 103, 18),
                (-8, -89, 114, 14),
                (-23, -77, 135, 5),
                (-15, -68, 149, 0),
            ],
            3,
            shine=0.47,
            split=True,
        )
    # Staggered rear guide fans. Roots follow a parting, never a circular band.
    for i, (angle, width, drop) in enumerate(
        [
            (-104, 20, 14),
            (-83, 24, -8),
            (-60, 26, 9),
            (-45, 17, 0),
            (-27, 27, -7),
            (-6, 25, 0),
            (19, 20, 5),
            (39, 24, -8),
            (61, 23, 7),
            (80, 22, 6),
            (97, 16, 23),
        ]
    ):
        s, c = np.sin(np.deg2rad(angle)), np.cos(np.deg2rad(angle))
        if bob:
            z = -46 + drop + 21 * s
            p = [
                (22, -42, 99, 4),
                (25 + 32 * s, -12 + 33 * c, 127, width),
                (10 + 72 * s, -9 + 68 * c, 93, width),
                (85 * s, -18 + 98 * c, 40, width),
                (74 * s + 5, -9 + 85 * c, -5, width * 0.76),
                (62 * s + 11, -12 + 71 * c, z, 0),
            ]
        else:
            # Sweep the silhouette diagonally and curl tips back under their neighbours.
            h = [27, 31, 21, 59, 40, 47, 23, 46, 31, 55, 40][i]
            offs = [0.6, -0.38, -0.62, -0.24, -0.46, 0.22, 0.41, 0.56, 0.31, 0.24, 0.55][i]
            x, y = np.sin(np.deg2rad(angle) + offs), np.cos(np.deg2rad(angle) + offs)
            p = [
                (15, -32, 100, 6),
                (36 * s, -14 + 50 * c, 126 + drop * 0.5, width * 0.91),
                (s * 65 - 14 * c, -18 + c * 83 + 10 * s, 94 + drop, width),
                (x * 87, -15 + y * 98, h + 12, width * 0.72),
                (x * 89 - 9 * y, -14 + 101 * y + 9 * x, h - 2, width * 0.38),
                (x * 82 - 19 * y, -10 + 98 * y + 19 * x, h + 1, 2.6),
                (x * 86 - 22 * y, -10 + 102 * y + 21 * x, h + 13, 0),
            ]
        guide(f"back.{i:02d}", p, 2 + i % 2, (s, c, 0.18), 0.48, 0.53 if i % 3 == 0 else 0.0, True)
        if not bob and i in [1, 3, 5, 7, 9]:
            p2 = [(a - 12 * c, b + 13 * s, d + 12 + 3 * np.sin(i), w * 0.41) for a, b, d, w in p]
            guide(f"layer.{i:02d}", p2, 3 + i % 3, (s, c, 0.12), 0.6, 0.46)
