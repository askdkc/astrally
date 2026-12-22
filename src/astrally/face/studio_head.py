"""Blender Studio Human Base Meshes v1.4.1, Dan Ulrich, CC0, multires level 3."""

import hashlib
from pathlib import Path

import numpy as np

from .head_anatomy import bell, cap, smooth
from .head_template import bundles, bust_base

DATA = Path(__file__).with_name("data") / "studio-female-v141.npz"
SOURCE = "3c121505651140ceb4d69fd1d8923f7788ffadd81672f5be14845a5f2c75c137"
# Vertex correspondence on the untouched Studio sculpture, in anatomical order.
ANCHORS = dict(
    eye_r=[40530, 104227, 34397, 88487],
    eye_l=[193478, 25245, 197970, 183973],
    brow_r=[31905, 100711, 36703],
    brow_l=[215490, 201535, 191941],
    nose=[96648, 257654, 192162, 258984],
    mouth=[84735, 184194, 49984, 52312, 33184],
)
GROUPS = {
    "Head": 1,
    "Eye.L": 1,
    "Eye.R": 1,
    "Bob": 2,
    "Lining": 2,
    "Fringe.L": 2,
    "Fringe.R": 2,
    "Locks": 2,
}


def template_digest():
    digest = hashlib.sha256()
    for path in [
        DATA,
        Path(__file__),
        Path(__file__).with_name("head_template.py"),
        Path(__file__).with_name("head_anatomy.py"),
    ]:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def roles(xyz):
    """Label the original face loops in place. Never separate the pinnae."""
    x, d, y = xyz.T
    a = abs(x)
    ear = (
        (a > np.interp(y, [-3, 5, 22, 39, 55, 60], [74, 69, 65, 62, 64, 68]))
        & (d > -105)
        & (d < np.interp(y, [-2, 8, 32, 50, 58], [-72, -64, -61, -61, -68]))
        & (y > -4)
        & (y < 59)
    )
    neck = y > np.interp(
        d, [-175, -120, -76, -45, -22, 0, 10, 22], [45, 57, 66, 85, 103, 116, 119, 121]
    )
    collar = 149 + 28 * smooth((d + 85) / 57) + 4 * smooth((-d - 102) / 28)
    return np.select((y > collar, ear, neck), (6, np.where(x < 0, 3, 4), 5), 1).astype("uint8")


