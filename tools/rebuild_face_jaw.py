"""Reproduce B's diagnostic cheek, jaw and neck study from the pinned form05 input."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import trimesh
from scipy.interpolate import LinearNDInterpolator, PchipInterpolator
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates, minimum_filter

from astrally.movie.project import sha256

if __package__:
    from .rebuild_face_profiles import Head, ramp
else:
    from rebuild_face_profiles import Head, ramp


class Form05(Head):
    registrations = {"B": "e5efca1e0efa25368c1709a2d240538a33c812738309065e84823536aa0f2e16"}


def uv(h, n):
    a = h.g["accessors"][h.mesh[n]["attributes"]["TEXCOORD_0"]]
    return (
        np.frombuffer(
            h.data,
            "<f4",
            count=a["count"] * 2,
            offset=h.end + 8 + h.g["bufferViews"][a["bufferView"]]["byteOffset"],
        )
        .reshape(-1, 2)
        .copy()
    )


def xyz(h, p):
    v = p @ h.R
    w = (v[:, [0, 2, 1]] * [1, -1, 1]) @ h.axes / 1000 + h.center
    return (w[:, [0, 2, 1]] * [1, 1, -1]).astype("f")


def sculpt(p):
    """Displace the pinned surface in frontal millimetres (right, up, depth)."""
    x, z, y = p.T
    ax = abs(x)
    # outer cheeks, with the oral area held fixed
    side = ramp((ax - 36) / 24) * ramp((80 - y) / 39) * ramp((y + 46) / 46)
    taper = ramp((35 - z) / 33) * ramp((z + 52) / 20)
    ear_guard = ramp((y - 47) / 21) + ramp((-z - 32) / 15)
    dx = -np.sign(x) * side * taper * np.minimum(ear_guard, 1) * 2.25
    malar = ramp((ax - 34) / 14) * ramp((y - 42) / 31) * ramp((119 - y) / 27)
    roundness = (
        7.4
        * np.exp(-(((z + 17) / 20) ** 2))
        * malar
        * ramp((14 - z) / 15)
        * np.where(x > 0, 0.32, 1.0)
        * ramp((y - 45) / 24)
    )
    dx += np.sign(x) * roundness * 0.48
    dy = roundness * 0.95
    # Reconstruct underside as a smoothly bounded height field. All profiles in
    # mm at the registered front, sampling the same physical surface in B1.

    def curve(xp, fp, q):
        return PchipInterpolator(xp, fp)(np.clip(q, xp[0], xp[-1]))

    def smooth_max(a, b, k=1.6):
        return 0.5 * (a + b + np.hypot(a - b, k))

    front = curve(
        [0, 6, 12, 20, 28, 35, 43, 49, 54, 59, 63],
        [-72.25, -71.95, -70.1, -66, -61, -57, -52, -47, -41, -32, -22],
        ax,
    )
    q = 0.79776 * x - 0.60297 * y
    oblique = curve(
        [-100, -90, -85, -80, -75, -69, -60, -51, -42, -30, -18, -5, 7, 16, 23, 31, 39, 47],
        [
            -18,
            -42,
            -53,
            -63,
            -70,
            -73,
            -73,
            -72.4,
            -70,
            -66.8,
            -63.6,
            -59.7,
            -55.6,
            -51.9,
            -47,
            -40,
            -31,
            -26,
        ],
        q,
    )
    # Chin table, submental hollow, angle and posterior transition.
    sag = curve(
        [-87, -64, -43, -20, 0, 20, 38, 57, 68, 82, 96, 106, 114, 121, 131],
        [-25, -28, -30, -34, -41, -48, -52, -55, -58, -64, -70.8, -71.7, -71.4, -71, -67],
        y,
    )
    goal = smooth_max(front, oblique, 1.2)
    # The mandibular angle is lateral, not in the median throat section.
    goal = smooth_max(goal, sag - ramp((ax - 12) / 21) * ramp((y - 10) / 35) * 4, 1.1)
    # Approximate rest floor with a smooth interpolant, excluding upper surface.

    idx = np.round(np.array([x + 80, y + 108])).astype(int)
    grid = np.full((164, 246), np.inf)
    np.minimum.at(grid, tuple(idx), z)
    grid = minimum_filter(grid, size=5)
    bad = grid > 0
    grid = grid[tuple(distance_transform_edt(bad, return_distances=False, return_indices=True))]
    floor = map_coordinates(gaussian_filter(grid, 2.4), [x + 80, y + 108], order=3)
    # A bounded derivative preserves section ordering across the chin tip.
    weight = ramp((-z - 26) / 30) * ramp((68 - ax) / 18) * ramp((y + 90) / 33)
    dz = weight * 9 * np.tanh((goal - floor - 0.75) / 9)
    # Round the corner between the chin pad and its inferior surface.
    dy -= ramp((-z - 33) / 27) * ramp((y - 45) / 64) * 1.2
    dz -= 0.45 * ramp((-z - 46) / 20) * np.exp(-(((y - 100) / 14) ** 2)) * np.exp(-((x / 14) ** 2))
    # A monotone radial map rounds the sagittal corner without a second tip.
    u = np.maximum(y + dy - 107, 0)
    w = np.maximum(-z - dz - 57.5, 0)
    r = np.hypot(u, w)
    excess = np.maximum(0, r - 10.4)
    shift = (excess - 2.7 * (-np.expm1(-excess / 2.7))) / np.maximum(1.0e-8, r)
    shift *= ramp((38 - ax) / 19) * ramp((-z - 29) / 22) * ramp((y - 79) / 26)
    dy -= shift * u
    dz += shift * w
    return np.stack([x + dx, z + dz, y + dy], axis=1)


def prepare(h, path):
    p = h.view(h.head)
    v = sculpt(p)
    f = h.attr(h.head, "indices").astype(int)
    tex = uv(h, h.head)
    # Remove only the underside, with a buffer for fairing the new throat.
    x, z, y = v.T
    rad = np.hypot(x / 49, (y - 6) / 60)
    cut = (rad < 1) & (z < -10)
    keep = ~cut[f].any(1)
    f = f[keep]
    used, inv = np.unique(f, return_inverse=True)
    f = inv.reshape(-1, 3)
    verts, ind, merge = np.unique(v[used], axis=0, return_index=True, return_inverse=True)
    faces = merge.ravel()[f]
    m = trimesh.Trimesh(verts, faces, process=False)
    loops = m.outline().entities
    if len(loops) != 1 or not loops[0].closed:
        raise ValueError("Expected a single closed cut")
    rim = ind[loops[0].points[:-1]]
    # Keep the shoulders below the collar. Interpolate the narrowing into the neck.
    nv = h.view("Neck").reshape(18, 65, 3).copy()
    nu = uv(h, "Neck").reshape(18, 65, 2)
    theta = (nu[0, :, 0] - 0.5) * 2 * np.pi
    s, c = np.sin(theta), np.cos(theta)
    s[32:34] = 0
    c[32:34] = -1
    for j in range(5, 10):
        alpha = ramp((j - 4) / 4)
        nv[j, :, 0] += alpha * (44 - (np.ptp(nv[j, :, 0]) / 2)) * s
        nv[j, :, 2] += alpha * (-16 + 3 * c)
    # A single weld ring on the tangent continuation of the actual underside.
    floor = (z < -9) & (rad < 1.21)
    sample = LinearNDInterpolator(v[floor][:, [0, 2]], np.c_[z[floor], tex[floor]])
    sx = 43 * s
    sy = 6 + 54 * c
    samples = sample(np.c_[sx, sy])
    if not np.isfinite(samples).all():
        raise ValueError("Neck ring outside the sampled surface")
    sz = samples[:, 0] - 1.4 + 1.45 * c
    seam = np.c_[sx, sz, sy]
    # rounded corner into the sternomastoid and throat, C1 Bezier interpolation
    low = nv[9].copy()
    ctl1 = seam - np.c_[5 * s, 6 - 3.5 * c, 9 * c]
    ctl2 = low * 0.62 + seam * 0.38 - np.c_[0.8 * s, 0 * c, 2 * c]
    for j in range(10, 18):
        t = (j - 9) / 8
        u = 1 - t
        nv[j] = u**3 * low + 3 * u * u * t * ctl2 + 3 * u * t * t * ctl1 + t**3 * seam
    nf = h.attr("Neck", "indices").astype(int)
    # Close the original open lower ring inside the jacket.
    base = np.where(nu[0, :, 0] < 1)[0]
    base = base[np.argsort(nu[0, base, 0])]
    cap = np.c_[np.roll(base, -1), base, np.full(64, nv.size // 3)]
    neck = np.vstack([nv.reshape(-1, 3), nv[0, base].mean(0)])
    nuv = np.vstack([nu.reshape(-1, 2), [0.5, 0.98]])
    # Use unique vertices around the shared seam (UV split along the nape).
    rim2 = base + 17 * 65
    head = np.vstack([v[used], neck[rim2]])
    huv = np.vstack([tex[used], samples[base, 1:]])
    rim2h = np.arange(len(used), len(head))
    pos = xyz(h, head)
    same = np.all(v[used] == p[used], axis=1)
    pos[: len(used)][same] = h.attr(h.head, "POSITION")[used][same]
    raw = h.attr(h.head, "NORMAL")[used]
    w = 0.12 * ramp((16 - p[used, 1]) / 20) * ramp((np.abs(p[used, 0]) - 31) / 15) + 0.88 * ramp(
        (-p[used, 1] - 32) / 20
    ) * ramp((82 - p[used, 2]) / 24)
    w = np.maximum(w, ramp((1.34 - rad[used]) / 0.32) * ramp((-p[used, 1] - 18) / 14))
    # Masked fairing weights in model space. All other vertices are anchors.
    blend = ramp((1.33 - rad[used]) / 0.27) * ramp((-p[used, 1] - 12) / 14)
    blend *= ramp((80 - p[used, 2]) / 20)
    smooth = np.r_[blend, np.ones(64), np.repeat(ramp((np.arange(18) - 6) / 6), 65), 0.0]
    np.savez(
        path,
        smooth=smooth,
        head=pos,
        huv=huv,
        hf=f,
        neck=xyz(h, neck),
        nuv=nuv,
        nf=np.vstack([nf, cap]),
        rim=rim,
        rim2=rim2h,
        plane=head[:, [0, 2]],
        old_normals=raw,
        weight=np.minimum(w, 1),
    )


def register(h, folder, asset):
    reg = dict(h.reg, source={"file": asset.name, "sha256": sha256(asset)})
    (folder / "registration.json").write_text(json.dumps(reg, indent=2))


def rebuild(src, out, blender):
    h = Form05(src, "B")
    refs = {"front.png": h.reg["artwork_sha256"]}
    for v in h.reg["views"].values():
        for key in ("panel", "reference_parts"):
            refs[v[key]["file"]] = v[key]["sha256"]
    for name, digest in refs.items():
        if sha256(src / name) != digest:
            raise ValueError(f"Changed artwork or mask: {name}")
    out.mkdir(parents=True)
    glb, cycles = out / "B", out / "cycles"
    glb.mkdir()
    cycles.mkdir()
    with TemporaryDirectory() as tmp:
        surface = Path(tmp) / "surface.npz"
        model = Path(tmp) / "look.glb"
        model.write_bytes(h.data)
        prepare(h, surface)
        worker = Path(__file__).with_name("_face_jaw_blender.py")
        subprocess.run(
            [
                blender,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "-P",
                str(worker),
                "--",
                str(model),
                str(surface),
                str(out),
            ],
            check=True,
        )
    for folder, asset in [(glb, glb / "look.glb"), (cycles, cycles / "B.blend")]:
        for name in refs:
            shutil.copyfile(src / name, folder / name)
            if sha256(folder / name) != refs[name]:
                raise ValueError(f"Changed during copy: {name}")
        register(h, folder, asset)
        print(folder, sha256(folder / "registration.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Pinned form05/B directory")
    parser.add_argument("output", type=Path, help="New study directory")
    parser.add_argument("--blender", default="blender")
    args = parser.parse_args()
    rebuild(args.source.resolve(), args.output.resolve(), args.blender)
