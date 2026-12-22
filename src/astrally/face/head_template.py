"""Shared quad head and bob. Model space is millimetres, +depth forward, +height down."""

import ctypes
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .head_anatomy import auricle, cap, ear_bed, facial_planes

# Stable indices in the common head topology. Outer, upper, inner, lower lid.
ANCHORS = dict(
    eye_r=[12292, 31856, 58054, 142457],
    eye_l=[172332, 168982, 42110, 85692],
    brow_r=[93490, 93301, 145056],
    brow_l=[61139, 77379, 133024],
    nose=[12509, 144711, 86592, 28492],
    mouth=[46345, 6647, 1705, 159639, 165795],
)


DATA = Path(__file__).with_name("data") / "common-head.npz"
GROUPS = {
    "Head": 1,
    "Ear.R": 3,
    "Ear.L": 4,
    "Neck": 5,
    "Sweater": 6,
    "Bob": 2,
    "Underhair": 2,
    "Temple0": 2,
    "Temple1": 2,
    "SideLocks": 2,
    "Locks": 2,
}


def template_digest():
    """Include the generated ear and bob geometry, not only the base quad file."""
    import hashlib

    digest = hashlib.sha256()
    for path in (DATA, Path(__file__), Path(__file__).with_name("head_anatomy.py")):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def bundles(outer):
    """Tapered elliptic sections following fixed guides on the bob, in millimetres."""

    def tube(points, side, across):
        k, n, _, _ = points.shape
        ring = np.arange(12) * (np.pi / 6)
        verts = (
            points
            + side * np.cos(ring)[None, None, :, None]
            + across * np.sin(ring)[None, None, :, None]
        )
        idx = np.arange(k * n * 12).reshape(k, n, 12)
        other = np.roll(idx, -1, axis=2)
        quads = np.stack((idx[:, :-1], other[:, :-1], other[:, 1:], idx[:, 1:]), axis=3)
        return verts.reshape(-1, 3).astype("f"), quads.reshape(-1, 4).astype("i")

    t = np.linspace(0, 1, 45)
    parts = []
    # The temple tucks have separate volume in front of and behind the ear.
    for _ in range(2):
        for track in [
            [
                [54, 49, -47, 0.05, 0.05],
                [63, 36, -24, 6, 14],
                [63, 25, -12, 6, 12],
                [62, 19, -3, 4, 10],
                [59, 17, 3, 3, 7],
                [60, 17, 10, 0.7, 2],
                [60, 18, 14, 0.08, 0.08],
            ],
            [
                [72, -62, -19, 0.05, 0.05],
                [76, -55, 12, 6, 10],
                [74, -46, 34, 6, 13],
                [67, -24, 50, 10, 17],
                [61, -12, 63, 13, 18],
                [56, -7, 77, 11, 16],
                [47, -5, 99, 0.08, 0.08],
            ],
        ]:
            parts.append(
                [np.interp(t, np.linspace(0, 1, len(track)), arr) for arr in np.array(track).T]
            )
    smoothed = np.stack(parts).transpose(1, 0, 2)
    for _ in range(6):
        smoothed[:, :, 1:-1] = (
            0.25 * smoothed[:, :, :-2] + 0.5 * smoothed[:, :, 1:-1] + 0.25 * smoothed[:, :, 2:]
        )
    x, d, y, width, depth = smoothed
    x = x * np.array([-1, -1, 1, 1])[:, None] + 1
    v = np.stack((x, d, y), axis=-1)[:, :, None, :]
    yield tube(v, width[:, :, None, None] * [1, 0, 0], depth[:, :, None, None] * [0, 1, 0])

    # Surface-following locks break up the crown and nape silhouette in real geometry.
    rng = np.random.default_rng(617)
    count = 294
    k = np.linspace(0, 1, 56)
    u = np.linspace(0.01, 0.99, count)[:, None]
    along = np.sin(k * np.pi)
    u = u + 0.011 * np.sin(6 * k + 15 * u) * along * np.minimum(1, np.minimum(u, 1 - u) * 10)
    # Roots split at the anatomical side part, flow continuously across the
    # temples and fall more vertically over the back than the bob cross sections.
    u += 0.026 * np.sin(np.pi * k) * np.sin(2 * np.pi * u)
    u *= 144
    t = (rng.uniform(0.007, 0.19, (count, 1)) * (1 - k) + k) * 127
    i, j = np.minimum(126, t.astype(int)), u.astype(int)
    a, b = (t - i)[:, :, None], (u - j)[:, :, None]
    p = (1 - a) * ((1 - b) * outer[i, j] + b * outer[i, j + 1]) + a * (
        (1 - b) * outer[i + 1, j] + b * outer[i + 1, j + 1]
    )
    normal = p - [0, -12, -8]
    normal /= np.maximum(1, np.linalg.norm(normal, axis=2, keepdims=True))
    side = np.cross(normal, np.gradient(p, axis=1))
    side /= np.maximum(0.001, np.linalg.norm(side, axis=2, keepdims=True))
    shape = np.sin(k * np.pi) ** 0.55
    p += (
        normal
        * ((0.25 + shape * rng.uniform(0.1, 0.6, (count, 1))) - 0.7 * (1 - k) ** 6)[:, :, None]
    )
    p[:, :, 2] += rng.uniform(-3, 4, (count, 1)) * k**10
    p[:, 1:-1] = 0.25 * p[:, :-2] + 0.5 * p[:, 1:-1] + 0.25 * p[:, 2:]
    yield tube(
        p[:, :, None, :],
        (side * (shape + 0.015)[None, :, None] * rng.uniform(0.65, 2.1, (count, 1, 1)))[
            :, :, None, :
        ],
        (normal * (shape + 0.015)[None, :, None] * 0.57)[:, :, None, :],
    )