def register(raw):
    """One smooth, low-frequency registration in physical space for skin and both eyes."""
    x, d, y = raw.T
    a = abs(x)
    face = smooth((d + 68) / 66)
    ear = smooth((a - 56) / 19) * bell(d + 82, 32) * bell(y - 23, 41)
    neck = smooth((y - 80) / 45) * smooth((-d + 9) / 42)
    lower = smooth((y - 35) / 80)
    width = 1 - 0.077 * face * bell(y - 62, 37) * smooth((a - 29) / 32) - 0.14 * neck
    width -= 0.042 * bell(y - 16, 42) * bell(d + 40, 26)
    lateral = x * width + 2.5 * face
    # Keep the native projection of the lips relative to the chin. Lift the
    # submandibular transition progressively towards the angle of the jaw.
    h = y * 0.972 + face * (4.4 * bell(y - 41, 18) + 3.7 * bell(y - 69, 16))
    h -= ear * (7.6 - 0.068 * (y - 25))
    h -= lower * bell(y - 103, 30) * bell(d + 34, 27) * 8
    dep = d + 75
    dep += face * (
        3.6 * bell(y - 2, 17) - 4.6 * bell(y - 33, 13) * bell(a, 11) - 3.1 * bell(y - 67, 15)
    )
    dep += ear * (-5 + 0.16 * (d + 83))
    dep -= face * bell(y - 11, 15) * bell(a, 9) * 2.5
    dep += face * bell(y - 98, 19) * bell(a, 24) * 2
    h -= bell(d + 17, 26) * bell(y - 114, 14) * 6.0
    dep -= neck * bell(d + 43, 22) * bell(y - 123, 14) * 6.5
    # Throat rises towards the lower jaw, with a gradual change of direction.
    dep += neck * (1.5 + 9 * smooth((y - 112) / 56))
    dep += neck * (8 * bell(d + 128, 30) - 6 * bell(d + 34, 19)) * bell(y - 143, 34)
    h -= lower * bell(y - 109, 19) * bell(d + 17, 18) * 4.6
    h += face * bell(y - 93, 17) * bell(a, 30) * 3.1
    # Preserve the slope of the nasal bridge, and register the native canthi
    # around the eyeballs without moving the lower face with the orbit.
    dep += face * (4.4 * bell(y + 32, 26) - 3.5 * bell(y - 16, 13) * bell(a, 12))
    h += face * (2.6 * bell(y - 37, 16) + 0.92 * bell(y - 67, 13))
    lateral += face * (
        1.7 * bell(y - 33, 33) + np.sign(x) * 1.55 * bell(a - 48, 19) * bell(y - 67, 32)
    )
    # Broad sagittal offsets in mm, never per-view mesh changes.
    dep += face * (
        6 * bell(y + 57, 32)
        + 1.9 * bell(y + 21, 18)
        + 5.6 * bell(y - 32, 13) * bell(a, 16)
        + 1.9 * bell(y - 58, 15) * bell(a, 26)
    )
    dep += neck * bell(d + 42, 29) * bell(y - 125, 19) * 8.8
    h += lower * bell(y - 112, 20) * bell(d + 14, 30) * 3.4
    h -= face * bell(y - 91, 19) * 2.0
    # Smooth front-to-profile cheek span and eyelid opening.
    lateral -= np.sign(x) * 1.8 * bell(a - 48, 24) * bell(y - 72, 24) * face
    h += face * bell(abs(x) - 34, 16) * bell(y, 10) * (0.12 * y + 0.6)
    # Round the alar rims and give the philtrum an uninterrupted transition
    # into the upper lip. All terms are applied to the original skin loops.
    dep += face * (2.7 * bell(a - 13, 5) * bell(y - 37, 6) + 1.8 * bell(a, 15) * bell(y - 48, 8))
    dep += face * (1.3 * bell(a, 14) * bell(y - 64, 4) + 0.9 * bell(a, 16) * bell(y - 74, 4))
    dep += face * bell(a - 32, 16) * bell(y - 57, 19) * 3.4
    lateral += (
        np.sign(x)
        * face
        * (bell(a - 46, 13) * bell(y - 73, 24) * 2.8 + bell(a - 26, 12) * bell(y - 95, 15) * 2.9)
    )
    h += face * bell(a - 33, 17) * bell(y - 88, 18) * 3.9
    h -= face * bell(a, 20) * bell(y - 112, 11) * 3.5
    h -= face * bell(a - 32, 15) * bell(y - 3, 7) * 1.1
    h -= ear * 2.1
    dep -= ear * 1.9
    dep += face * bell(a, 22) * bell(y - 95, 12) * 1.7
    dep += face * bell(a - 12, 5.5) * bell(y - 39, 4.6) * 1.5
    return np.stack((lateral, dep, h), 1).astype("f")


def grid(h, w):
    a = np.arange(h * w, dtype="i").reshape(h, w)
    return np.stack((a[:-1, :-1], a[:-1, 1:], a[1:, 1:], a[1:, :-1]), axis=-1).reshape(-1, 4)


