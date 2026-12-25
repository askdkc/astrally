"""Rebuild the two pinned static study profiles without altering the source GLBs.

Coordinates in the correction fields are millimetres in the registered frontal
camera basis. These fields are specific to the two input revisions.
"""

import argparse
import json
import shutil
import struct
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter1d
from scipy.sparse import coo_matrix, diags
from scipy.spatial.transform import Rotation

from astrally.movie.project import sha256

REGISTRATIONS = {
    "A": "c48452bd33c2545cb50e29c75dddf3c80279903b2bd950cfea9027ad794db8cf",
    "B": "ec97f3ace4c6ce2493fa8455cb24aeb89dc65f061831c293d941d64be9d3716c",
}


class Head:
    registrations = REGISTRATIONS

    def __init__(self, src, k):
        self.k = k
        self.src = src
        if sha256(src / "registration.json") != self.registrations[k]:
            raise ValueError(f"Expected the original registration for {k}")
        self.reg = json.loads((src / "registration.json").read_text())
        if sha256(src / "look.glb") != self.reg["source"]["sha256"]:
            raise ValueError(f"Changed GLB for {k}")
        self.data = bytearray((src / "look.glb").read_bytes())
        self.center = np.array(self.reg["center"])
        self.axes = np.array(self.reg["basis"])
        self.cam = self.reg["views"]["front"]["camera"]
        self.R = self.camera("front")
        self.end = 20 + struct.unpack_from("<I", self.data, 12)[0]
        self.g = json.loads(self.data[20 : self.end])
        self.mesh = {
            n["name"]: self.g["meshes"][n["mesh"]]["primitives"][0] for n in self.g["nodes"]
        }
        self.head = next(n for n in self.mesh if n.startswith("Head"))

    def camera(self, d):
        c = self.reg["views"][d]["camera"]
        return Rotation.from_euler(
            "xyz", [-c["pitch"], c["yaw"], c["roll"]], degrees=True
        ).as_matrix()

    def attr(self, name, key):
        p = self.mesh[name]
        i = p["indices"] if key == "indices" else p["attributes"][key]
        a = self.g["accessors"][i]
        b = self.g["bufferViews"][a["bufferView"]]
        return np.frombuffer(
            self.data,
            dtype={5126: "<f4", 5123: "<u2", 5125: "<u4"}[a["componentType"]],
            count=a["count"] * (3 if key != "indices" else 1),
            offset=self.end + 8 + b["byteOffset"],
        ).reshape(-1, 3)

    def local(self, n):
        return (
            ((self.attr(n, "POSITION")[:, [0, 2, 1]] * [1, -1, 1] - self.center) @ self.axes.T)[
                :, [0, 2, 1]
            ]
            * [1, 1, -1]
        ) * 1000

    def view(self, n):
        return self.local(n) @ self.R.T

    def save(self, dst):
        for n, p in self.mesh.items():
            a = self.g["accessors"][p["attributes"]["POSITION"]]
            v = self.attr(n, "POSITION")
            a["min"] = v.min(0).tolist()
            a["max"] = v.max(0).tolist()
        doc = json.dumps(self.g, separators=(",", ":")).encode()
        doc += b" " * (-len(doc) % 4)
        raw = self.data[self.end :]
        dst.write_bytes(
            struct.pack("<5I", 0x46546C67, 2, 20 + len(doc) + len(raw), len(doc), 0x4E4F534A)
            + doc
            + raw
        )


