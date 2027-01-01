"""Cache only bundled, self-contained native builds. Shaders load on every invocation."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Literal

from astrally.lispect import runtime_dir
from astrally.movie.project import fingerprint, sha256


def _private_cache() -> Path | None:
    root = Path(os.environ.get("ASTRALLY_METAL_HOME", Path.home() / ".cache/astrally/metal"))
    cache = _writable_cache(root)
    if cache or "ASTRALLY_METAL_HOME" in os.environ or sys.platform != "darwin":
        return cache
    # A read-only home is common in batch jobs. Only reuse a private macOS
    # temporary directory. Never put executable caches directly in shared /tmp.
    temp = Path(gettempdir()).resolve()
    info = temp.stat()
    if info.st_uid == os.getuid() and not info.st_mode & 0o077:
        return _writable_cache(temp / "astrally-native")
    return None


def _writable_cache(root: Path) -> Path | None:
    cache = root / "direct"
    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path in (root, cache):
            info = path.lstat()
            if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
                return None
        if os.access(cache, os.W_OK):
            return cache
    except OSError:
        pass
    return None


@contextmanager
def compiled_host(
    name: Literal[
        "character",
        "host",
        "contact",
        "sakuga",
        "sakuga_flow",
        "fields",
        "fields_gpu",
        "school",
        "finish_counts",
        "reference_kernel",
        "finish_lispect",
        "finish_metal",
        "plate_metal",
        "depth_metal",
        "coupled_metal",
        "hybrid_guard",
        "color_metal",
        "edge_metal",
        "gnm_metal",
        "gnm_cpu",
        "gnm_model",
        "temporal_parts",
        "muse_rgb",
        "review_pixels",
        "color_scan",
        "mesh_scan",
        "cel_paint",
        "manga",
        "motion_scan",
        "placements",
        "mesh_check",
        "layer_scan",
        "pixel_stack",
        "part_split",
        "scene_infer",
        "surface_recovery",
        "score_mix",
    ],
    log: Path | None = None,
) -> Iterator[Path]:
    if name not in (
        "character",
        "host",
        "contact",
        "sakuga",
        "sakuga_flow",
        "fields",
        "fields_gpu",
        "school",
        "finish_counts",
        "reference_kernel",
        "finish_lispect",
        "finish_metal",
        "plate_metal",
        "depth_metal",
        "coupled_metal",
        "hybrid_guard",
        "color_metal",
        "edge_metal",
        "gnm_metal",
        "gnm_cpu",
        "gnm_model",
        "temporal_parts",
        "muse_rgb",
        "review_pixels",
        "color_scan",
        "mesh_scan",
        "cel_paint",
        "manga",
        "motion_scan",
        "placements",
        "mesh_check",
        "layer_scan",
        "pixel_stack",
        "part_split",
        "scene_infer",
        "surface_recovery",
        "score_mix",
    ):
        raise ValueError("unknown packaged host")
    source = Path(__file__).with_name(name + ".mm")
    flags = ["/usr/bin/clang++", "-std=c++20", "-O2", "-fobjc-arc"]
    for framework in ("Foundation", "Metal"):
        flags.extend(["-framework", framework])
    if name == "host":
        flags.extend(["-framework", "MetalPerformanceShaders"])
    if name in ("sakuga_flow", "fields_gpu", "school"):
        flags.append("-dynamiclib")
    if name in ("contact", "sakuga", "fields", "finish_counts", "reference_kernel"):
        source = source.with_suffix(".cpp")
        compiler = shutil.which("c++")
        if compiler is None:
            raise RuntimeError("Native solver requires a C++ compiler")
        flags = [
            compiler,
            "-std=c++17" if name in ("contact", "finish_counts") else "-std=c++20",
            "-O3",
            "-ffp-contract=off",
            "-shared",
            "-fPIC",
        ]
    env = None
    dependencies = []
    bridge = None
    emit = None
    bridges = (
        "temporal_parts",
        "muse_rgb",
        "review_pixels",
        "color_scan",
        "mesh_scan",
        "cel_paint",
        "manga",
        "motion_scan",
        "placements",
        "mesh_check",
        "layer_scan",
        "pixel_stack",
        "part_split",
        "scene_infer",
        "surface_recovery",
        "score_mix",
    )
    kernels = ()
    if name == "finish_metal":
        kernels = tuple(source.with_name(k + ".lisp") for k in ("finish_range", "finish_check"))
    elif name == "color_metal":
        kernels = (source.with_name("color_endpoints.lisp"),)
    elif name == "coupled_metal":
        kernels = tuple(source.with_name(k + ".lisp") for k in ("coupled_predict", "coupled_check"))
    elif name == "depth_metal":
        kernels = (source.with_name("depth_tiles.lisp"),)
    elif name == "plate_metal":
        kernels = (source.with_name("sdr_guard.lisp"),)
    elif name == "edge_metal":
        kernels = (source.with_name("edge_min.lisp"),)
    elif name == "gnm_metal":
        kernels = (source.with_name("gnm_skin.lisp"),)
    lispect_units = ("finish_lispect", "hybrid_guard", "gnm_model", "gnm_cpu")
    if name in lispect_units or name in bridges or kernels:
        if not kernels:
            source = source.with_name(
                "finish_counts.lisp" if name == "finish_lispect" else name + ".lisp"
            )
        tool = shutil.which(os.getenv("LISPECT") or "lispect")
        if (kernels or not tool) and not os.getenv("LISPECT") and sys.prefix != sys.base_prefix:
            tool = shutil.which(str(Path(sys.prefix) / "bin" / "lispect")) or tool
        if not tool:
            raise RuntimeError("Lispect unavailable")
        exe = Path(tool).resolve()
        # The standalone compiler needs its matching runtime. The Cargo CLI embeds it.
        runtime = runtime_dir(exe)
        header = runtime / "lispect.h" if runtime else None
        env = os.environ.copy()
        dependencies.append(sha256(exe))
        if header and header.is_file():
            env["LISPECT_RUNTIME_DIR"] = str(header.parent.resolve())
            dependencies.append(sha256(header))
            # A release wrapper can remain unchanged while its compiler is upgraded.
            compiler = exe.parent / "target" / "arm64" / "lispect"
            if compiler.is_file():
                dependencies.append(sha256(compiler))
        clang = shutil.which("clang")
        if clang:
            dependencies.extend([clang, Path(clang).stat().st_mtime_ns])
        if kernels:
            if not header:
                raise RuntimeError("Set LISPECT_RUNTIME_DIR to the Lispect compiler directory")
            metal = header.with_name("lispect-metal.h").resolve()
            if not metal.is_file():
                raise RuntimeError("Set LISPECT_RUNTIME_DIR to the Lispect compiler directory")
            flags.extend(["-dynamiclib", "-I", str(metal.parent)])
            dependencies.extend([sha256(metal), *(sha256(k) for k in kernels)])
        elif name in ("hybrid_guard", "gnm_model"):
            flags = [str(exe), "build", "--shared", "--verified"]
        elif name == "gnm_cpu":
            if not clang:
                raise RuntimeError("GNM requires Clang for the native Lispect target")
            emitter = source.with_name("gnm_emit.lisp")
            emit = [str(exe), "run", str(emitter), str(source)]
            flags = [clang, "-O3", "-ffp-contract=off", "-std=c11", "-shared", "-fPIC", "-lm"]
            dependencies.extend([emit, sha256(emitter)])
        elif name in bridges:
            if not clang:
                raise RuntimeError(f"{name} requires Clang")
            bridge = source.with_suffix(".c")
            emit = [str(exe), "emit-c", "--shared", "--verified", str(source)]
            flags = [clang, "-O3", "-std=c11", "-shared", "-fPIC", "-x", "c"]
            if name in ("mesh_scan", "motion_scan", "placements", "layer_scan", "score_mix"):
                flags.insert(2, "-ffp-contract=off")
            if name == "mesh_check":
                import sysconfig

                include = Path(sysconfig.get_path("include"))
                if not (include / "Python.h").is_file():
                    raise RuntimeError("CPython headers unavailable")
                flags.extend(["-I", str(include)])
                if sys.platform == "darwin":
                    flags.extend(["-undefined", "dynamic_lookup"])
                dependencies.extend([sys.version, sysconfig.get_config_var("SOABI")])
            if header and header.is_file():
                flags.extend(["-I", str(header.parent.resolve())])
            dependencies.extend([emit, sha256(bridge)])
        else:
            flags = [
                str(exe),
                "build",
                "--shared",
                "--verified",
                "--jobs",
                "8",
                "--batch",
                "(sum flags (u32 4 0 1 2) (u16 4 3)) "
                "(any positive (u16 4 0 1 2)) (any zero (u16 4 0 1 2)) "
                "(any different (u16 1 0) (u16 1 0))",
            ]
    key = fingerprint(
        [
            name,
            sha256(source),
            flags,
            *dependencies,
            platform.machine(),
            platform.release(),
            Path(flags[0]).stat().st_mtime_ns,
            [os.getenv(v) for v in ("DEVELOPER_DIR", "SDKROOT", "MACOSX_DEPLOYMENT_TARGET")],
        ]
    )
    cache = _private_cache()
    entry = cache / key if cache else None
    if entry and entry.is_dir() and not entry.is_symlink():
        binary = entry / "draw"
        digest = entry / "sha256"
        if (
            binary.is_file()
            and not binary.is_symlink()
            and digest.is_file()
            and not digest.is_symlink()
            and digest.read_bytes() == sha256(binary).encode()
        ):
            if log:
                with log.open("x") as stream:
                    stream.write(f"Reused bundled host {key}\n")
            yield binary
            return
    with TemporaryDirectory(dir=cache, prefix="astrally-build-") as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir(mode=0o700)
        binary = stage / "draw"
        for kernel in kernels:
            code = subprocess.run(
                [str(exe), "emit-metal-host", str(kernel)],
                capture_output=True,
                timeout=60,
                env=env,
                cwd=stage,
            )
            if code.returncode:
                raise RuntimeError(code.stderr.decode(errors="replace")[-2000:] or "Lispect failed")
            (Path(tmp) / (kernel.stem + ".inc")).write_bytes(code.stdout)
        if kernels:
            flags.extend(["-I", tmp])
        if emit is not None:
            code = subprocess.run(emit, capture_output=True, timeout=60, env=env, cwd=stage)
            if code.returncode:
                raise RuntimeError(code.stderr.decode(errors="replace")[-2000:] or "Lispect failed")
            source = Path(tmp) / "verified.c"
            source.write_bytes(code.stdout + (b"\n" + bridge.read_bytes() if bridge else b""))
        result = subprocess.run(
            [*flags, str(source), "-o", str(binary)],
            capture_output=True,
            text=True,
            timeout=60 if env else 1200,
            env=env,
            cwd=stage if env else None,
        )
        if log:
            with log.open("x") as stream:
                stream.write(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(result.stderr[-2000:] or "Native build failed")
        if entry and not entry.exists():
            (stage / "sha256").write_text(sha256(binary))
            try:
                stage.rename(entry)
            except OSError:
                # A concurrent build can win publication. Use our own binary.
                pass
            else:
                binary = entry / "draw"
        yield binary