def hair():
    """Fit the bob to the Studio cranial vault and leave the ear opening clear."""
    outer, _ = cap()
    t, u = np.meshgrid(np.linspace(0, 1, 128), np.linspace(-1, 1, 145), indexing="ij")
    k = 1 - abs(u)
    x, d, y = outer.transpose(2, 0, 1)
    # A single continuous profile from the crown to the hairline.
    d += 4 * bell(t - 0.29, 0.119) * bell(k, 0.3)
    d += 8 * bell(t - 0.47, 0.08) * bell(k, 0.125)
    y += 7 * bell(t - 0.49, 0.05) * bell(k, 0.12)
    y -= 5 * bell(t - 0.56, 0.065) * bell(k - 0.065, 0.15)
    d -= 1 * bell(t - 0.60, 0.073) * bell(k - 0.16, 0.12)
    x *= 1 - 0.045 * bell(t - 0.60, 0.105) * bell(k - 0.24, 0.20)
    y += 5 * bell(t - 0.95, 0.09) * bell(k - 0.3, 0.23)
    y -= 3.8 * smooth((t - 0.88) / 0.12)
    x *= 1 - 0.05 * bell(t - 0.725, 0.095)
    d += 12 * bell(t - 0.79, 0.125) * bell(k, 0.235)
    # Pull the part edge back into the scalp and keep the section above it convex.
    d -= 4 * bell(k, 0.045) * bell(t - 0.23, 0.12)
    d += 5 * bell(k - 0.13, 0.09) * bell(t - 0.27, 0.115)
    d += 10 * bell(t - 0.365, 0.081) * bell(k - 0.14, 0.11)
    x *= 1 + 0.048 * bell(t - 0.59, 0.105) - 0.062 * bell(t - 0.81, 0.089)
    # Off-centre hairline and a smooth silhouette from fringe to crown.
    d += 6 * bell(t - 0.314, 0.107) * bell(k - 0.103, 0.102)
    d += 7 * bell(k - 1, 0.24) * bell(t - 0.38, 0.25)
    x *= 1 + 0.047 * bell(t - 0.596, 0.102) * bell(k - 0.28, 0.27) - 0.038 * bell(t - 0.28, 0.16)
    y += 3.6 * bell(t - 0.115, 0.11) + 6.0 * bell(t - 0.98, 0.06) * bell(k - 0.86, 0.24)
    d -= 4.5 * bell(t - 0.85, 0.13) * bell(k - 0.8, 0.28)
    d += 7 * bell(t - 0.31, 0.13) * bell(k - 0.13, 0.14)
    d += 6 * bell(t - 0.226, 0.097) * bell(k, 0.081)
    y -= 3 * bell(t - 0.248, 0.08) * bell(k, 0.09)
    # Seat the fringe along the front hairline instead of exposing the lining.
    x *= 1 - 0.055 * bell(t - 0.32, 0.12) * bell(k - 0.25, 0.17)
    d += 8.1 * bell(t - 0.24, 0.1) * bell(k, 0.04)
    y -= 6.2 * bell(t - 0.20, 0.07) * bell(k, 0.045)
    d -= 4.6 * bell(t - 0.3, 0.09) * bell(k - 0.154, 0.08)
    y += 4 * bell(t - 0.43, 0.09) * bell(k - 0.4, 0.19)
    d += 7 * bell(t - 0.464, 0.067) * bell(k, 0.15)
    y += 5 * bell(t - 0.465, 0.06) * bell(k, 0.105)
    d -= 5 * bell(t - 0.646, 0.057) * bell(k, 0.13)
    x *= 1 - 0.055 * bell(t - 0.74, 0.074) * bell(k - 0.28, 0.16)
    # The fringe tapers down at the temple and curls above the pinna.
    y += 8 * bell(t - 0.497, 0.043) * bell(k, 0.062)
    x -= np.sign(x) * 4 * bell(t - 0.48, 0.053) * bell(k, 0.08)
    d -= 7 * bell(t - 0.53, 0.084) * bell(k, 0.18)
    x *= 1 + 0.025 * bell(t - 0.63, 0.116) * bell(k - 0.21, 0.21)
    d -= 4 * bell(t - 0.78, 0.09) * bell(k, 0.22)
    # Taper the root into the cranial surface. The adjoining sections keep
    # their lift so that the part follows the forehead rather than floating.
    left = smooth((t - 0.23) / 0.11) * (u > 0)
    d -= (17 + 7 * left) * bell(t - 0.252, 0.078) * bell(k, 0.07)
    d -= 6.5 * bell(t - 0.352, 0.085) * bell(k, 0.048)
    d += 6.2 * left * bell(t - 0.432, 0.061) * bell(k, 0.067)
    y += 4.6 * bell(t - 0.223, 0.075) * bell(k, 0.048)
    x += 3.6 * bell(t - 0.226, 0.089) * bell(k, 0.09)
    d -= 5 * bell(t - 0.31, 0.12) * bell(k - 0.145, 0.105)
    # Straighten the outer layers where they pass behind the ear.
    for _ in range(8):
        outer[1:-1] = 0.25 * outer[:-2] + 0.5 * outer[1:-1] + 0.25 * outer[2:]
    radial = outer - [0, -16, -13]
    radial /= np.maximum(np.linalg.norm(radial, axis=2, keepdims=True), 1)
    inner = outer - radial * (7 + 18 * smooth((t - 0.36) / 0.32))[:, :, None]
    inner[:, :, 1] -= 14 * bell(k, 0.25) * bell(t - 0.27, 0.15)
    inner[:, :, 1] += 17 * bell(k, 0.19) * smooth((t - 0.6) / 0.18)
    inner[:, :, 2] -= 2 * bell(t - 0.26, 0.15) * bell(k, 0.12)
    inner[:, :, 2] += 15 * smooth((t - 0.75) / 0.25)
    # Stop the back layer descending into the neck and close the hem between
    # the inner and outer arcs.
    # Guide the underside behind the skin at the part and temple, away from
    # the ear opening, to avoid an exposed front-facing shelf.
    inner[:, :, 0] *= 1 - 0.16 * bell(k, 0.12) * bell(t - 0.43, 0.2)
    inner[-1] = outer[-1]
    inner[-2] = 0.52 * inner[-2] + 0.48 * outer[-2]
    q = grid(128, 145)
    yield "Bob", outer.reshape(-1, 3), q
    yield "Lining", inner.reshape(-1, 3), q[:, ::-1]
    for name, i in [("Fringe.L", -1), ("Fringe.R", 0)]:
        f = np.linspace(0, 1, 12)[None, :, None]
        if i == 0:
            f = 1 - f
        rim = outer[:, i, None] * (1 - f) + inner[:, i, None] * f
        yield name, rim.reshape(-1, 3), grid(128, 12)
    _, locks = bundles(outer)
    yield "Locks", *locks


