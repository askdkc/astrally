"""Anatomical ear relief and layered, scalp-relative bob construction (millimetres)."""

import numpy as np


def bell(x, radius):
    return np.exp(-0.5 * (x / radius) ** 2)


def smooth(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


def fold(u, t, path, width):
    """Smooth ridge around an anatomical guide in the auricular plane."""
    dist = np.full(u.shape, np.inf)
    for (a, b), (c, d) in zip(path[:-1], path[1:], strict=True):
        dx, dy = c - a, d - b
        s = np.clip(((u - a) * dx + (t - b) * dy) / (dx * dx + dy * dy), 0, 1)
        dist = np.minimum(dist, (u - a - s * dx) ** 2 + (t - b - s * dy) ** 2)
    return np.exp(-0.5 * dist / (width * width))


def auricle(sign):
    # A closed quad surface derived from a subdivided cube projected onto a sphere.
    # The outward sheet and the medial attachment meet along a rounded free rim.
    m = 48
    a, b = np.meshgrid(np.arange(-m, m + 1, 2), np.arange(-m, m + 1, 2))
    cells = []
    sides = []
    for i in range(3):
        for face in [-1, 1]:
            cube = np.roll(np.stack((a * 0 + m * face, a, b), -1), i, axis=2)
            offset = len(sides) * a.size
            ids = np.arange(a.size).reshape(a.shape) + offset
            q = np.stack((ids[:-1, :-1], ids[:-1, 1:], ids[1:, 1:], ids[1:, :-1]), -1).reshape(
                -1, 4
            )
            cells.append(q if face * sign > 0 else q[:, ::-1])
            sides.append(cube.reshape(-1, 3))
    xyz, index = np.unique(np.vstack(sides), axis=0, return_inverse=True)
    faces = index.ravel()[np.vstack(cells)].astype("i")
    h, u, t = (xyz / np.linalg.norm(xyz, axis=1)[:, None]).T
    # Rotate the lobule forward and narrow it below the intertragic notch.
    lobe = smooth((t - 0.29) / 0.62)
    depth = -13.5 + 10.1 * t + 2.8 * t * t + u * (19.1 - 3.5 * lobe)
    height = 19.2 + 30.6 * t
    outside = smooth(h / 0.29)
    radius = np.hypot(u, t)
    helix = bell(radius - 0.865, 0.092) * smooth((0.97 - u - 0.8 * t) / 0.52)
    scapha = bell(radius - 0.68, 0.086) * smooth((0.45 - u - 0.65 * t) / 0.45)
    anti = fold(
        u,
        t,
        [
            (-0.21, 0.43),
            (-0.46, 0.32),
            (-0.57, 0.15),
            (-0.55, -0.04),
            (-0.4, -0.21),
            (-0.26, -0.34),
            (-0.24, -0.55),
        ],
        0.114,
    )
    crus = fold(u, t, [(-0.36, -0.23), (-0.06, -0.32), (0.20, -0.36), (0.42, -0.52)], 0.105)
    root = fold(u, t, [(0.01, -0.08), (0.24, -0.16), (0.50, -0.23), (0.63, -0.45)], 0.081)
    canal = bell(u - 0.24, 0.18) * bell(t - 0.15, 0.12)
    bowl = bell(u - 0.01, 0.345) * bell(t - 0.105, 0.272)
    tragus = bell(u - 0.53, 0.116) * bell(t - 0.13, 0.13)
    anti_tragus = bell(u + 0.12, 0.18) * bell(t - 0.405, 0.089)
    relief = 6.2 * helix - 1.85 * scapha + 4.0 * anti + 2.5 * crus + 2.3 * root
    relief += 4.6 * tragus + 2.6 * anti_tragus - 5.25 * bowl - 4.2 * canal
    lateral = 70.3 - 8.5 * u - 6.6 * t + 6.6 * h + outside * relief
    lateral += lobe * (2.1 + 1.5 * h) - 3.6 * smooth(-h / 0.8)
    lateral += 1.1 * bell(t + 0.37, 0.47) * outside
    # Hold out the base of the concha from the temporal bone.
    lateral += 2.2 * bell(t - 0.24, 0.39) * bell(u - 0.25, 0.48)
    lateral -= 3.5 * smooth((u - 0.4) / 0.6)
    depth += outside * (1.55 * helix * (-u) + 0.92 * anti - 1.45 * tragus)
    return np.stack((1 + sign * lateral, depth, height), 1).astype("f"), faces


def ear_bed(v):
    # Retain the existing cut boundary as the underlying temporal skin. Both
    # neighbouring patches use identical coordinates along every shared seam.
    x, d, y = v.T
    side = np.sign(x - 1)
    limit = 65.7 + 1.7 * bell(y - 2, 21) + 1.6 * bell(d + 19, 18)
    falloff = (
        smooth((y + 28) / 18)
        * smooth((65 - y) / 16)
        * smooth((d + 61) / 21)
        * smooth((28 - d) / 21)
    )
    x -= side * np.maximum(abs(x - 1) - limit, 0) * falloff * 0.94


def profile(t, values):
    """Cubic sections with a shared knot vector for the inner and outer hair."""
    p = np.array(values, float)
    a = np.linspace(0, 1, len(p))
    j = np.clip(np.searchsorted(a, t) - 1, 0, len(p) - 2)
    f = (t - a[j]) * (len(p) - 1)
    m = np.gradient(p)
    return (
        p[j] * (1 - smooth(f))
        + p[j + 1] * smooth(f)
        + f * (1 - f) * ((1 - f) * m[j] - f * m[j + 1])
    )


def cap():
    # Rows sweep from the off-centre part over both temples to the nape.
    t, u = np.meshgrid(np.linspace(0, 1, 128), np.linspace(-1, 1, 145), indexing="ij")
    w = profile(t, [0, 48, 67, 80, 89, 94, 97, 97, 96, 94, 89, 81, 68, 51])
    front = profile(t, [-11, 42, 62, 72, 81, 87, 90, 91, 87, 80, 74, 65, 57, 46])
    back = profile(t, [-11, -58, -76, -89, -98, -104, -107, -107, -106, -100, -93, -84, -74, -63])
    # Sideburns pass anterior to the ear and turn down behind the helix.
    s = np.where(u < 0, -1.0, 1.0)
    # Each row is an open arc. Its ends are the two hairlines and its
    # midpoint is the nape. Joining the frontal ends cuts through the face.
    k = 1 - abs(u)
    y = -125 + 223 * t
    edge_d = profile(t, [-11, 37, 59, 69, 71, 57, 26, -12, -39, -37, -28, -13, -5, -4])
    split = smooth((t - 0.215) / 0.16)
    part = 26 * smooth(t / 0.13) * (1 - split)
    edge_x = part + s * profile(t, [0, 0, 0, 10, 40, 55, 64, 72, 80, 78, 70, 60, 50, 44])
    edge_x = part + (edge_x - part) * smooth((t - 0.211) / 0.06)
    middle = (back + front) * 0.5
    radius = (front - back) * 0.5
    theta = np.arctan2(
        s * edge_x / np.maximum(w, 0.01), (edge_d - middle) / np.maximum(radius, 0.01)
    )
    angle = theta + (np.pi - theta) * k
    x = s * w * np.sin(angle)
    d = middle + radius * np.cos(angle)
    bind = 1 - smooth(k / 0.28)
    x += bind * (edge_x - s * w * np.sin(theta))
    d += bind * (edge_d - middle - radius * np.cos(theta))
    # Hold the side volume outside the swept edge. Ease around the root of the ear.
    x += s * (w - abs(x)) * bell(k - 0.173, 0.108) * smooth((t - 0.35) / 0.18)
    d -= 9 * bell(t - 0.63, 0.073) * bell(k - 0.09, 0.09)
    y += bell(k, 0.115) * (12 * bell(t - 0.48, 0.053) - 7 * bell(t - 0.57, 0.047))
    # Round the top, taper the fringe and stagger the ends of groups of locks.
    y -= 6 * np.sin(np.pi * t) ** 2 * bell(k - 0.36, 0.19)
    # Blend the upper rows into an ellipsoid. A linear polar radius pinches the crown.
    radius2 = (x / 99) ** 2 + ((d + 8) / 110) ** 2
    dome = -128 + 103 * (1 - np.sqrt(np.maximum(0.08, 1 - radius2)))
    y += (dome - y) * (1 - smooth((t - 0.07) / 0.23))
    # A swept side part stands clear of the forehead.
    d += 7 * bell(t - 0.27, 0.115) * bell(k, 0.28)
    y -= 7 * bell(k - 0.14, 0.18) * bell(t - 0.54, 0.065)
    x -= s * 5 * bell(k - 0.19, 0.15) * bell(t - 0.6, 0.095)
    d += 10 * bell(k - 0.12, 0.19) * bell(t - 0.6, 0.058)
    # Round the return at the lower rim behind the ear.
    x += s * 4 * bell(k - 0.22, 0.21) * bell(t - 0.89, 0.13)
    d += 8 * bell(k - 0.08, 0.2) * bell(t - 0.86, 0.12)
    y += smooth((t - 0.83) / 0.17) * (
        5 * np.cos(4 * np.pi * u) + 1.35 * np.cos(103 * u) - 1.25 * np.sin(257 * u)
    )
    x += 1.3 * np.sin(t * 7) * np.sin(np.pi * k) ** 2
    # Carry successive layers inward towards the nape without an exposed lower shelf.
    y += 2.1 * smooth((t - 0.86) / 0.14)
    # Roll the top of the auricular opening behind the helix. The lower course
    # of the bob fills the volume between the ear and the neck.
    d -= 7 * bell(k, 0.18) * bell(t - 0.56, 0.066)
    y -= 4 * bell(k - 0.07, 0.14) * bell(t - 0.54, 0.051)
    x += s * 2.0 * bell(k - 0.22, 0.17) * bell(t - 0.64, 0.082)
    x += s * 4.3 * bell(k - 0.30, 0.17) * bell(t - 0.81, 0.12)
    d += 6 * bell(k, 0.23) * bell(t - 0.84, 0.116)
    y -= 3.5 * bell(t - 0.05, 0.09)
    # Construct the part as a recessed furrow between two lifted root beds.
    root = bell(k, 0.093) * bell(t - 0.164, 0.119)
    y += root * (2.5 * bell(k, 0.011) - 0.9)
    d -= root * (2.2 * bell(k, 0.01) - 0.7)
    # Raise the rolled edge over the ear without translating the shell at the
    # part. Bias both ridges away from the centre line.
    y -= 2 * bell(k - 0.08, 0.136) * bell(t - 0.546, 0.064)
    x -= s * 3.1 * bell(k - 0.09, 0.09) * bell(t - 0.56, 0.052)
    d += 4.1 * bell(t - 0.275, 0.125) * bell(k, 0.16)
    # Continuous temporal arc and round upper side planes. Keep the temples
    # outside the brow, without the step above the ear.
    x -= s * 6 * bell(t - 0.42, 0.062) * bell(k - 0.19, 0.095)
    y += 1.5 * bell(t - 0.42, 0.076)
    x -= s * 3.6 * bell(t - 0.623, 0.103) * bell(k - 0.268, 0.183)
    y -= 2.3 * bell(t - 0.93, 0.084) * bell(k - 0.96, 0.151)
    outer = np.stack((x, d, y), -1)
    # Relax section flow while preserving the centre part and the rim.
    for _ in range(15):
        outer[1:-1] = 0.25 * outer[:-2] + 0.5 * outer[1:-1] + 0.25 * outer[2:]
    # All cap courses meet at a single point.
    outer[0] = outer[0].mean(axis=0)
    # The part remains sealed on the crown, up to the fork in the hairline.
    centre = (outer[:, 0] + outer[:, -1]) * 0.5
    close = 1 - smooth((t[:, 0] - 0.206) / 0.04)
    for edge in (0, -1):
        outer[:, edge] += (centre - outer[:, edge]) * close[:, None]
    radial = outer - [0, -14, -2]
    radial /= np.maximum(np.linalg.norm(radial, axis=-1, keepdims=True), 1)
    thickness = 4 + 14 * smooth((t - 0.31) / 0.37)
    inner = outer - radial * thickness[:, :, None]
    inner[:, :, 1] += 10 * bell(t - 0.56, 0.083) * bell(k, 0.12)
    inner[:, :, 1] += smooth((t - 0.64) / 0.25) * 13 * bell(k, 0.28)
    inner[:, :, 2] += smooth((t - 0.73) / 0.26) * 11
    return outer, inner


def facial_planes(v):
    """Orbital ledge, upper and lower vermilion and philtrum on the skin loops."""
    x, d, y = v.T
    a = x - 4
    front = smooth((d - 60) / 20)
    lip = bell(a, 17) * front
    seam = 70 - 0.0013 * a * a
    cupid = 64.8 - 1.8 * bell(abs(a) - 5, 3.5) + 0.005 * a * a
    d += front * bell(a, 18) * bell(y - 66, 4.1) * 0.95
    d -= front * bell(a, 19) * bell(y - 78, 4.4) * 1.35
    d += lip * (
        1.65 * bell(y - cupid, 3.8) + 1.1 * bell(y - seam - 5.4, 4.5) - 0.65 * bell(y - seam, 1.7)
    )
    d += front * (0.9 * bell(abs(a) - 3.7, 1.55) - 0.58 * bell(a, 2.2)) * bell(y - 56, 4.4)
    d -= 1.8 * bell(y - 84, 3.9) * bell(x - 3, 14) * front
    arch = abs(x - 2) - 33
    d += (
        front
        * bell(arch, 19)
        * (1.9 * bell(y + 18 + 0.008 * arch**2, 4.7) - 1.2 * bell(y + 10, 2.7))
    )
    d += front * 0.91 * bell(arch, 14) * bell(y - 7, 2.1)
    d += front * bell(abs(a) - 12, 4.1) * (1.5 * bell(y - 40, 3.7) - 0.85 * bell(y - 46, 1.85))