def ramp(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def surface_normals(h, n, v):
    t = h.attr(n, "indices")
    raw = h.attr(n, "NORMAL")
    # Join UV duplicates only for the normal estimate. Preserve connectivity and UVs.
    xyz, inverse = np.unique(v, axis=0, return_inverse=True)
    tri = inverse.reshape(-1)[t]
    a, b, c = xyz[tri].transpose(1, 0, 2)
    area = np.cross(b - a, c - a)
    accum = np.zeros_like(xyz, dtype=float)
    for j in range(3):
        np.add.at(accum, tri[:, j], area)
    new = accum[inverse.reshape(-1)]
    length = np.linalg.norm(new, axis=1)
    valid = length > 1e-15
    new[valid] /= length[valid, None]
    if (new * raw).sum() < 0:
        new *= -1
    return new, valid


def smooth_field(knots, blur):
    z, d = np.array(knots)[::-1].T
    grid = np.arange(-120, 60, 0.1)
    r = gaussian_filter1d(PchipInterpolator(z, d)(grid.clip(z[0], z[-1])), blur * 10)
    return lambda t: np.interp(t, grid, r)


def adjacency(xyz, tri):
    s = tri[:, [0, 1, 2]].ravel()
    e = tri[:, [1, 2, 0]].ravel()
    v = coo_matrix((np.ones(len(s)), (s, e)), shape=(len(xyz),) * 2).tocsr()
    v = v + v.T
    return diags(1 / np.maximum(1, v.sum(1).A1)) @ v


def smoothed_normals(h, n, v):
    normals, ok = surface_normals(h, n, v)
    if n == h.head:
        xyz, inv = np.unique(v, axis=0, return_inverse=True)
        inv = inv.ravel()
        tri = inv[h.attr(n, "indices")]
        neighbors = adjacency(xyz, tri)
        x = normals[np.unique(inv, return_index=True)[1]]
        for _ in range(11):
            x = x * 0.2 + 0.8 * (neighbors @ x)
        normals = x[inv]
        normals /= np.maximum(1e-9, np.linalg.norm(normals, axis=1)[:, None])
    return normals, ok


def depth_field(h):
    b = h.k == "B"
    dz = smooth_field(
        [
            (48, 0),
            (36, 0),
            (31, -1),
            (24, -8),
            (20, -11.5),
            (15, -10),
            (8, -7),
            (4, -4),
            (0, 0),
            (-5, 7),
            (-9, 15),
            (-13, 19),
            (-17, 19.6),
            (-21, 20.8),
            (-26, 18.2),
            (-34, 13),
            (-44, 11.3),
            (-54, 10.5),
            (-63, 9),
            (-68, 8),
            (-72, 5),
            (-80, 0),
        ]
        if b
        else [
            (-42, 0),
            (-46, 0),
            (-48, 2),
            (-50, 4),
            (-54, 10),
            (-58, 14.8),
            (-61, 15.6),
            (-64, 14),
            (-68, 13.3),
            (-75, 11),
            (-83, 10),
            (-91, 8.5),
            (-95, 6),
            (-99, 2),
        ],
        2.4 if b else 1.5,
    )

    def transform(n, v):
        x, z, y = v.T
        if n == "Neck":
            if b:
                amount = ramp((-z - 26) / 33) * ramp((z + 121) / 35)
                y = y + amount * (0.72 * (y - 28) - 2)
            return np.stack([x, z, y], axis=1)
        if b:
            width = 18 + 6 * ramp((-z + 9) / 20) + 20 * ramp((-z - 20) / 43)
            factor = np.exp(-((x / width) ** 2)) * ramp((y - 45) / 48) * ramp((44 - z) / 13)
            y = y + dz(z) * factor
            if n == h.head:
                # Relax the transition across the loops under the chin.
                z = (
                    z
                    + 5.8 * ramp((-z - 52) / 26) * ramp((y - 45) / 48)
                    - 6.6 * ramp((-z - 44) / 16) * np.exp(-(((y - 68) / 23) ** 2))
                )
                xyz, inv = np.unique(np.stack([x, z, y], axis=1), axis=0, return_inverse=True)
                inv = inv.ravel()
                neighbors = adjacency(xyz, inv[h.attr(n, "indices")])
                w = (ramp((-xyz[:, 1] - 42) / 16) * ramp((xyz[:, 2] - 17) / 42) * 0.80)[:, None]
                for _ in range(32):
                    xyz += w * (neighbors @ xyz - xyz)
                return xyz[inv]
        else:
            width = 14.4 + 19 * ramp((-z - 65) / 23)
            factor = np.exp(-(((x - 4) / width) ** 2)) * ramp((y - 15) / 60) * ramp((-z - 44) / 8)
            y = y + dz(z) * factor
            if n == h.head:
                z = z + 2.2 * ramp((-z - 86) / 12) * ramp((y - 40) / 39)
        return np.stack([x, z, y], axis=1)

    return transform


def shape_jaw(h):
    old = depth_field(h)
    if h.k == "A":
        return old
    shape = smooth_field(
        [
            (40, 0),
            (29, -2),
            (23, -4.7),
            (19, -4.7),
            (16, -2.2),
            (14, 1.3),
            (11, 4.2),
            (8, 5.3),
            (5, 5.4),
            (0, 3.8),
            (-5, 2.1),
            (-10, 2.7),
            (-14, 4),
            (-18, 1.65),
            (-21, 1.8),
            (-26, 4.9),
            (-31, 4.7),
            (-39, 2.8),
            (-51, 3.1),
            (-59, 3.6),
            (-62, 2.0),
            (-65, 0),
        ],
        1.1,
    )

    def apply(n, v):
        p = old(n, v)
        if n == "Neck":
            return p
        x, z, y = p.T
        amplitude = np.exp(-((x / (16 + 13 * ramp((5 - z) / 30))) ** 2)) * ramp((y - 69) / 39)
        yy = y + shape(z) * amplitude
        if n == h.head:
            z = z + 5.1 * np.exp(-(((yy - 100) / 10) ** 2)) * ramp((-z - 51) / 15)
            xyz, inv = np.unique(np.stack([x, z, yy], axis=1), axis=0, return_inverse=True)
            inv = inv.ravel()
            neighbors = adjacency(xyz, inv[h.attr(n, "indices")])
            w = (ramp((-xyz[:, 1] - 55) / 8) * ramp((xyz[:, 2] - 52) / 24) * 0.68)[:, None]
            for _ in range(14):
                xyz += w * (neighbors @ xyz - xyz)
            return xyz[inv]
        return np.stack([x, z, yy], axis=1)

    return apply


def narrow_chin(h):
    first = shape_jaw(h)

    def apply(n, v):
        res = first(n, v)
        if n == h.head and h.k == "B":
            x, z, y = res.T
            z = z - 5.7 * ramp((-z - 40) / 25) * np.exp(-((x / 22) ** 2)) * ramp((y - 60) / 44)
            x = x * (1 - 0.085 * ramp((-z - 39) / 25) * ramp((y - 40) / 44))
            return np.stack([x, z, y], axis=1)
        return res

    return apply


def shade(h, n, v):
    new, ok = smoothed_normals(h, n, v)
    if n != h.head:
        return new, ok
    x, z, y = h.local(n).T
    # Continuous relightable normals from the cheeks; object space, independent of view.
    proxy = np.stack([x / 81**2, -(y - 5) / 124**2, (z - 8) / 128**2], axis=1)
    proxy = proxy @ h.axes
    proxy = proxy[:, [0, 2, 1]] * [1, 1, -1]
    proxy /= np.maximum(1e-8, np.linalg.norm(proxy, axis=1)[:, None])
    mix = (0.87 * ramp((y - 36) / 47) * ramp((42 - z) / 33) * ramp((69 - np.abs(x)) / 23))[:, None]
    result = new * (1 - mix) + mix * proxy
    result /= np.maximum(1e-8, np.linalg.norm(result, axis=1)[:, None])
    # Blend to the existing surface away from the lower face, including above the nose.
    w = (ramp((y - 33) / 42) * ramp((40 - z) / 36))[:, None]
    raw = h.attr(n, "NORMAL")
    normals = raw * (1 - w) + result * w
    normals /= np.maximum(1e-8, np.linalg.norm(normals, axis=1)[:, None])
    raw[ok] = normals[ok]
    return result, ok & (w[:, 0] > 0.999)


def on_surface(tri, points):
    # Intersect the frontal camera ray with the existing triangle surface.
    lo = tri[:, :, :2].min(1)
    hi = tri[:, :, :2].max(1)
    depths = []
    for x, y, _z in points:
        m = (lo[:, 0] <= x) & (lo[:, 1] <= y) & (hi[:, 0] >= x) & (hi[:, 1] >= y)
        a, b, c = tri[m].transpose(1, 0, 2)
        u = b - a
        v = c - a
        d = x - a[:, 0]
        e = y - a[:, 1]
        det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        det[abs(det) < 1e-12] = np.nan
        i = (d * v[:, 1] - e * v[:, 0]) / det
        j = (u[:, 0] * e - u[:, 1] * d) / det
        inside = (i >= -1e-7) & (j >= -1e-7) & (i + j <= 1 + 1e-7)
        depths.append((a[:, 2] + i * u[:, 2] + j * v[:, 2])[inside].max())
    return np.array(depths)


def profile_transform(h):
    first = narrow_chin(h)

    def apply(n, v):
        p = first(n, v)
        x, z, y = p.T
        if h.k == "B":
            if n == h.head:
                z += ramp((-z - 53) / 11) * (
                    1.55 * np.exp(-(((y - 101) / 5.2) ** 2))
                    - 0.62 * np.exp(-(((y - 107) / 4.9) ** 2))
                )
            if n.startswith(("Nose bridge", "Nose ridge", "Nostril")):
                face = h.view(h.head)[h.attr(h.head, "indices")]
                y[:] = on_surface(face, p) + 0.105
        elif n.startswith(("Head", "Nose", "Nostril")):
            y[:] -= (
                2.85
                * np.exp(-(((z + 44.0) / 2.6) ** 2) - ((x - 3.8) / 12) ** 2)
                * ramp((y - 83) / 26)
            )
        return p

    return apply


def edit(src, dst, k):
    h = Head(src, k)
    transform = profile_transform(h)
    dst.mkdir(parents=True)
    for n in h.reg["objects"]:
        if not (
            n == h.head
            or n == "Neck"
            or n.startswith(("Nose", "Nostril", "Mouth", "Lip lower", "Dot."))
        ):
            continue
        before = h.view(n)
        after = transform(n, before)
        changed = np.linalg.norm(after - before, axis=1) > 0.00001
        if not changed.any():
            continue
        original = h.attr(n, "POSITION")
        v = after @ h.R
        world = (v[:, [0, 2, 1]] * [1, -1, 1]) @ h.axes / 1000 + h.center
        original[changed] = (world[:, [0, 2, 1]] * [1, 1, -1])[changed]
        new, ok = shade(h, n, original.astype(float))
        h.attr(n, "NORMAL")[changed & ok] = new[changed & ok]
        print(k, n, changed.sum())
    h.save(dst / "look.glb")

    for view in h.reg["views"].values():
        for key in ("panel", "reference_parts"):
            asset = view[key]
            name = asset["file"]
            if sha256(src / name) != asset["sha256"]:
                raise ValueError(f"Changed reference: {name}")
            shutil.copyfile(src / name, dst / name)
    if sha256(src / "front.png") != h.reg["artwork_sha256"]:
        raise ValueError("Changed artwork")
    shutil.copyfile(src / "front.png", dst / "front.png")
    h.reg["source"]["sha256"] = sha256(dst / "look.glb")
    (dst / "registration.json").write_text(json.dumps(h.reg, indent=2))
    return sha256(dst / "registration.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, help="Original study directory containing A and B")
    parser.add_argument("out", type=Path, help="New directory for the revised pair")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    print(",".join(edit(args.inputs / k, args.out / k, k) for k in REGISTRATIONS))