def template():
    meshes = {}
    with np.load(DATA, allow_pickle=False) as data:
        for name in ("Head", "Eye.L", "Eye.R"):
            raw = data[name + "V"].astype("f") * 0.01
            q = data[name + "Q"].cumsum(0, dtype="i")
            if q.min() < 0 or q.max() >= len(raw):
                raise ValueError("Invalid Studio topology")
            if name == "Head":
                # Close the lower cut below the shoulders, keeping all native
                # facial indices and loops untouched.
                shift = np.float32([0, 109, -25])
                raw, q = bust_base(raw + shift, q)
                raw -= shift
                vertex = roles(raw)
                face = roles(raw[q].mean(1))
            meshes[name] = (register(raw), q)
    for name, v, q in hair():
        meshes[name] = (v.astype("f"), q)
    v = np.concatenate([pair[0] for pair in meshes.values()])
    faces = {k: (len(vv), q) for k, (vv, q) in meshes.items()}
    owner = np.concatenate([np.full(n, GROUPS[k], "uint8") for k, (n, _) in faces.items()])
    owner[: len(vertex)] = vertex
    return v, faces, owner, face


def controls(v, owners):
    """Only broad displacements, shared through the attachment loops and eyeballs."""
    x, d, y = v.T
    hair_mask = owners == 2
    body = ~hair_mask
    for name, axis, weight, limit in [
        ("head_width", 0, x / 82 * bell(y - 14, 90) * body, 3),
        ("head_depth", 1, d / 103 * body, 2),
        ("brow_plane", 1, bell(y + 25, 24) * bell(d - 89, 24) * body, 3),
        ("nasal_bridge", 1, bell(x - 3, 14) * bell(y - 12, 15) * bell(d - 94, 26) * body, 3),
        ("nose_y", 2, bell(x - 3, 13) * bell(y - 35, 13) * bell(d - 112, 25) * body, 3),
        ("lip_depth", 1, bell(x - 3, 18) * bell(y - 69, 11) * bell(d - 102, 19) * body, 2),
        ("chin_throat", 2, bell(y - 104, 13) * bell(d - 53, 26) * body, 4),
        ("throat", 1, bell(y - 125, 21) * bell(d - 33, 31) * body, 6),
        ("fringe_depth", 1, bell(y + 74, 24) * bell(d - 81, 30) * hair_mask, 5),
        ("back_depth", 1, bell(y + 31, 55) * bell(d + 103, 25) * hair_mask, 6),
        ("chin_y", 2, bell(x, 32) * bell(d - 86, 31) * bell(y - 103, 22) * body, 4),
        ("chin_d", 1, bell(x, 32) * bell(d - 86, 31) * bell(y - 103, 22) * body, 3),
        ("nose_d", 1, bell(x - 3, 12) * bell(y - 35, 14) * bell(d - 113, 28) * body, 3),
        ("lips_y", 2, bell(x - 3, 23) * bell(y - 69, 15) * bell(d - 100, 20) * body, 3),
        ("neck_width", 0, x / 50 * bell(y - 123, 37) * bell(d + 6, 53) * body, 4),
        ("bob_width", 0, x / 98 * hair_mask, 6),
        ("bob_depth", 1, d / 100 * hair_mask, 5),
        ("crown_y", 2, bell(y + 125, 36) * hair_mask, 5),
        ("part_x", 0, bell(x - 18, 41) * bell(d - 65, 43) * bell(y + 91, 38) * hair_mask, 8),
        ("nape_y", 2, bell(y - 98, 22) * hair_mask, 5),
        ("fringe_y", 2, bell(y + 52, 49) * bell(d - 69, 30) * hair_mask, 5),
    ]:
        yield name, axis, weight, limit
    # Independent lid and brow neighbourhoods allow small expression-neutral
    # adjustments. Keep the same anatomical vertex IDs and bounded amplitudes.
    for part, indices in ANCHORS.items():
        radius = 12 if part.startswith("brow") else 8
        for index, vertex in enumerate(indices):
            cx, cd, cy = v[vertex]
            field = bell(x - cx, radius) * bell(d - cd, 17) * bell(y - cy, radius) * body
            for axis in range(3):
                yield f"{part}_point_{index}_{axis}", axis, field, 2.5 if axis == 1 else 1.65
    for side, sign in [("l", 1), ("r", -1)]:
        for name, cx, cd, cy, radius, axes, limit in [
            ("ear", 79, -10, 19, (17, 27, 42), "xdy", 3),
            ("canthus", 47, 78, 0, (11, 18, 11), "xdy", 2.5),
            ("medial", 17, 86, 1, (10, 15, 10), "xy", 2),
            ("brow", 37, 84, -20, (21, 24, 12), "xy", 2.5),
            ("nose_wing", 17, 97, 41, (10, 17, 11), "xy", 2),
            ("mouth_corner", 24, 94, 69, (10, 18, 9), "xdy", 2.5),
            ("hair_arc", 87, -28, 5, (18, 47, 35), "xd", 6),
            ("hair_return", 66, -31, 62, (21, 35, 24), "xd", 6),
            ("hair_root", 57, 58, -48, (22, 32, 20), "xdy", 4),
            ("hair_top", 43, 2, -111, (35, 56, 31), "xy", 6),
            ("eye", 33, 86, 0, (22, 32, 17), "xy", 2),
            ("jaw", 51, 49, 74, (22, 43, 27), "xy", 3),
            ("cheek", 50, 63, 33, (23, 30, 30), "xd", 3),
            ("bob_tuck", 83, -24, 22, (17, 29, 39), "xd", 5),
            ("bob_temple", 72, 27, -28, (26, 34, 28), "xdy", 6),
            ("bob_tip", 60, -27, 80, (32, 44, 22), "xdy", 5),
        ]:
            field = (
                bell(x - sign * cx, radius[0]) * bell(d - cd, radius[1]) * bell(y - cy, radius[2])
            )
            field *= hair_mask if name.startswith(("bob", "hair")) else body
            for axis in axes:
                yield name + "_" + side + "_" + axis, "xdy".index(axis), field, limit
