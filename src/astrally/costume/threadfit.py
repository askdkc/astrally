"""Pinned ThreadFit directional projection for authored 3D costume panels."""

import ctypes as c
import hashlib
import json
import os
import shlex
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile

import numpy as np

COMMIT = "86bfe66fdc68c14f5b1c242f3240ece11d40c523"
SOURCES = {
    "Surfaces.cpp": "b441c5276d3a3da7bb1cda9df11e7877f64174980e97ed5e6619f202166efefd",
    "ThreadFitSurfaces.h": "e4b5b622edc25cd0e69fe891dd682b6b85c3388a809349a94829d24ca7ae527a",
    "OrderedLayers.inl": "d9e2878537cce9d7a65d2d47b6272c29742f5fd16e0a7d74d9e3d76d78f4a1f1",
}
REQUIRED = {"frame_ids", "inner_xyz", "outer_xyz", "inner_tri", "outer_tri", "escape_xyz"}
MAX_BYTES = 512 * 1024 * 1024


class Stats(c.Structure):
    _fields_ = [
        (name, c.c_int)
        for name in (
            "candidates",
            "point",
            "edge",
            "blocked",
            "degenerate",
            "moved",
            "limited",
            "passes",
        )
    ] + [("max_push", c.c_float), ("max_demand", c.c_float)]


