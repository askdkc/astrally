"""Editable standing outfit study. MHR70, metres, Z up, front -Y."""

import numpy as np
from numpy import cos, exp, pi, sin


def unit(v):
    return v / np.maximum(1e-10, np.linalg.norm(v, axis=-1, keepdims=True))


def frame(j):
    x = j[5] - j[6] + j[9] - j[10]
    x[2] = 0
    x = unit(x)
    return np.stack((x, [-x[1], x[0], 0], [0, 0, 1]))


def skin_mask(style, xyz, joints):
    rot = frame(joints)
    j = joints @ rot.T
    v = xyz @ rot.T
    x, y, z = v.T
    s = j[5:7].mean(0)
    bare = z > s[2] - (0.047 if style == "B" else -0.036)
    if style == "A":
        bare &= z > s[2] + 0.036 + 0.020 * np.clip((abs(x - s[0]) - 0.018) / 0.042, 0, 1)
    else:
        bare &= (abs(x - s[0]) < 0.052) | (z > s[2] + 0.097)
        bare |= (z > s[2] - 0.052) & (y < s[1] - 0.016) & (abs(x - s[0]) < 0.068)
    for i, w in enumerate((62, 41)):
        sign = 1 - 2 * i
        arm = z < (j[i + 5, 2] - 0.126 if style == "A" else j[w, 2] + 0.038)
        arm &= z > j[w, 2] - 0.23
        threshold = np.interp(
            z,
            [j[w, 2], j[7 + i, 2], j[5 + i, 2]],
            [j[w, 0] * sign - 0.10, j[7 + i, 0] * sign - 0.055, j[5 + i, 0] * sign - 0.052],
        )
        bare |= arm & (sign * x > np.maximum(0.153, threshold))
        bare |= (z > j[i + 13, 2] - 0.009) & (z < j[i + 13, 2] + 0.081) & (sign * x > 0)
    return bare


