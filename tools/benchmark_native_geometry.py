"""Time geometry and stereo workloads across installs. Check full results between trials."""

import argparse
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
from benchmark_native_passes import measure
from PIL import Image

import astrally
from astrally.direct import hair, pose
from astrally.direct.shot import Asset
from astrally.harness import orrery, score
from astrally.movie.project import read_json, sha256
from astrally.procedural import compiler, generators
from astrally.production import appearance, atlas, volume


def _forest(_):
    g = compiler.Builder("oaks", dict(hidden=False, velocity=[0] * 3), 421, True)
    generators.generate(
        g, generators.Forest(type="ecology.temperate", count=300, leaf_blades=True, forms=2)
    )
    return g.prototypes, [(key, np.asarray(v)) for key, v in g.rows.items()]


def _solstice(root):
    folder = root / "instrument"
    orrery.create(folder)
    return lambda: {str(p.relative_to(folder)): sha256(p) for p in sorted(folder.rglob("*.json"))}


def _hair(_):
    lock = pose.Clump(
        id="tress",
        bone="head",
        path="fixture.png",
        sha256="0" * 64,
        approved_by="fixture",
        offset=[0, 0],
        z=0,
        guide=[[i * 5.0, 0.0] for i in range(32)],
        half_widths=[1.0] * 32,
        avoid=[dict(bone="head", center=[-8.0, 0.0], end=[-12.0, 3.0], radius=4.0)],
    )
    guide = hair.Guide(lock, 1 / 240)
    frames = []
    for t in range(480):
        guide.advance(
            {"head": pose.Segment(complex(5, 90 + t * 0.03), t * 0.0003, 0j)}, t / 4, 60, None
        )
        frames.append(guide.pos)
    return np.asarray(frames)


def _sheet():
    axis = np.linspace(-0.45, 0.45, 101)
    x, y = np.meshgrid(axis, axis)
    v = np.stack([x, np.sin(x * 5) * 0.1, y], axis=-1).reshape(-1, 3)
    f = np.arange(len(v)).reshape(x.shape)[:-1, :-1].ravel()[:, None] + [0, 1, 102, 101]
    colors = np.random.default_rng(317).integers(256, size=v.shape)
    return dict(vertices=v.tolist(), faces=f.tolist(), colors_srgb=colors.tolist())


def _atlas_job(root):
    y, x = np.mgrid[-64:64, -64:64]
    mask = ((x * x + y * y) < 40**2).astype(float)
    views = {str(i): volume.View(azimuth=45 * i) for i in range(8)}
    mesh = volume.fuse(views, {k: mask for k in views}, [0, 0, 0], 1.0, 32, {}, device="cpu")
    mesh["colors_srgb"] = [[50, 65, 128]] * len(mesh["vertices"])
    rng = np.random.default_rng(2)
    panels = {}
    for key in views:
        pic = rng.integers(256, size=(128, 128, 4), dtype=np.uint8)
        pic[..., 3] = (mask * 255).astype("B")
        path = root / f"in-{key}.png"
        Image.fromarray(pic).save(path)
        panels[key] = SimpleNamespace(image=Asset(file=path.name, sha256=sha256(path)))
    obj = SimpleNamespace(views=views, appearance=appearance.Appearance(atlas_size=1024))
    _, faces, normals = appearance.geometry(mesh)

    def run(folder):
        target = folder / "atlas.png"
        current = mesh.copy()
        missing = atlas.bake(target, current, obj, panels, root, root / "r.json", faces, normals)
        return lambda: (missing, sha256(target), current["corner_uv"])

    return run


def benchmark(rounds, baseline):
    tasks = {}
    report = dict(
        package=astrally.__file__,
        python=platform.python_version(),
        numpy=np.__version__,
        benchmark_sha256=sha256(Path(__file__)),
        rounds=rounds,
        workloads=tasks,
    )
    if baseline and baseline["benchmark_sha256"] != report["benchmark_sha256"]:
        raise ValueError("Use the same benchmark script for both releases")

    def check(key, run):
        old = baseline["workloads"][key] if baseline else None
        # Exclude first-call compilation. Each timed call gets an empty output folder.
        with TemporaryDirectory() as tmp:
            run(Path(tmp))
        tasks[key] = measure(run, rounds, old)

    mesh = _sheet()
    view = volume.View(azimuth=12, elevation=8)

    def render(_):
        image, alpha = volume.render(mesh, view, (1024, 1024), [120, 140, 160])
        return np.asarray(image), alpha

    check("mesh_compile", lambda _: compiler._mesh(mesh["vertices"], mesh["faces"]))
    check("forest", _forest)
    check("solstice_export", _solstice)
    check("surface_render", render)
    with TemporaryDirectory() as tmp:
        check("atlas_bake", _atlas_job(Path(tmp)))
    check("hair_480_steps", _hair)
    music = score.Score.model_validate(score.theme(144, 24, 72))
    check("stereo_score", lambda _: score.render(music, 144, 24, 1205))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("Expected positive rounds")
    print(
        json.dumps(
            benchmark(args.rounds, read_json(args.baseline) if args.baseline else None), indent=2
        )
    )