def compile_engine(upstream, build):
    """Compile only the reviewed local C ABI and verify every source byte before use."""
    for name, expected in SOURCES.items():
        spec = f"{COMMIT}:ThreadFit/runtime/src/{name}"
        data = subprocess.check_output(
            ["git", "-C", str(upstream), "show", spec], timeout=20, stderr=subprocess.PIPE
        )
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"ThreadFit source digest mismatch: {name}")
        (build / name).write_bytes(data)
    library = build / "surface.bin"
    subprocess.run(
        [
            *shlex.split(os.environ.get("CXX", "c++")),
            "-std=c++17",
            "-O3",
            "-shared",
            "-fPIC",
            str(build / "Surfaces.cpp"),
            "-o",
            str(library),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return library


def load_engine(path):
    engine = c.CDLL(str(path))
    void, integer, real = c.c_void_p, c.c_int, c.c_float
    engine.fit_surface_open.argtypes = [integer, void, integer, integer, void, integer]
    engine.fit_surface_open.restype = void
    engine.fit_surface_project.argtypes = [
        void,
        void,
        integer,
        void,
        integer,
        void,
        void,
        void,
        real,
        real,
        real,
        integer,
        integer,
        void,
        c.POINTER(Stats),
    ]
    engine.fit_surface_project.restype = integer
    engine.fit_surface_close.argtypes = [void]
    engine.fit_surface_close.restype = None
    return engine


def read_shot(path):
    with ZipFile(path) as archive:
        members = archive.infolist()
        names = {entry.filename.removesuffix(".npy") for entry in members}
        if (
            not names >= REQUIRED
            or not names <= REQUIRED | {"mobility"}
            or len(members) != len(names)
            or any(not entry.filename.endswith(".npy") for entry in members)
            or sum(entry.file_size for entry in members) > MAX_BYTES
        ):
            raise ValueError("invalid ThreadFit shot archive (keys, duplicates or size)")
    with np.load(path, allow_pickle=False) as data:
        arrays = {name: data[name] for name in names}
    frames = arrays["frame_ids"]
    if (
        frames.ndim != 1
        or frames.dtype.kind not in "iu"
        or not frames.size
        or int(frames.min()) < -1_000_000
        or int(frames.max()) > 1_000_000
        or not np.all(np.diff(frames.astype(np.int64)) == 1)
    ):
        raise ValueError("frame_ids must be consecutive integer Blender frame numbers")
    for layer in ("inner", "outer"):
        xyz, tri = arrays[f"{layer}_xyz"], arrays[f"{layer}_tri"]
        if (
            xyz.ndim != 3
            or xyz.shape[0] != frames.size
            or not 3 <= xyz.shape[1] <= 2_000_000
            or xyz.shape[2] != 3
        ):
            raise ValueError(f"invalid {layer} vertex dimensions")
        if (
            tri.ndim != 2
            or tri.shape[1] != 3
            or not 1 <= len(tri) <= 4_000_000
            or tri.dtype.kind not in "iu"
            or tri.min() < 0
            or tri.max() >= xyz.shape[1]
            or (np.diff(np.sort(tri, axis=1), axis=1) == 0).any()
        ):
            raise ValueError(f"invalid {layer} triangle topology")
        arrays[f"{layer}_tri"] = np.ascontiguousarray(tri, dtype=np.int32)
    outer_shape = arrays["outer_xyz"].shape
    for name, limit in (("inner_xyz", 1000), ("outer_xyz", 1000), ("escape_xyz", 1.01)):
        a = arrays[name]
        if (
            name == "escape_xyz"
            and a.shape != outer_shape
            or a.dtype.kind not in "fiu"
            or not np.isfinite(a).all()
            or np.any(np.abs(a.astype(np.float64)) > limit)
        ):
            raise ValueError(f"invalid values or dimensions in {name}")
        arrays[name] = np.ascontiguousarray(a, dtype=np.float32)
    if not np.allclose(np.linalg.norm(arrays["escape_xyz"], axis=2), 1, atol=1e-4, rtol=0):
        raise ValueError("each escape_xyz must be a unit outward direction")
    mobility = arrays.get("mobility", np.ones(outer_shape[1], dtype=np.float32))
    if (
        mobility.shape != (outer_shape[1],)
        or mobility.dtype.kind not in "fiu"
        or not np.isfinite(mobility).all()
        or np.any(mobility < 0)
        or np.any(mobility > 1)
    ):
        raise ValueError("invalid mobility: need one weight in [0,1] per outer point")
    arrays["mobility"] = np.ascontiguousarray(mobility, dtype=np.float32)
    return arrays


@contextmanager
def pair(engine, shot):
    ni, no = (shot[f"{side}_xyz"].shape[1] for side in ("inner", "outer"))
    inner, outer = (shot[f"{side}_tri"] for side in ("inner", "outer"))
    handle = engine.fit_surface_open(
        ni, inner.ctypes.data, inner.size, no, outer.ctypes.data, outer.size
    )
    if not handle:
        raise ValueError("ThreadFit rejected authored topology")
    try:
        yield handle
    finally:
        engine.fit_surface_close(handle)


def project(engine, handle, inner, outer, escape, mobility, settings, out):
    stats = Stats()
    result = engine.fit_surface_project(
        handle,
        inner.ctypes.data,
        len(inner),
        outer.ctypes.data,
        len(outer),
        escape.ctypes.data,
        mobility.ctypes.data,
        None,
        *settings,
        out.ctypes.data,
        c.byref(stats),
    )
    if result != 0:
        raise ValueError(f"ThreadFit contact projection failed ({result})")
    return stats


def solve(engine, shot, settings):
    outer = np.empty_like(shot["outer_xyz"])
    residual = np.empty_like(outer[0])
    moved = []
    with pair(engine, shot) as handle:
        for i, frame in enumerate(shot["frame_ids"]):
            geometry = shot["inner_xyz"][i], shot["outer_xyz"][i], shot["escape_xyz"][i]
            stats = project(engine, handle, *geometry, shot["mobility"], settings, outer[i])
            after = project(
                engine,
                handle,
                geometry[0],
                outer[i],
                geometry[2],
                shot["mobility"],
                settings,
                residual,
            )
            if (
                stats.degenerate
                or after.degenerate
                or after.blocked
                or after.max_demand > 2e-6
                or not np.isfinite(outer[i]).all()
            ):
                raise ValueError(
                    f"unresolved authored contact or degenerate geometry at frame {frame}"
                )
            moved.append(stats.moved)
    return outer, moved


def publish(folder, destination, shot, outer, source_sha256):
    """Expose a complete bake only; never overwrite source or a previous bake."""
    staged = folder / "output.npz"
    with staged.open("xb") as output:
        np.savez(
            output,
            frame_ids=shot["frame_ids"],
            outer_xyz=outer,
            outer_tri=shot["outer_tri"],
            source_sha256=source_sha256,
        )
    os.link(staged, destination)


def main(args):
    from astrally.movie.project import sha256

    try:
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("output already exists; choose a new revision")
        if not (0 < args.gap <= 0.25 and 0 < args.search <= 1):
            raise ValueError("gap must be in (0, 0.25] m and search in (0, 1] m")
        source_sha256 = sha256(args.input)
        shot = read_shot(args.input)
        with tempfile.TemporaryDirectory(
            prefix=".threadfit-", dir=args.out.absolute().parent
        ) as name:
            temp = Path(name)
            engine = load_engine(compile_engine(args.upstream, temp))
            outer, moved = solve(engine, shot, (args.gap, args.search, 1.0, 4, 4))
            if sha256(args.input) != source_sha256:
                raise ValueError("input shot changed during baking")
            publish(temp, args.out, shot, outer, source_sha256)
        result = dict(
            status="candidate",
            release=False,
            source_commit=COMMIT,
            audited_band="authored directional contact only",
            frames=len(moved),
            moved_vertices_by_frame=moved,
            output=str(args.out),
        )
        status = 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = dict(error=str(exc), release=False)
        status = 2
    print(json.dumps(result, ensure_ascii=False))
    return status


def register(subparsers):
    command = subparsers.add_parser(
        "threadfit-contact", help="Finish one authored 3D cloth contact pair"
    )
    command.add_argument("input", type=Path)
    command.add_argument(
        "--upstream", type=Path, required=True, help="Local ThreadFit Git checkout"
    )
    command.add_argument("-o", "--out", type=Path, required=True)
    command.add_argument("--gap", type=float, default=0.003, help="Directional clearance in metres")
    command.add_argument("--search", type=float, default=0.03, help="Inward search band in metres")
    command.set_defaults(func=main)
