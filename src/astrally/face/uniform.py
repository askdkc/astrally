"""Sample independently editable garment surfaces in the fitted bust frame."""

import numpy as np


def tailored_layers(geometry):
    """Cut a stand-collar shirt, waistcoat and hardware using the fitted cage."""
    parts = {}
    x, _, z = geometry["female"].T
    breadth = float(np.percentile(abs(x[(z > 1.33) & (z < 1.39)]), 99))
    navy = np.array([0.075, 0.114, 0.187])
    ivory = np.array([0.958, 0.939, 0.912])

    def panel(name, grid, color, keep=None):
        # The local derivatives give each surface its own continuous tangent
        # footprint, including the steep shoulder and the folded collar tips.
        dv, du = np.gradient(grid, axis=(0, 1))
        normal = np.cross(dv, du)
        normal /= np.maximum(np.linalg.norm(normal, axis=2, keepdims=True), 1e-9)
        if keep is None:
            keep = np.ones(grid.shape[:2], bool)
        cloud = np.zeros((keep.sum(), 25), "f")
        cloud[:, :3] = grid[keep]
        cloud[:, 3:12] = np.stack([0.83 * du, 0.83 * dv, normal * 0.0004], axis=-1)[keep].reshape(
            -1, 9
        )
        cloud[:, 12] = 3.2
        light = (
            0.91
            + 0.055 * abs(normal[:, :, 1])
            + 0.06 * abs(normal[:, :, 2])
            - 0.045 * normal[:, :, 0]
        )
        cloud[:, 13:16] = (np.asarray(color) * light[:, :, None])[keep]
        parts[name] = cloud

    def width(h):
        return (
            np.interp(
                h,
                [0.102, 0.119, 0.123, 0.128, 0.134, 0.141, 0.151, 0.171, 0.207, 0.274, 0.35],
                [0.045, 0.05, 0.066, 0.099, 0.131, 0.151, 0.171, 0.187, 0.194, 0.209, 0.216],
            )
            * breadth
            / 0.188
        )

    def depth(h):
        return np.interp(
            h,
            [0.10, 0.12, 0.13, 0.16, 0.2, 0.245, 0.3, 0.35],
            [0.043, 0.052, 0.065, 0.084, 0.098, 0.11, 0.117, 0.12],
        )

    def front(x, h, off=0):
        return -0.042 + (depth(h) + off) * np.sqrt(np.clip(1 - (x / (width(h) + off)) ** 2, 0, 1))

    def wrap(angle, h, w, d, cz):
        fold = 0.0016 * np.sin(41 * angle + 22 * h) * np.clip((h - 0.14) / 0.08, 0, 1)
        return np.stack(((w + fold) * np.sin(angle), -h, (d + fold) * np.cos(angle) + cz), axis=2)

    angle, h = np.meshgrid(
        np.linspace(-np.pi, np.pi, 96, endpoint=False), np.linspace(0.036, 0.129, 39)
    )
    neck = wrap(angle, h, 0.041 - 0.006 * np.exp(-(((h - 0.085) / 0.035) ** 2)), 0.047, -0.047)
    panel("neck", neck, [0.895, 0.613, 0.461])
    a, h = np.meshgrid(
        np.linspace(-np.pi, np.pi, 144, endpoint=False), np.linspace(0.111, 0.146, 24)
    )
    liner = wrap(a, h, np.minimum(width(h), 0.057), depth(h) + 0.002, -0.042)
    panel("underfold", liner, ivory * 0.76, np.cos(a) < 0.90)

    angle, h = np.meshgrid(
        np.linspace(-np.pi, np.pi, 336, endpoint=False),
        np.r_[np.linspace(0.116, 0.149, 32, endpoint=False), np.linspace(0.149, 0.33, 78)],
    )
    shell = wrap(angle, h, width(h), depth(h), -0.042)
    p = shell[:, :, 0]
    opening = np.clip((0.247 - h) * 0.45, 0, 0.058)

    # Cut the back armscye farther inward, leaving the sleeve head visible.
    def opening_width(height, rear):
        # The shoulder seam meets at one common point before the back
        # armhole curves inwards. Use the same curve on the sleeve cap.
        ease = np.clip((height - 0.138) / 0.042, 0, 1)
        return (
            0.132
            + 0.008 * np.clip((height - 0.14) * 8, 0, 1)
            - 0.019 * rear * ease**2 * (3 - 2 * ease)
        )

    armhole = opening_width(h, np.cos(angle) < 0)
    vest = ((abs(p) >= opening) | (np.cos(angle) < 0)) & (abs(p) < armhole)
    shirt = ~vest
    seam = (abs(abs(p) - opening) < 0.004) & (np.cos(angle) > 0)
    sleeve = (abs(p) > armhole - 0.002) & (h > 0.135)
    shading = (
        1 - 0.11 * np.exp(-(((abs(p) - 0.143) / 0.009) ** 2)) - 0.04 * np.cos(115 * p + 24 * h)
    )
    panel("shirt", shell, ivory * shading[:, :, None], shirt | seam | sleeve)
    # Sample each binding continuously along its pattern edge. This keeps
    # the silhouette stable where the sleeve and vest grids meet.
    strips = []
    for sign in (-1, 1):
        for back in (False, True):
            u, v = np.meshgrid(np.linspace(0, 1, 71), h[:, 0])
            span = width(v)
            limit = opening_width(v, back)
            centre = 0 if back else np.clip((0.247 - v) * 0.45, 0, 0.058)
            begin = np.arcsin(np.minimum(centre / span, 0.999))
            stop = np.arcsin(np.minimum(limit / span, 1.0))
            phi = begin + u * (stop - begin)
            phi = (np.pi - phi if back else phi) * sign
            panel_grid = wrap(phi, v, span + 0.004, depth(v) + 0.004, -0.042)
            px = panel_grid[:, :, 0]
            shade = 0.96 + 0.048 * np.sin(34 * px + 7 * v) + 0.024 * np.cos(94 * px + 13 * v)
            shade *= 1 - 0.21 * np.exp(-(((u - 0.98) / 0.018) ** 2))
            panel("vest", panel_grid, navy * shade[:, :, None])
            strips.append(parts.pop("vest"))
    parts["vest"] = np.vstack(strips)
    angle, u = np.meshgrid(np.linspace(-np.pi, np.pi, 140, endpoint=False), np.linspace(0, 1, 20))
    h = 0.087 + 0.031 * np.maximum(0, np.cos(angle)) ** 2 + 0.032 * u
    collar = wrap(angle, h, 0.047 + 0.008 * u, 0.052 + 0.009 * u, -0.043)
    panel("stand", collar, ivory * 0.92)

    def patch(name, corners, color, off, nu, nv):
        u, v = np.meshgrid(np.linspace(0, 1, nu), np.linspace(0, 1, nv))
        u = u[:, :, None]
        v = v[:, :, None]
        a, b, c, d = np.asarray(corners)
        xy = (1 - v) * ((1 - u) * a + u * b) + v * ((1 - u) * d + u * c)
        x, h = xy[:, :, 0], xy[:, :, 1]
        zz = front(x, h, off)
        if name.startswith("collar"):
            zz += 0.002 * np.sin(np.pi * u[:, :, 0]) + 0.001 * v[:, :, 0]
            # Fold back into the stand at the upper corner.
            zz = np.maximum(zz, 0.001 - 0.019 * u[:, :, 0])
            color = color * (
                0.91 + 0.07 * u - 0.05 * v + 0.10 * np.exp(-(((v - 0.89) / 0.055) ** 2))
            )
        grid = np.stack([x, -h, zz], axis=2)
        panel(name, grid, color)

    def button(name, x, h, off, size, color):
        a, r = np.meshgrid(np.linspace(0, 2 * np.pi, 24, endpoint=False), np.linspace(0.08, 1, 7))
        z = front(x, h, off)
        grid = np.stack(
            [
                x + size * r * np.cos(a),
                -h + size * r * np.sin(a),
                z + size * 0.32 * np.sqrt(1 - r**2),
            ],
            axis=2,
        )
        highlight = 0.87 + 0.07 * np.cos(a) * r + 0.12 * (r > 0.82)
        panel(name, grid, highlight[:, :, None] * color)

    patch(
        "placket",
        [(-0.006, 0.119), (0.006, 0.119), (0.006, 0.244), (-0.006, 0.244)],
        ivory * 0.89,
        0.0015,
        10,
        80,
    )
    for s, side in [(-1, "r"), (1, "l")]:
        patch(
            "collar_" + side,
            [(s * 0.001, 0.122), (s * 0.042, 0.101), (s * 0.050, 0.125), (s * 0.036, 0.159)],
            ivory,
            0.004,
            35,
            32,
        )
        patch(
            "tab_" + side,
            [(s * 0.063, 0.125), (s * 0.130, 0.139), (s * 0.133, 0.147), (s * 0.061, 0.134)],
            navy * 0.59,
            0.010,
            52,
            8,
        )
        button("stud_" + side, s * 0.079, 0.133, 0.012, 0.0045, [0.35, 0.365, 0.42])
        patch(
            "edge_" + side,
            [(s * 0.056, 0.128), (s * 0.059, 0.128), (s * 0.002, 0.247), (0, 0.247)],
            navy * 1.35,
            0.006,
            4,
            95,
        )
    patch(
        "pocket_lip",
        [(0.045, 0.202), (0.119, 0.195), (0.119, 0.197), (0.045, 0.204)],
        navy * 1.50,
        0.009,
        76,
        4,
    )
    for i, h in enumerate([0.135, 0.172, 0.210, 0.265]):
        button(
            f"button_{i}",
            0,
            h,
            0.006 if i < 3 else 0.009,
            0.0031 if i < 3 else 0.0065,
            ivory if i < 3 else np.array([0.096, 0.106, 0.14]),
        )
    patch(
        "welt",
        [(0.045, 0.204), (0.119, 0.197), (0.119, 0.206), (0.045, 0.213)],
        navy * 0.75,
        0.008,
        54,
        8,
    )
    return parts