def bust_base(v, q):
    """Extend and close only the lower cut of the garment."""
    edges = np.stack((q.ravel(), np.roll(q, -1, axis=1).ravel()), 1)
    _, pos, counts = np.unique(
        np.sort(edges, axis=1), axis=0, return_index=True, return_counts=True
    )
    pairs = edges[pos[counts == 1]]
    pairs = pairs[(v[pairs, 2] > 180).all(1)]
    ring, links = np.unique(pairs, return_inverse=True)
    lower = v[ring].copy()
    lower[:, 2] = 225
    i, j = links.reshape(-1, 2).T + len(v)
    walls = np.column_stack((pairs[:, 1], pairs[:, 0], i, j))
    centre = len(v) + len(lower)
    # Fill with quad wedges between the lower and inner rings.
    inside = lower.copy()
    inside[:, :2] *= 0.02
    floor = np.column_stack((j, i, i + len(lower), j + len(lower)))
    next_vertex = dict(zip(j + len(lower), i + len(lower), strict=True))
    first = next(iter(next_vertex))
    last = []
    current = first
    for _ in range(len(i) // 2):
        mid = next_vertex[current]
        end = next_vertex[mid]
        last.append((current, mid, end, centre + len(lower)))
        current = end
    if current != first or len(set(next_vertex)) != len(i):
        raise ValueError("Invalid garment boundary")
    return np.vstack([v, lower, inside, np.float32([[0, 0, 225]])]), np.vstack(
        [q, walls, floor, last]
    ).astype("i")


def template():
    vertices, faces, owners = [], {}, []
    with np.load(DATA, allow_pickle=False) as data:
        for name, role in GROUPS.items():
            if name in ("SideLocks", "Locks"):
                continue
            v = data[name + "V"].astype("f") * np.float32([0.01, -0.01, -0.01])
            q = data[name + "Q"].cumsum(0, dtype="i")
            if name in ("Head", "Neck", "Ear.R", "Ear.L"):
                ear_bed(v)
                if name == "Head":
                    facial_planes(v)
            if name in ("Ear.R", "Ear.L"):
                # Keep the old patch only as underlying scalp.
                n, head_faces = faces["Head"]
                faces["Head"] = (n + len(v), np.vstack((head_faces, q + n)))
                vertices[0] = np.vstack((vertices[0], v))
                owners[0] = np.ones(n + len(v), np.uint8)
                v, q = auricle(-1 if name == "Ear.R" else 1)
            if name == "Sweater":
                v, q = bust_base(v, q)
            if q.min() < 0 or q.max() >= len(v):
                raise ValueError("Invalid template topology")
            faces[name] = (len(v), q)
            vertices.append(v)
            owners.append(np.full(len(v), role, np.uint8))
    by_name = dict(zip(faces, vertices, strict=True))
    outer, inner = (by_name[name].reshape(128, 145, 3) for name in ("Bob", "Underhair"))
    outer[:], inner[:] = cap()
    for name, index in [("Temple0", -1), ("Temple1", 0)]:
        rim = by_name[name].reshape(128, 14, 3)
        t = np.linspace(0, 1, 14)[None, :, None]
        if index < 0:
            t = 1 - t
        rim[:] = outer[:, index, None] * (1 - t) + inner[:, index, None] * t
    for name, (v, q) in zip(("SideLocks", "Locks"), bundles(outer), strict=True):
        faces[name] = (len(v), q)
        vertices.append(v)
        owners.append(np.full(len(v), GROUPS[name], np.uint8))
    return np.concatenate(vertices), faces, np.concatenate(owners)


def compile_raster():
    with tempfile.TemporaryDirectory() as tmp:
        lib = Path(tmp) / "head.so"
        subprocess.run(
            [
                "cc",
                "-O3",
                "-shared",
                "-fPIC",
                str(Path(__file__).with_name("head_depth.c")),
                "-o",
                str(lib),
            ],
            check=True,
        )
        routine = ctypes.CDLL(str(lib)).raster
        routine.argtypes = [ctypes.c_int] * 3 + [ctypes.c_void_p] * 5
        routine.restype = None
        return routine


def frame(yaw, pitch=0, roll=0):
    """Rows give image right, image down and camera-facing depth in template axes."""
    a, b, r = np.deg2rad([yaw, pitch, roll])
    base = np.array([[np.cos(a), np.sin(a), 0], [0, 0, 1], [-np.sin(a), np.cos(a), 0]])
    tilt = np.array([[1, 0, 0], [0, np.cos(b), np.sin(b)], [0, -np.sin(b), np.cos(b)]])
    bank = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
    return bank @ tilt @ base


def project(v, cam):
    axes = frame(cam.yaw, getattr(cam, "pitch", 0), getattr(cam, "roll", 0))
    p = v @ axes.T
    p[:, :2] *= cam.px_m / 1000
    p[:, :2] += [cam.cx, cam.cy]
    return p


class Raster:
    def __init__(self, faces):
        offset = 0
        tris = []
        for n, q in faces.values():
            tris.append(q[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3) + offset)
            offset += n
        self.n = offset
        self.tri = np.ascontiguousarray(np.concatenate(tris), dtype="i")
        self.run = compile_raster()

    def __call__(self, p, shape, *, faces=False):
        h, w = shape
        p = np.ascontiguousarray(p, dtype="f")
        if p.shape != (self.n, 3) or not np.isfinite(p).all() or np.abs(p).max() > 1e7:
            raise ValueError("Invalid head projection")
        p = p - np.float32([0.5, 0.5, 0])
        z = np.full((h, w), -np.inf, "f")
        ids = np.full((h, w), -1, "i")
        index = np.full((h, w), -1, "i") if faces else None
        self.run(
            w,
            h,
            len(self.tri),
            *(x.ctypes.data for x in (self.tri, p, z, ids)),
            index.ctypes.data if faces else None,
        )
        if faces:
            return ids, z, index
        return ids, z


def controls(v, owners):
    """Smooth displacement fields. Shared across anatomical seams and all eight cameras."""
    x, d, y = v.T
    hair = owners == 2
    skin = ~hair
    ear = (owners == 3) | (owners == 4)

    def bell(a, r):
        return np.exp(-0.5 * (a / r) ** 2)

    def field(centre_x, centre_d, centre_y, w, t, h):
        return bell(x - centre_x, w) * bell(d - centre_d, t) * bell(y - centre_y, h)

    # Local smooth basis at anatomical landmarks. Each field moves a neighbourhood
    # in all views, including the globe directly beneath the lid.
    for part, ids in ANCHORS.items():
        size = 14 if part.startswith("brow") else 9 if part.startswith("eye") else 8
        for index, vertex in enumerate(ids):
            cx, cd, cy = v[vertex]
            influence = field(cx, cd, cy, size, 21, size) * skin
            for axis in range(3):
                yield f"{part}_point_{index}_{axis}", axis, influence, 9 if axis == 1 else 3
    # Vertical sections of the bob move independently of the pinna. Narrow
    # lateral handles adjust the outline while preserving the scalp attachment.
    for side, sign in [("l", 1), ("r", -1)]:
        for j, (cx, cd, cy) in enumerate(
            [
                (50, 0, -110),
                (80, 12, -73),
                (92, 8, -35),
                (95, -19, -3),
                (91, -32, 34),
                (80, -32, 64),
                (63, -26, 85),
                (45, -26, 98),
            ]
        ):
            w = field(sign * cx, cd, cy, 22, 42, 19) * hair
            for axis in (0, 1, 2):
                yield f"section_{side}_{j}_{axis}", axis, w, 6
        for j, (cd, cy) in enumerate(
            [(-23, -4), (-31, 9), (-28, 22), (-18, 34), (-6, 45), (1, 31), (3, 18), (-6, 4)]
        ):
            w = field(1 + sign * 75, cd, cy, 21, 9, 11) * ear
            for axis in (0, 1, 2):
                yield f"rim_{side}_{j}_{axis}", axis, w, 3
        for j, (cx, cd, cy) in enumerate(
            [(60, 29, 60), (50, 56, 80), (31, 68, 96), (41, 9, 118), (36, -40, 122)]
        ):
            w = field(sign * cx, cd, cy, 19, 30, 18) * skin
            for axis in (0, 1, 2):
                yield f"mandible_{side}_{j}_{axis}", axis, w, 5
    for label, mask in [("skull", skin), ("bob", hair)]:
        yield label + "_width", 0, x / 90 * mask, 9
        yield label + "_depth", 1, d / 100 * mask, 9
        yield label + "_height", 2, y / 120 * mask, 8
    for name, centre, radii, axes, limit in [
        ("crown", (0, 0, -113), (100, 110, 36), "dy", 10),
        ("nape", (0, -70, 95), (105, 65, 28), "dy", 14),
        ("part", (15, 65, -85), (53, 38, 36), "xdy", 10),
        ("fringe", (0, 69, -62), (52, 35, 30), "dy", 9),
        ("occiput", (0, -99, 9), (80, 35, 53), "dy", 9),
        ("throat", (0, 27, 117), (62, 35, 36), "dy", 7),
        ("nape_skin", (0, -53, 114), (67, 35, 42), "dy", 8),
        ("menton", (3, 73, 103), (24, 14, 8), "y", 5),
        ("chin", (3, 87, 101), (29, 22, 15), "xdy", 8),
        ("lower_jaw", (0, 52, 95), (53, 28, 20), "dy", 7),
        ("nose", (5, 105, 38), (12, 14, 12), "xdy", 5),
        ("bridge", (4, 97, 16), (12, 18, 17), "dx", 4),
        ("lips", (4, 97, 70), (22, 17, 8), "xdy", 4),
        ("upper_lip", (4, 97, 64), (17, 14, 4), "dy", 2),
        ("lower_lip", (4, 96, 80), (17, 15, 5), "dy", 3),
        ("forehead", (0, 77, -34), (53, 33, 32), "dy", 6),
    ]:
        mask = hair if name in ("crown", "nape", "part", "fringe", "occiput") else skin
        w = field(*centre, *radii) * mask
        for axis in axes:
            yield name + "_" + axis, "xdy".index(axis), w, limit
    for side, sign in [("r", -1), ("l", 1)]:
        region = owners == (3 if sign < 0 else 4)
        for axis in range(3):
            yield f"pinna_{side}_{axis}", axis, region.astype("f"), 8
        yield f"pinna_height_{side}", 2, region * (y - 20) / 30, 5
        yield f"pinna_width_{side}", 1, region * (d + 13) / 20, 5
        yield f"pinna_angle_{side}", 0, sign * region * (d + 13) / 20, 4
        for name, centre, radii, axes, limit in [
            ("bob_round", (68, -39, -56), (26, 53, 32), "xdy", 7),
            ("bob_corner", (52, -22, 81), (23, 28, 25), "xdy", 10),
            ("bob_over_ear", (76, 8, -6), (16, 23, 17), "xdy", 10),
            ("bob_return", (83, -36, 42), (14, 24, 26), "xd", 11),
            ("bob_hairline", (53, 56, -43), (19, 23, 18), "xdy", 8),
            ("bob_side", (92, -18, 2), (26, 65, 57), "xd", 10),
            ("bob_tip", (62, -27, 86), (34, 49, 24), "xdy", 12),
            ("bob_tuck", (75, -9, 22), (17, 29, 22), "xd", 9),
            ("bob_temple", (70, 28, -20), (26, 34, 29), "xdy", 8),
            ("bob_arc", (65, -69, 47), (43, 44, 47), "xd", 9),
            ("ear_root", (68, -4, 18), (9, 17, 18), "xd", 5),
            ("ear_rim", (83, -26, 25), (11, 18, 17), "xd", 5),
            ("ear", (77, -12, 20), (17, 31, 37), "xdy", 7),
            ("tragus", (66, 3, 25), (8, 10, 12), "xdy", 3),
            ("antihelix", (76, -24, 8), (10, 13, 12), "xdy", 4),
            ("helix", (82, -18, 0), (15, 15, 11), "xdy", 5),
            ("lobule", (68, -3, 42), (13, 16, 10), "xdy", 5),
            ("jaw", (53, 45, 76), (20, 40, 21), "xdy", 7),
            ("cheek", (52, 67, 29), (23, 28, 32), "xd", 5),
            ("upper_lid", (31, 94, -5), (13, 15, 4), "y", 2),
            ("lower_lid", (31, 94, 5), (13, 15, 4), "y", 2),
            ("eye", (32, 84, 0), (18, 26, 11), "xdy", 4),
            ("brow", (32, 82, -17), (20, 24, 9), "dy", 4),
            ("inner_canthus", (14, 88, 4), (7, 12, 6), "xy", 3),
            ("canthus", (46, 76, 0), (9, 19, 8), "xdy", 4),
            ("ala", (16, 97, 42), (7, 16, 7), "xd", 3),
            ("corner", (24, 91, 70), (10, 17, 7), "xy", 3),
            ("neck", (42, -2, 117), (23, 55, 26), "x", 6),
        ]:
            centre_x, centre_d, centre_y = centre
            w = field(sign * centre_x + 2, centre_d, centre_y, *radii) * (
                hair if name.startswith("bob") else skin
            )
            if name in {"ear_root", "ear_rim", "ear", "tragus", "antihelix", "helix", "lobule"}:
                w *= ear
            for axis in axes:
                yield name + "_" + side + "_" + axis, "xdy".index(axis), w, limit
