"""Matched normal construction and surface packet replay on unchanged geometry."""

import argparse
import json
import struct
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import numpy as np
from PIL import Image

from astrally.face.head_template import DATA
from astrally.movie.project import sha256
from astrally.production import appearance, volume
from astrally.surface.garment_mesher import Fit, build_ir


def assets():
    with np.load(DATA, allow_pickle=False) as f:
        for name in ("Head", "Bob", "Sweater"):
            yield (
                name,
                f[name + "V"].astype(float) * 0.00001,
                f[name + "Q"].cumsum(0, dtype="i"),
            )
    ir = build_ir("kimono", Fit())
    yield "FitProxy", np.asarray(ir["proxy"]["vertices"]), np.asarray(ir["proxy"]["faces"])
    yield (
        "Kimono",
        np.vstack([p["vertices"] for p in ir["pieces"]]),
        np.vstack(
            [
                np.asarray(p["faces"]) + sum(len(x["vertices"]) for x in ir["pieces"][:i])
                for i, p in enumerate(ir["pieces"])
            ]
        ),
    )
    n, m = 192, 96
    i, j = np.mgrid[:n, :m]
    u = i * (2 * np.pi / n)
    v = j * (2 * np.pi / m)
    r = 0.34 + 0.12 * np.cos(v)
    a = np.arange(n * m).reshape(n, m)
    b = np.roll(a, -1, axis=0)
    yield (
        "Torus",
        np.stack([r * np.cos(u), r * np.sin(u), 0.12 * np.sin(v)], axis=-1).reshape(-1, 3),
        np.stack([a, b, np.roll(b, -1, axis=1), np.roll(a, -1, axis=1)], axis=-1).reshape(-1, 4),
    )


def original(mesh):
    points = np.asarray(mesh["vertices"], dtype=float)
    indices = np.array(
        [(f[0], f[i], f[i + 1]) for f in mesh["faces"] for i in range(1, len(f) - 1)]
    )
    a, b, c = points[indices].transpose(1, 0, 2)
    normals = np.zeros_like(points)
    for col in indices.T:
        np.add.at(normals, col, np.cross(b - a, c - a))
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    return points, indices, normals


def candidate(mesh):
    return appearance.geometry(mesh, quad_normals=True)


def quality(name, mesh, fn):
    points, indices, normals = fn(mesh)
    changed = fn(dict(mesh, faces=np.roll(mesh["faces"], 1, axis=1)))[2]
    delta = np.linalg.norm(normals - changed, axis=1)
    report = dict(
        mean_shift=float(delta.mean()),
        max_shift=float(delta.max()),
        affected=int((delta > 1e-6).sum()),
        missing=int((np.linalg.norm(normals, axis=1) < 0.999).sum()),
    )
    if name == "Torus":
        analytic = points.copy()
        analytic[:, :2] -= (
            0.34 * points[:, :2] / np.linalg.norm(points[:, :2], axis=1, keepdims=True)
        )
        report["mean_error"] = float(np.linalg.norm(normals - analytic / 0.12, axis=1).mean())
    return report


def export(folder, mesh, fn, view):
    p, t, n = fn(mesh)
    appearance.project(folder, mesh, p, t, n, view, (384, 384), indexed=fn is candidate)
    if fn is candidate:
        with (folder / "triangles.bin").open("rb") as f:
            header = struct.unpack("<8sII", f.read(16))
            if header != (b"ASTRIDX1", len(p), len(t)):
                raise ValueError("Invalid header")
            packet = np.fromfile(f, "<f4", len(p) * 16).reshape(len(p), 16)
            indices = np.fromfile(f, "<u4").reshape(len(t), 3)
        if indices.max() >= len(p) or not np.isfinite(packet).all():
            raise ValueError("Invalid indexed packet")
        return packet, indices
    packet = np.fromfile(folder / "triangles.bin", "<f4").reshape(len(t), 3, 16)
    if not np.isfinite(packet).all():
        raise ValueError("Invalid surface packet")
    return packet