def locks(hair):
    """Comb separate tapered locks over the registered crown and cheek guides."""
    from .studio import _axes

    rng = np.random.default_rng(248)
    top = float(np.percentile(hair[:, 1], 99.8))
    side = float(np.percentile(abs(hair[:, 0]), 99.8))
    t = np.linspace(0.0, 1.0, 48)
    clouds = []
    for sign in [-1, 1]:
        for angle in np.linspace(1.115, np.pi, 194):
            # Grouping the strand paths in locks keeps their flow coherent.
            phase = angle + 0.032 * np.sin(9 * angle) + rng.normal(0, 0.006)
            temple = np.clip((1.39 - angle) / 0.63, 0, 1)
            tip = -0.067 - 0.053 * temple + 0.010 * np.sin(15 * angle) + rng.normal(0, 0.005)
            end = 1.85 + 0.23 * temple
            arc = np.minimum(t * 2.95, end)
            radius = side * (1.001 + 0.02 * np.sin(phase * 15) + rng.normal(0, 0.009))
            elevation = np.cos(arc) * (0.115) + top - 0.115
            height = elevation + (tip - elevation) * np.maximum(
                0, (t - end / 2.95) / (1 - end / 2.95)
            )
            sweep = (
                phase + 0.13 * np.sin(np.pi * t) - 0.105 * t**3 + 0.042 * np.sin(5 * t + angle * 4)
            )
            width = radius * np.sin(arc) * (1 - 0.12 * t**4)
            x = sign * width * np.sin(sweep)
            z = -0.043 + width * 1.17 * np.cos(sweep) + 0.004 * temple * t
            pts = np.column_stack([x, height, z])
            tangent = np.gradient(pts, axis=0)
            normal = pts - [0, 0.013, -0.043]
            normal /= np.linalg.norm(normal, axis=1, keepdims=True)
            fiber = np.zeros((len(t), 25), "f")
            fiber[:, :3] = pts
            fiber[:, 12] = np.clip(1.22 - 6 * t**9, -5, 1.5)
            sheen = np.exp(-(((t - 0.315 - 0.033 * np.sin(phase * 5)) / 0.108) ** 2))
            pigment = 1.06 + 0.13 * np.sin(phase * 19) + rng.uniform(-0.37, 0.37)
            fiber[:, 13:16] = np.array([0.228, 0.14, 0.091]) * pigment * (1 + 0.86 * sheen[:, None])
            # Tangential highlights change with the viewing direction.
            highlights = 0.044 * (0.4 + sheen) * pigment
            fiber[:, 16:25:3] = -sign * highlights[:, None] * [1, 0.91, 0.81]
            tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
            _axes(fiber, normal, tangent, 0.00078 * (1 - 0.82 * t[:, None] ** 6), 0.0041, 0.00072)
            clouds.append(fiber)
    return np.vstack(clouds)