def build(style, xyz, joints, mesh):
    loose = style == "B"
    rot = frame(joints)
    j = joints @ rot.T
    hip, sh = j[9:11].mean(0), j[5:7].mean(0)
    floor = xyz[:, 2].min()
    bottom = "#3e3845" if loose else "#184852"
    main = "#fc6223" if loose else "#258785"
    edge = "#dd4917" if loose else "#146a70"
    cream = "#fff1ce"
    graphite = "#272534"
    metal = "#d1c5aa"
    a = np.linspace(0, 2 * pi, 56, endpoint=False)[None, :]

    def loft(name, p, col, reverse=False, wrap=True, seat=None):
        p = np.asarray(p)
        rows, n, _ = p.shape
        at = np.arange((rows - 1) * n).reshape(rows - 1, n)
        nx = np.roll(at, -1, axis=1)
        f = np.stack([at, nx, nx + n, at + n], axis=-1)
        if not wrap:
            f = f[:, :-1]
        if reverse:
            f = f[..., ::-1]
        if seat is not None:
            # End the two inside walls at the matching crotch line.
            f = np.concatenate((f[:seat].reshape(-1, 4), f[seat:, : n // 2].reshape(-1, 4)))
            p = p.reshape(-1, 3)
            ids, remap = np.unique(f.ravel(), return_inverse=True)
            return mesh(name, p[ids] @ rot, remap.reshape(-1, 4), col, layout=(rows, n, wrap, ids))
        return mesh(
            name, p.reshape(-1, 3) @ rot, f.reshape(-1, 4), col, layout=(rows, n, wrap, None)
        )

    def cord(name, path, r, col):
        path = np.asarray(path)
        d = unit(np.gradient(path, axis=0))
        v = unit(np.cross(d, np.eye(3)[np.argmin(np.max(abs(d), axis=0))]))
        u = np.cross(d, v)
        ang = a[:, ::7, None]
        loft(
            name, path[:, None, :] + r * (v[:, None, :] * cos(ang) + u[:, None, :] * sin(ang)), col
        )

    def profile(t, knots):
        x, *values = np.array(knots).T
        return [np.interp(t, x, c) for c in values]

    def stack(x, y, z):
        return np.stack(np.broadcast_arrays(x, y, z), axis=-1)

    def bell(t, c, w):
        return exp(-(((t - c) / w) ** 2))

    def shirt(t, b, coat=False, raise_by=0):
        # Levels are measured from pelvis (0) to shoulder (1).
        if coat:
            k = [
                (0.405, 0.137, 0.108),
                (0.478, 0.142, 0.111),
                (0.51, 0.167, 0.123),
                (0.57, 0.176, 0.133),
                (0.68, 0.172, 0.135),
                (0.763, 0.172, 0.144),
                (0.8, 0.173, 0.145),
                (0.837, 0.175, 0.144),
                (0.94, 0.183, 0.122),
                (1.02, 0.188, 0.102),
                (1.065, 0.162, 0.087),
                (1.11, 0.103, 0.075),
                (1.14, 0.093, 0.08),
                (1.24, 0.125, 0.102),
            ]
            crease = (0.005 * sin(11 * b + 8 * t) + 0.005 * sin(19 * b - 11 * t)) * bell(
                t, 0.565, 0.084
            )
            crease += 0.004 * sin(9 * b + 4 * t) * bell(t, 0.84, 0.24)
            crease += 0.0011 * cos(86 * b) * (t < 0.48)
        else:
            k = [
                (-0.007, 0.17, 0.116),
                (0.07, 0.165, 0.111),
                (0.19, 0.152, 0.102),
                (0.36, 0.112, 0.085),
                (0.46, 0.106, 0.079),
                (0.64, 0.12, 0.087),
                (0.74, 0.135, 0.102),
                (0.78, 0.137, 0.105),
                (0.82, 0.14, 0.104),
                (0.91, 0.147, 0.093),
                (1.025, 0.166, 0.08),
                (1.075, 0.13, 0.071),
                (1.117, 0.078, 0.072),
                (1.182, 0.066, 0.066),
            ]
            crease = (
                0.0045
                * sin(59 * t + 4 * cos(b * 2) + sin(3 * b))
                * bell(t, 0.32, 0.15)
                * sin(b) ** 2
            )
            crease += 0.0035 * sin(42 * t + 3 * sin(b * 2)) * bell(t, 0.106, 0.082)
        rx, ry = profile(t, k)
        rx = rx + raise_by + crease
        ry = ry + raise_by + crease
        if loose and not coat:
            rx += 0.016 - 0.029 * bell(t, 1.075, 0.067)
            ry += 0.011 - 0.012 * bell(t, 1.075, 0.057)
        cx = hip[0] + (sh[0] - hip[0]) * t
        cy = hip[1] + (sh[1] - hip[1]) * t - 0.012 * bell(t, 0.53, 0.29)
        cy -= 0.013 * bell(t, 0.78, 0.105) + 0.012 * np.maximum(0, t - 1) * 4
        z = hip[2] + (sh[2] - hip[2]) * t
        if coat:
            z = z + 0.018 * cos(b) * bell(t, 0.44, 0.1)
        if loose and not coat:
            z = z - 0.053 * np.maximum(0, cos(b)) ** 2 * bell(t, 1.09, 0.12)
        return stack(cx + rx * sin(b), cy - ry * cos(b), z)

    # Underlayer and rolled hem.
    top = 1.073 if loose else 1.158
    t = np.linspace(-0.007, top, 92)[:, None]
    under = bottom if loose else main
    loft("Base layer" if loose else "Velocity jersey", shirt(t, a), under)
    for tt, col, label in [
        (-0.007, graphite if loose else edge, "Hem binding"),
        (top - 0.019, graphite if loose else edge, "Neck binding"),
    ]:
        loft(
            label,
            shirt(
                tt + np.array([0, 0.003, 0.016, 0.019])[:, None],
                a,
                False,
                np.array([-0.006, 0.002, 0.002, -0.004])[:, None],
            ),
            col,
        )
    if not loose:
        neck = shirt(top, a)
        anchor = neck.mean(axis=1, keepdims=True)
        inner = anchor + 0.53 * (neck - anchor)
        loft("Collar return", np.concatenate((neck, inner)), edge)
    for s in (-1, 1):
        if not loose:
            t = np.linspace(0.012, 0.715, 74)[:, None]
            b = np.interp(
                t, [0, 0.56, 0.81, 0.945, 1.075, 1.105], [0.89, 0.94, 1.17, 0.91, 0.47, 0.49]
            )
            cord("Princess seam", shirt(t, s * b, False, 0.001)[:, 0], 0.00135, edge)
            t = np.linspace(0.716, 1.11, 53)[:, None]
            b = np.interp(t, [0.716, 0.8, 0.92, 1.07, 1.11], [1.25, 1.16, 0.95, 0.46, 0.49])
            width = np.interp(
                t, [0.716, 0.81, 0.935, 1.06, 1.11], [0.009, 0.112, 0.119, 0.065, 0.083]
            )
            loft(
                "Ivory raglan",
                shirt(t, s * b + width * np.linspace(-1, 1, 7), False, 0.0024),
                cream,
                False,
                False,
            )
    if loose:
        # Open bomber, two zipper tapes that meet at the slider.
        t = np.linspace(0.405, 1.24, 82)[:, None]
        gap = np.interp(
            t,
            [0.405, 0.64, 0.69, 0.84, 0.97, 1.07, 1.14, 1.24],
            [0.018, 0.017, 0.035, 0.16, 0.29, 0.48, 0.74, 1.19],
        )
        b = gap + np.linspace(0, 1, 105) * (2 * pi - 2 * gap)
        p = shirt(t, b, True)
        loft("Flight jacket", p, main, False, False)
        loft("Collar facing", shirt(t[-18:], b[-18:], True, -0.003), edge, True, False)
        loft("Waist rib", shirt(t[:8], b[:8], True, 0.0025), edge, False, False)
        cord("Stand collar welt", p[-1], 0.0035, edge)
        cord("Elastic waist", p[0], 0.003, edge)
        for path in [p[:, 0], p[:, -1]]:
            cord("Zip tape", path, 0.005, graphite)
            cord("Zip teeth", path + [0, -0.0032, 0], 0.00275, metal)
        pull = shirt(0.65, 0, True, 0.004)
    else:
        path = shirt(np.linspace(0.865, top, 40), 0, False, 0.002)
        cord("Half zip tape", path, 0.0055, graphite)
        cord("Zip teeth", path + [0, -0.003, 0], 0.0036, cream)
        pull = path[-9]
    w = 0.007 if loose else 0.0045
    z = np.array([-0.034, -0.033, -0.03, -0.014, -0.009, -0.003, 0.002])[:, None]
    r = np.array([0.35, 1, 1, 0.52, 0.92, 0.84, 0.41])[:, None] * w
    loft("Slider", pull + stack(r * sin(a), -0.006 - r * cos(a) * 0.62 + z * 0.29, z), metal)

    def side_parts(i, sign):
        shoulder, elbow, wrist = j[5 + i], j[7 + i], j[[62, 41][i]]

        # t goes from wrist towards shoulder. Ring normal follows forearm at cuff.
        def sleeve(t, b, offset=0):
            k = (
                [
                    (-0.018, 0.036),
                    (0.058, 0.038),
                    (0.074, 0.062),
                    (0.105, 0.083),
                    (0.17, 0.095),
                    (0.27, 0.10),
                    (0.38, 0.087),
                    (0.48, 0.078),
                    (0.68, 0.08),
                    (0.9, 0.077),
                    (1, 0.069),
                    (1.055, 0.05),
                    (1.081, 0.024),
                    (1.092, 0.004),
                ]
                if loose
                else [
                    (0.745, 0.052),
                    (0.776, 0.052),
                    (0.85, 0.056),
                    (0.92, 0.054),
                    (1, 0.055),
                    (1.05, 0.044),
                    (1.079, 0.025),
                    (1.09, 0.003),
                ]
            )
            (r,) = profile(t, k)
            r = r + 0 * b
            if loose:
                r += 0.0013 * cos(32 * b) * (t < 0.065)
                r += bell(t, 0.132, 0.058) * (
                    0.006 * cos(12 * b + 4 * t) + 0.005 * sin(7 * b + 18 * t)
                )
                r += 0.007 * sin(5 * b + 7 * t) * bell(t, 0.33, 0.21) + 0.005 * sin(
                    30 * t + 2 * sin(3 * b)
                ) * bell(t, 0.475, 0.099)
            else:
                r += 0.002 * sin(40 * t + 3 * cos(b * 2)) * bell(t, 0.827, 0.052)
            r += offset
            center = (
                wrist
                + np.minimum(t * 2, 1) * (elbow - wrist)
                + np.maximum(t * 2 - 1, 0) * (shoulder - elbow)
            )
            center[:, 0] -= sign * 0.042 * np.maximum(0, t[:, 0] - 0.97) / 0.12
            axis = unit(np.gradient(center, axis=0))
            blend = np.clip((t - 0.08) / 0.3, 0, 1)
            axis = unit(axis * (1 - blend) + blend * [0, 0, 1])
            ux = unit(np.cross([0, 1, 0], axis))
            uy = np.cross(axis, ux)
            return (
                center[:, None, :]
                + ux[:, None, :] * (r * sin(b))[..., None]
                - uy[:, None, :] * (r * cos(b))[..., None]
            )

        start = -0.018 if loose else 0.716
        t = np.linspace(start, 1.09, 87 if loose else 31)[:, None]
        p = sleeve(t, a)
        loft("Balloon sleeve" if loose else "Cap sleeve", p, main)
        t = np.linspace(start, 0.061 if loose else 0.741, 10)[:, None]
        p = sleeve(t, a, 0.0019)
        loft("Sleeve cuff", p, edge)
        lip = p[0].mean(0)
        loft("Cuff return", np.array([lip + 0.49 * (p[0] - lip), p[0]]), edge)
        if loose:
            t = np.linspace(0.898, 1.08, 18)[:, None]
            panel = sleeve(
                t,
                sign * 0.35
                + np.linspace(-1, 1, 17) * np.interp(t, [0.898, 1, 1.08], [0.03, 0.78, 1.15]),
                0.003,
            )
            loft("Sunrise shoulder insert", panel, "#ffc456", False, False)
        ankle, knee, pelvis = j[13 + i], j[11 + i], j[9 + i]

        def leg(t, b, offset=0):
            k = (
                [
                    (0.095, 0.041, 0.046),
                    (0.139, 0.042, 0.046),
                    (0.16, 0.063, 0.069),
                    (0.19, 0.069, 0.073),
                    (0.26, 0.064, 0.071),
                    (0.34, 0.076, 0.08),
                    (0.465, 0.067, 0.077),
                    (0.55, 0.078, 0.083),
                    (0.7, 0.095, 0.10),
                    (0.83, 0.101, 0.112),
                    (0.91, 0.098, 0.114),
                    (1.12, 0.081, 0.09),
                ]
                if loose
                else [
                    (0.095, 0.038, 0.045),
                    (0.174, 0.037, 0.046),
                    (0.25, 0.041, 0.047),
                    (0.348, 0.053, 0.057),
                    (0.405, 0.051, 0.053),
                    (0.465, 0.043, 0.048),
                    (0.51, 0.047, 0.054),
                    (0.59, 0.052, 0.057),
                    (0.73, 0.066, 0.076),
                    (0.837, 0.081, 0.09),
                    (0.918, 0.084, 0.096),
                    (1.12, 0.078, 0.08),
                ]
            )
            rx, ry = profile(t, k)
            crease = bell(t, 0.486, 0.056) * 0.0027 * sin(83 * t + 4 * sin(b))
            if loose:
                crease += 0.006 * bell(t, 0.198, 0.051) * cos(10 * b + 22 * t) + 0.001 * cos(
                    b * 36
                ) * (t < 0.14)
                crease += 0.0065 * sin(42 * t + 4 * sin(b + 1.7 * t)) * bell(t, 0.454, 0.139)
                crease += 0.005 * cos(7 * b + 4 * t) * bell(t, 0.826, 0.168)
            rx = rx + crease + offset
            ry = ry + crease + offset
            c = (
                ankle
                + np.minimum(2 * t, 1) * (knee - ankle)
                + np.maximum(2 * t - 1, 0) * (pelvis - knee)
            )
            x = c[:, 0:1] + sign * (rx * sin(b) + 0.007 * bell(t, 0.1, 0.15))
            y = (
                c[:, 1:2]
                - ry * cos(b)
                + 0.015 * bell(t, 0.343, 0.111)
                + 0.017 * bell(t, 0.128, 0.128)
            )
            z = c[:, 2:3]
            # Merge into the seat. Stop the two medial walls at the crotch.
            q = np.clip((t - (0.78 if loose else 0.85)) / 0.147, 0, 1)
            q = q * q * (3 - 2 * q)
            width = np.interp(
                t,
                [0.8, 0.935, 1.01, 1.12],
                [0.196, 0.204, 0.187, 0.147] if loose else [0.157, 0.168, 0.16, 0.14],
            )
            xx = hip[0] + sign * width * np.maximum(0, sin(b))
            yy = hip[1] - np.interp(
                t, [0.8, 0.96, 1.12], [0.116, 0.122, 0.093] if loose else [0.103, 0.104, 0.079]
            ) * cos(b)
            zz = j[11:13, 2].mean() + (2 * t - 1) * (hip[2] - j[11:13, 2].mean())
            return stack(x * (1 - q) + q * xx, y * (1 - q) + q * yy, z * (1 - q) + q * zz)

        t = np.linspace(0.095, 1.12, 105)[:, None]
        trousers = leg(t, a)
        seat = int(np.searchsorted(t[:, 0], 0.927 if loose else 0.997))
        loft("Joggers" if loose else "Compression tights", trousers, bottom, sign < 0, seat=seat)
        p = leg(np.linspace(0.095, 0.139 if loose else 0.111, 10)[:, None], a, 0.0019)
        loft("Ankle binding", p, graphite if loose else "#0e343c", sign < 0)
        lip = p[0].mean(0)
        loft("Ankle return", np.array([lip + 0.57 * (p[0] - lip), p[0]]), bottom, sign < 0)
        if not loose:
            t = np.linspace(0.111, 0.494, 106)[:, None]
            b = 0.58 + 0.36 * bell(t, 0.318, 0.139)
            width = 0.295 * sin(pi * (t - 0.104) / 0.393) ** 1.55
            loft(
                "Calf flash",
                leg(t, b + np.linspace(-1, 1, 6) * width, 0.0035),
                cream,
                sign < 0,
                False,
            )
            t = np.linspace(0.52, 0.974, 100)[:, None]
            cord(
                "Flatlock seam",
                leg(t, 0.68 + 0.56 * bell(t, 0.318, 0.139), 0.001)[:, 0],
                0.0012,
                "#103844",
            )

        # Shoes are aligned to the measured toe direction with a flat ground plane.
        f = (j[15 + i * 3] + j[16 + i * 3]) / 2 - ankle
        f[2] = 0
        f = unit(f)
        right = np.cross([0, 0, 1], f)

        def shoe(u, x, h):
            return (
                ankle
                + [0, 0, floor - ankle[2]]
                + u[..., None] * f
                + x[..., None] * right
                + h[..., None] * np.array([0, 0, 1])
            )

        def runner(knots):
            u = np.linspace(knots[0][0], knots[-1][0], 57)[:, None]
            w, low, high = profile(u, knots)
            # Cross-section lies in XZ, its positive normal points towards the toe.
            x = w * np.sign(sin(a)) * abs(sin(a)) ** 0.79
            h = low + (high - low) * (0.5 - 0.5 * np.sign(cos(a)) * abs(cos(a)) ** 0.71)
            pts = shoe(u, x, h)
            lo, hi = pts[0], pts[-1]
            return np.concatenate(
                [
                    (lo.mean(0) + 0.006 * (lo - lo.mean(0)) - 0.001 * f)[None, :, :],
                    pts,
                    (hi.mean(0) + 0.006 * (hi - hi.mean(0)) + 0.001 * f)[None, :, :],
                ]
            )

        for idx, (low, high, color) in enumerate([(0, 0.014, main), (0.01, 0.034, cream)]):
            knots = [
                (u, w, low + d, high + d)
                for u, w, d in [
                    (-0.068, 0.004, 0.008),
                    (-0.058, 0.036, 0.002),
                    (-0.028, 0.048, 0),
                    (0.012, 0.047, 0),
                    (0.058, 0.043, 0.007),
                    (0.109, 0.055, 0),
                    (0.144, 0.059, 0),
                    (0.18, 0.051, 0.003),
                    (0.205, 0.034, 0.011),
                    (0.212, 0.003, 0.016),
                ]
            ]
            loft("Outsole" if not idx else "Foam midsole", runner(knots), color)
        knots = [
            (-0.061, 0.004, 0.026, 0.079),
            (-0.053, 0.034, 0.024, 0.105),
            (-0.016, 0.045, 0.024, 0.102),
            (0.029, 0.043, 0.025, 0.101),
            (0.055, 0.044, 0.027, 0.124),
            (0.081, 0.044, 0.026, 0.10),
            (0.129, 0.053, 0.026, 0.075),
            (0.168, 0.051, 0.027, 0.068),
            (0.193, 0.038, 0.031, 0.062),
            (0.205, 0.003, 0.037, 0.049),
        ]
        loft("Trainer upper", runner(knots), bottom if loose else "#efe3c5")
        for r in range(6):
            x = np.linspace(-0.026, 0.026, 15)
            u = 0.066 + 0.014 * r + (-1) ** r * 0.165 * x
            h = np.interp(u, *np.array(knots).T[[0, 3]]) - 0.009 * (x / 0.026) ** 2 + 0.002
            cord("Cross lace", shoe(u, x, h), 0.003, cream if loose else "#bfae91")

    side_parts(0, 1)
    side_parts(1, -1)
