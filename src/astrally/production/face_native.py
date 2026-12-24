"""Cold, opt-in Metal replay. Never accept a different renderer's image or a cached result."""

from __future__ import annotations

import ctypes as ct
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from astrally.movie.project import sha256

from . import face_edges as edges
from .face_passes import _lookup, _members, _strand_lines

KERNEL = Path(__file__).resolve().parents[1] / "direct" / "face_kernel.mm"
IO_WORKER = Path(__file__).with_name("_face_render_io.py")
BITS = {name: 1 << n for n, name in enumerate(edges.PARTS)}
LINE_BITS = sum(BITS[n] for n in edges.LINES)


def _build(folder):
    if sys.platform != "darwin":
        raise RuntimeError("Metal face verification requires macOS")
    start = time.monotonic()
    lib = folder / "face.dylib"
    result = subprocess.run(
        [
            "/usr/bin/clang++",
            "-std=c++20",
            "-O3",
            "-ffp-contract=off",
            "-fobjc-arc",
            "-dynamiclib",
            "-framework",
            "Foundation",
            "-framework",
            "Metal",
            str(KERNEL),
            "-o",
            str(lib),
        ],
        capture_output=True,
        text=True,
        cwd=folder,
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-1200:])
    module = ct.CDLL(str(lib))
    ptr, uint, timer = ct.c_void_p, ct.c_uint32, ct.POINTER(ct.c_double)
    module.face_init.argtypes = [ptr, ct.c_size_t]
    module.face_coverage.argtypes = [ptr, ptr, ptr, uint, uint, ptr, timer]
    module.face_scores.argtypes = [ptr, uint, uint, uint, ct.c_double, ptr, timer]
    message = ct.create_string_buffer(4096)
    if module.face_init(message, len(message)):
        raise RuntimeError(message.value.decode(errors="replace") or "No Metal command queue")
    return module, message.value.decode(), time.monotonic() - start


class MetalCheck:
    """One actor per object, one shared code build across the batch."""

    def __init__(self, build, threads):
        self.build = build
        self.threads = threads
        self.coverage_ms = []
        self.score_ms = []
        self.render_seconds = 0.0

    def extract(self, ids, combined, crypto, objects, *, contours, jaw_y):
        if (
            crypto.ndim != 3
            or crypto.shape[2] != 16
            or combined.shape != (*crypto.shape[:2], 4)
            or combined.dtype != np.float32
            or crypto.dtype != np.float32
            or not 0 < combined.shape[0] * combined.shape[1] <= 12_000_000
        ):
            raise ValueError("Expected full float RGBA and eight object coverage samples")
        labels = _lookup(ids, objects)
        table = np.array(
            sorted((key, sum(BITS[p] for p in _members(role))) for key, role in labels.items()),
            dtype=np.uint32,
        )
        rgb = np.require(combined, requirements=["C", "A"])
        raw = np.require(crypto, requirements=["C", "A"])
        bits = np.empty(raw.shape[:2], np.uint16)
        ms = ct.c_double()
        status = self.build.result()[0].face_coverage(
            rgb.ctypes.data,
            raw.ctypes.data,
            table.ctypes.data,
            len(table),
            bits.size,
            bits.ctypes.data,
            ct.byref(ms),
        )
        if status:
            raise ValueError(f"Invalid or unsupported Metal coverage (code {status})")
        self.coverage_ms.append(ms.value)
        if contours:
            hair = bits & BITS["hair"] != 0
            lines = _strand_lines(hair, raw[..., 0].view(np.uint32))
            lower = np.arange(bits.shape[0])[:, None] >= jaw_y
            jaw = (bits & BITS["face"] != 0) & edges.border(bits & BITS["head"] != 0) & lower
            bits[lines] |= BITS["texture"]
            bits[jaw] |= BITS["jaw"]
        return bits

    def scores(self, ref, cg, scale):
        if (
            ref.ndim != 2
            or ref.shape != cg.shape
            or ref.dtype != np.uint16
            or cg.dtype != np.uint16
            or not 0 < ref.size <= 12_000_000
            or not 1 <= scale <= 8
        ):
            raise ValueError("Invalid registered Metal masks")
        pair = np.ascontiguousarray(np.stack([ref, cg], axis=-1))
        counts = np.empty((len(BITS), 6), np.uint32)
        ms = ct.c_double()
        status = self.build.result()[0].face_scores(
            pair.ctypes.data,
            ref.shape[1],
            ref.shape[0],
            LINE_BITS,
            scale * edges.RADIUS,
            counts.ctypes.data,
            ct.byref(ms),
        )
        if status:
            raise ValueError(f"Metal edge reduction failed (code {status})")
        self.score_ms.append(ms.value)
        return {
            part: edges._metric(*map(int, row), line=part in edges.LINES)
            for part, row in zip(edges.PARTS, counts, strict=True)
        }

    def audit(self):
        if len(self.coverage_ms) != 8 or len(self.score_ms) != 8:
            raise ValueError("Expected eight freshly rendered Metal checks")
        return dict(
            render_seconds=self.render_seconds,
            coverage_gpu_ms=self.coverage_ms,
            scores_gpu_ms=self.score_ms,
        )


def batch(paths):
    if not paths:
        raise ValueError("Missing face manifests")
    start = time.monotonic()
    jobs = min(len(paths), 2)
    # Render workers alternate CPU tracing, IO and GPU dispatch. A static split
    # strands cores while the other process is off the CPU.
    threads = os.cpu_count() or 1
    with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=jobs + 1) as pool:
        build = pool.submit(_build, Path(tmp))
        checks = [MetalCheck(build, threads) for _ in paths]
        futures = [
            pool.submit(edges.evaluate, p, native=check)
            for p, check in zip(paths, checks, strict=True)
        ]
        reports = [f.result() for f in futures]
        _, gpu, build_seconds = build.result()
    return dict(
        reports=reports,
        passed=all(r["passed"] for r in reports),
        art_approved=False,
        renderer="Cycles CPU",
        device=gpu,
        threads_per_render=threads,
        kernel_sha256=sha256(KERNEL),
        io_sha256=sha256(IO_WORKER),
        build_seconds=build_seconds,
        runs=[c.audit() for c in checks],
        elapsed_seconds=time.monotonic() - start,
    )