def inspect(folder, packet):
    # Replay the serialized triangle stream in the orthographic capture camera.
    xyz = packet[:, :, :3].astype(float)
    xy = (xyz[:, :, :2] * [1, -1] + 1) * 384
    tris = np.arange(len(packet) * 3).reshape(-1, 3)
    result = volume.mesh_scan.surface(xy, xyz[:, :, 2].ravel(), tris, 768, 768, False)
    if result is None:
        raise RuntimeError("Native visibility required")
    owner, weights = result
    idx = np.flatnonzero(owner >= 0)
    normals = np.einsum("ij,ijk->ik", weights[idx], packet[owner[idx], :, 4:7])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
    for tag, light in [
        ("left", [-1.0, 0.5, 0.65]),
        ("right", [1.0, 0.5, 0.65]),
        ("rear", [0.1, 0.5, -1.0]),
    ]:
        a = np.full(len(owner), 24, np.uint8)
        intensity = np.clip(normals @ (light / np.linalg.norm(light)), 0, 1)
        a[idx] = np.rint(48 + 207 * intensity)
        im = Image.fromarray(a.reshape(768, 768)).resize((384, 384), Image.Resampling.BOX)
        im.save(folder / f"{tag}.png")


def bench(root, rounds):
    root.mkdir(parents=True, exist_ok=False)
    report = dict(source=sha256(DATA), rounds=rounds, assets={})
    totals = {mode: np.zeros(rounds, dtype=np.int64) for mode in ["original", "candidate"]}
    for name, p, q in assets():
        mesh = dict(
            vertices=p,
            faces=q,
            colors_srgb=np.broadcast_to([160, 160, 160], p.shape),
            optics_rgba=np.broadcast_to([128, 0, 0, 0], (len(p), 4)),
        )
        center = (p.max(0) + p.min(0)) / 2
        view = volume.View(
            azimuth=25,
            elevation=12,
            width=float(np.ptp(p, axis=0).max() * 1.5),
            target=center.tolist(),
        )
        old = original(mesh)
        new = candidate(mesh)
        np.testing.assert_array_equal(old[1], new[1])
        data = dict(vertices=len(p), quads=len(q))
        modes = dict(original=original, candidate=candidate)
        for key, fn in modes.items():
            data[key] = dict(quality=quality(name, mesh, fn), geometry_ns=[], packet_ns=[])
        for i in range(-1, rounds):
            for key in modes if i % 2 else reversed(modes):
                fn = modes[key]
                start = perf_counter_ns()
                result = fn(mesh)
                elapsed = perf_counter_ns() - start
                with TemporaryDirectory(dir=root) as tmp:
                    start = perf_counter_ns()
                    packet = export(Path(tmp) / "payload", mesh, fn, view)
                    wall = perf_counter_ns() - start
                    if i >= 0:
                        data[key]["geometry_ns"].append(elapsed)
                        data[key]["packet_ns"].append(wall)
                        totals[key][i] += wall
                    digest = sha256(Path(tmp) / "payload/triangles.bin")
                    if digest != data[key].setdefault("sha256", digest):
                        raise RuntimeError("Packet changed")
                del result, packet
        for metric in ("geometry", "packet"):
            data[metric + "_speedup"] = median(data["original"][metric + "_ns"]) / median(
                data["candidate"][metric + "_ns"]
            )
        for key, fn in modes.items():
            folder = root / f"{name}-{key}"
            saved = export(folder, mesh, fn, view)
            if sha256(folder / "triangles.bin") != data[key]["sha256"]:
                raise RuntimeError("Saved packet mismatch")
            data[key]["bytes"] = (folder / "triangles.bin").stat().st_size
            if key == "candidate":
                vertices, indices = saved
                np.testing.assert_array_equal(indices, new[1])
                saved = vertices[indices]
            if key == "original":
                fixed = saved[:, :, :4].copy()
            else:
                np.testing.assert_array_equal(fixed, saved[:, :, :4])
            inspect(folder, saved)
        report["assets"][name] = data
        print(
            name,
            data["geometry_speedup"],
            data["packet_speedup"],
            data["candidate"]["quality"],
            flush=True,
        )
    report["packet_totals_ns"] = {k: v.tolist() for k, v in totals.items()}
    report["packet_speedup"] = float(median(totals["original"]) / median(totals["candidate"]))
    (root / "report.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("Need at least one pair")
    bench(args.folder.resolve(), args.rounds)
