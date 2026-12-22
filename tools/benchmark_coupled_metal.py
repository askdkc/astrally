"""Compare complete warmed coupled solves, excluding packet I/O and diagnostics."""

import argparse
import json
import platform
import statistics
import time
from pathlib import Path

import numpy as np

from astrally.direct.contact import native_step
from astrally.surface import groom_ir, hair_cloth
from astrally.surface.hair_cloth_gpu import Projector


def fixture(guides, points):
    profile = groom_ir.normalize_profile(
        dict(guide_points=points, length_mm=130.0, diameter_mm=0.25, curl=0.25)
    )
    packet = groom_ir.generate(profile, styles=2, simulations=guides, strands=2 * guides)
    return packet, hair_cloth.cloth_data(hair_cloth.demo_panel(packet))


def residual(hair, cloth, panel, radii):
    """Independent unsigned distance to every finite face, at output frames only."""
    points = np.vstack((hair.reshape(-1, 3), ((hair[:, 1:] + hair[:, :-1]) / 2).reshape(-1, 3)))
    radius = np.r_[radii.ravel(), ((radii[:, 1:] + radii[:, :-1]) / 2).ravel()] + panel.thickness
    faces = cloth[panel.triangles]
    # Disjoint padded AABBs cannot contribute positive residual.
    i, j = np.nonzero(
        np.all(
            (points[:, None] >= faces.min(1) - radius[:, None, None])
            & (points[:, None] <= faces.max(1) + radius[:, None, None]),
            axis=-1,
        )
    )
    if not len(i):
        return 0.0
    p = points[i]
    a, b, c = faces[j].transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    normal /= np.linalg.norm(normal, axis=1)[:, None]

    def dot(u, v):
        return np.einsum("ij,ij->i", u, v)

    inside = np.ones(len(i), bool)
    distance = np.full(len(i), np.inf)
    for u, v in ((a, b), (b, c), (c, a)):
        edge = v - u
        inside &= dot(np.cross(edge, p - u), normal) >= 0
        t = np.clip(dot(p - u, edge) / dot(edge, edge), 0, 1)
        distance = np.minimum(distance, np.linalg.norm(p - u - t[:, None] * edge, axis=1))
    distance[inside] = np.abs(dot(p - a, normal))[inside]
    return float(np.maximum(0, radius[i] - distance).max())


def measures(rows, packet, panel):
    rest = packet.sim_guides[..., :3].astype(float)
    faces = panel.triangles
    edges = np.unique(np.sort(np.vstack([faces[:, [i, i - 1]] for i in range(3)]), axis=1), axis=0)

    def lengths(x):
        return np.linalg.norm(x[edges[:, 0]] - x[edges[:, 1]], axis=-1)

    def segments(x):
        return np.linalg.norm(np.diff(x, axis=1), axis=-1)

    hair_rest, cloth_rest = segments(rest), lengths(panel.vertices)
    worst = np.zeros(3)
    for h, c, _ in rows:
        np.testing.assert_array_equal(h[:, :2], rest[:, :2])
        np.testing.assert_array_equal(c[panel.pinned], panel.vertices[panel.pinned])
        worst = np.maximum(
            worst,
            [
                np.max(np.abs(segments(h) / hair_rest - 1)),
                np.max(np.abs(lengths(c) / cloth_rest - 1)),
                residual(h, c, panel, packet.sim_guides[..., 3].astype(float)),
            ],
        )
    return dict(
        max_hair_length_error=worst[0],
        max_cloth_length_error=worst[1],
        max_overlap_m=worst[2],
        contacts=[r[2]["contacts"] for r in rows],
        max_pin_error_m=0.0,
    )


def compare(reference, candidate):
    peaks = []
    for i in (0, 1):
        error = np.array(
            [
                np.linalg.norm(a[i] - b[i], axis=-1).max()
                for a, b in zip(reference, candidate, strict=True)
            ]
        )
        peaks.append(dict(max_m=float(error.max()), frame=int(error.argmax())))
    return dict(hair=peaks[0], cloth=peaks[1])


def benchmark(gpu, guides, points, push_cloth, rounds, fine=False):
    packet, panel = fixture(guides, points)
    opts = dict(
        frames=11,
        substeps=6 if fine else 2,
        iterations=8 if fine else 3,
        guides_only=True,
        hair_accel=(0, 0, 0 if push_cloth else -3.5),
        cloth_accel=(0, 0, 3.5 if push_cloth else 0),
    )
    report, sequential = {}, {}
    backends = {
        "cpu-reference": {},
        "native": {"step_factory": native_step},
        "metal": {"projector": gpu},
        "lispect-metal": {"lispect_metal": True, "report": report},
        "sequential": {"lispect_metal": True, "contact_order": "sequential", "report": sequential},
    }

    if fine:
        # Matched convergence check on the self-contained solvers.
        backends = {k: backends[k] for k in ("native", "lispect-metal", "sequential")}

    def solve(key):
        return list(hair_cloth.simulate(packet, panel, **opts, **backends[key]))

    baseline = {key: solve(key) for key in backends}
    elapsed = {key: [] for key in backends}
    device, sequential_device = [], []
    keys = list(backends)
    for i in range(rounds):
        order = keys[i % len(keys) :] + keys[: i % len(keys)]
        for key in order:
            start = time.perf_counter()
            rows = solve(key)
            elapsed[key].append((time.perf_counter() - start) * 1000)
            if key == "lispect-metal":
                device.append(report["gpu_ms"])
            if key == "sequential":
                sequential_device.append(sequential["gpu_ms"])
            for a, b in zip(rows, baseline[key], strict=True):
                np.testing.assert_array_equal(a[0], b[0])
                np.testing.assert_array_equal(a[1], b[1])
                if a[2] != b[2]:
                    raise ValueError(f"nonrepeatable statistics on {key}")
    median = {key: statistics.median(samples) for key, samples in elapsed.items()}
    return dict(
        guides=guides,
        points=points,
        vertices=len(panel.vertices),
        faces=len(panel.triangles),
        options=opts,
        ms=elapsed,
        median_ms=median,
        lispect_metal_device_ms=device,
        sequential_device_ms=sequential_device,
        sequential_vs_native=compare(baseline["native"], baseline["sequential"]),
        speedup={k: v / median["lispect-metal"] for k, v in median.items()},
        diagnostics={k: measures(rows, packet, panel) for k, rows in baseline.items()},
        difference_from_lispect_metal={
            k: compare(rows, baseline["lispect-metal"])
            for k, rows in baseline.items()
            if k != "lispect-metal"
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=5, choices=range(1, 31))
    args = parser.parse_args()
    with Projector() as gpu:
        result = dict(
            device=gpu.device,
            macos=platform.mac_ver()[0],
            python=platform.python_version(),
            numpy=np.__version__,
            rounds=args.rounds,
            cases=[],
        )
        for config in [(4, 6, False), (4, 6, True), (32, 12, False)]:
            case = benchmark(gpu, *config, args.rounds)
            case["fine"] = benchmark(gpu, *config, args.rounds, fine=True)
            result["cases"].append(case)
            print(config, case["median_ms"], flush=True)
    with args.output.open("x") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    main()
