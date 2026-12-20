"""Time paired, output-checked Astrally CPU workloads in the current environment."""

import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

import numpy as np
from PIL import Image

from astrally.direct import cel_paint, mesh_scan, motion_scan, reference_motion
from astrally.finish import paint
from astrally.hand import projection
from astrally.movie.project import sha256
from astrally.production import volume
from astrally.surface import groom_ir, hair_cloth


def paired(module, operation, rounds):
    times = {"reference": [], "native": []}
    for i in range(rounds):
        outputs = {}
        for name in times if i % 2 == 0 else reversed(times):
            with ExitStack() as stack:
                if name == "reference":
                    stack.enter_context(patch.object(module, "library", lambda: None))
                start = perf_counter_ns()
                result = operation()
                times[name].append((perf_counter_ns() - start) / 1e6)
                outputs[name] = result
        for a, b in zip(outputs["reference"], outputs["native"], strict=True):
            if isinstance(a, np.ndarray):
                np.testing.assert_array_equal(a, b)
            elif a != b:
                raise ValueError(f"Output mismatch on round {i + 1}")
    ms = {key: median(series) for key, series in times.items()}
    return dict(median_ms=ms, speedup=ms["reference"] / ms["native"], trials_ms=times)


def mesh_inputs(rig):
    if rig:
        with np.load(rig, allow_pickle=False) as g:
            p, f = g["v"], g["f"]
            labels = g["w"].argmax(axis=1)[f[:, 0]].astype(np.uint8)
    else:
        mesh, _, _ = reference_motion.mannequin()
        p = np.asarray(mesh["vertices"])
        f = np.array(
            [
                (face[0], face[i], face[i + 1])
                for face in mesh["faces"]
                for i in range(1, len(face) - 1)
            ]
        )
        labels = (np.arange(len(f)) % 7).astype(np.uint8)
    view = volume.View(azimuth=18, elevation=8, target=[0, 0, 0.86], width=2.1)
    size = (768, 768)
    mesh = dict(vertices=p.tolist(), faces=f.tolist())
    points = np.column_stack([view.project(p, size), p @ np.cross(*view.axes()) + 2.5])
    return mesh, view, size, points, f, labels


def paint_inputs(root):
    regions = {}
    ink = np.zeros((540, 960), np.uint8)
    for j in range(4):
        for i in range(8):
            x, y = 10 + 117 * i, 10 + 129 * j
            k = 8 * j + i + 1
            ink[y : y + 122, [x, x + 108]] = 255
            ink[[y, y + 121], x : x + 109] = 255
            ink[y + 1 : y + 121, [x + 1, x + 107]] = 69
            regions[f"r{k}"] = dict(
                id=k * 1001, fill="a" if i % 2 else "b", ink="ink", seeds={"0": [x + 4, y + 5]}
            )
    for t in range(3):
        Image.fromarray(np.roll(ink, t, axis=1)).save(root / f"ink-{t}.png")
    path = root / "paint.json"
    path.write_text(
        json.dumps(
            dict(
                line="ink-{frame}.png",
                gap=1,
                end=3,
                palette=dict(a="#dd5677", b="#003344", ink="#151133"),
                regions=regions,
                script=[dict(start=0, name="day", intent="diagnostic")],
            )
        )
    )
    return path


def benchmark(rig, rounds):
    loads = {}
    for module in (mesh_scan, motion_scan, cel_paint):
        start = perf_counter_ns()
        if module.library() is None:
            raise RuntimeError(f"Missing native library {module.__name__}")
        loads[module.__name__] = (perf_counter_ns() - start) / 1e6
    if not motion_scan._compatible():
        raise RuntimeError("Incompatible BLAS, reference pose path active")
    mesh, view, size, points, faces, labels = mesh_inputs(rig)
    if len(faces) < 64 or points.dtype != np.float64:
        raise ValueError("Use a mesh with at least 64 triangles and float64 projections")
    _, bind, mapping = reference_motion.mannequin()
    packet = groom_ir.generate(
        groom_ir.normalize_profile(
            dict(guide_points=6, length_mm=130.0, diameter_mm=0.25, curl=0.25)
        ),
        2,
        4,
        12,
    )
    panel = hair_cloth.cloth_data(hair_cloth.demo_panel(packet))

    def render():
        image, alpha = volume.render(mesh, view, size, [200, 125, 25])
        return image.tobytes(), alpha

    def guides():
        depth, ids, masks = projection.raster(points, faces, labels, size, perspective=True)
        return depth, ids, masks, projection.edges(depth, 3).tobytes()

    def contacts():
        output = []
        for hair, cloth, stats in hair_cloth.simulate(
            packet, panel, frames=11, substeps=2, iterations=3, hair_accel=(0, 0, -3.5)
        ):
            output.extend([hair.sim_guides, hair.strands, cloth, stats])
        return output

    with TemporaryDirectory() as tmp:
        path = paint_inputs(Path(tmp))

        def painted():
            with TemporaryDirectory(dir=tmp) as stage:
                dest = Path(stage) / "take"
                report = paint.run(path, dest)
                return report, {
                    p.relative_to(dest): sha256(p) for p in dest.rglob("*") if p.is_file()
                }

        return dict(
            rounds=rounds,
            triangles=len(faces),
            rig_sha256=sha256(rig) if rig else None,
            build_or_load_ms=loads,
            perspective_raster=paired(
                mesh_scan,
                lambda: projection.raster(points, faces, labels, size, perspective=True),
                rounds,
            ),
            raster_and_edges=paired(mesh_scan, guides, rounds),
            mesh_render=paired(mesh_scan, render, rounds),
            paint_3_frames=paired(cel_paint, painted, rounds),
            contacts_11_frames=paired(motion_scan, contacts, rounds),
            retarget=paired(
                motion_scan,
                lambda: reference_motion.retarget(bind, mapping, "ground-transition"),
                rounds,
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rig", type=Path, help="Optional NPZ with v, f and w arrays in metres")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("Expected positive rounds")
    print(json.dumps(benchmark(args.rig, args.rounds), indent=2))
