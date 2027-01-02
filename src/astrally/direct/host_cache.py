"""Cache only bundled, self-contained native builds. Shaders load on every invocation."""

from __future__ import annotations

import gzip
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from astrally import lispect
from astrally.movie.project import fingerprint, sha256

_CPU_HOSTS = {
    "contact": "c++17",
    "reference_kernel": "c++20",
    "sakuga": "c++20",
}
_METAL_LIBRARIES = {"sakuga_flow", "fields_gpu", "school"}
_LISPECT_KERNELS = {
    "finish_metal": ("finish_range", "finish_check"),
    "color_metal": ("color_endpoints",),
    "coupled_metal": ("coupled_predict", "coupled_check"),
    "depth_metal": ("depth_tiles",),
    "plate_metal": ("sdr_guard",),
    "edge_metal": ("edge_min",),
    "gnm_metal": ("gnm_skin",),
}
_LISPECT_BATCHES = {
    "finish_lispect": (
        "(sum flags (u32 4 0 1 2) (u16 4 3)) "
        "(any positive (u16 4 0 1 2)) (any zero (u16 4 0 1 2)) "
        "(any different (u16 1 0) (u16 1 0))"
    ),
    "muse_rgb": "(sum word-stats (u16 1 0) (u16 1 0))",
}
_BUFFER_PROGRAMS = {"clock_math", "fields", "gnm_cpu", "head_depth"}
_PORTABLE_UNITS = {"core_rules", "finish_lispect"}
_LISPECT_UNITS = {"hybrid_guard", "gnm_model", "muse_rgb"} | _BUFFER_PROGRAMS
_BRIDGES = {
    "temporal_parts", "review_pixels", "color_scan", "mesh_scan",
    "cel_paint", "manga", "motion_scan", "placements", "mesh_check", "layer_scan",
    "pixel_stack", "part_split", "scene_infer", "surface_recovery", "score_mix",
    "crop", "fiber_damage",
}
_BUFFER_BRIDGES = {
    "cel_paint", "color_scan", "crop", "fiber_damage", "layer_scan", "manga", "mesh_scan",
    "motion_scan", "part_split",
    "pixel_stack", "placements", "review_pixels", "scene_infer", "score_mix", "surface_recovery",
    "temporal_parts",
}
_PLATFORM_ADAPTERS = {"color_scan", "manga"}
_PACKAGE_SOURCES = {
    "clock_math": "core/clock_math.lisp",
    "core_rules": "core/core_rules.lisp",
    "crop": "finish/crop.lisp",
    "fiber_damage": "surface/fiber_damage.lisp",
    "finish_lispect": "direct/finish_counts.lisp",
    "head_depth": "face/head_depth.lisp",
}
_HOSTS = (
    {"character", "host"} | _CPU_HOSTS.keys() | _METAL_LIBRARIES | _LISPECT_KERNELS.keys()
    | _LISPECT_UNITS | _PORTABLE_UNITS | _BRIDGES
)


def bridge_sources(name: str) -> tuple[Path, ...]:
    """Return the inputs to a verified bridge in build order for provenance pins."""
    if name not in _BRIDGES:
        raise ValueError("Unknown Lispect bridge")
    directory = Path(__file__).parent
    source = (
        directory.parent / _PACKAGE_SOURCES[name]
        if name in _PACKAGE_SOURCES else directory / (name + ".lisp")
    )
    inputs = [source]
    if name in _BUFFER_BRIDGES:
        inputs.extend((source.with_name(name + "_buffers.lisp"), directory / "buffer_emit.lisp"))
    if name not in _BUFFER_BRIDGES or name in _PLATFORM_ADAPTERS:
        inputs.append(source.with_suffix(".c"))
    return tuple(inputs)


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
def compiled_host(name: str, log: Path | None = None) -> Iterator[Path]:
    if name not in _HOSTS:
        raise ValueError("unknown packaged host")
    source = Path(__file__).with_name(name + ".mm")
    flags = ["/usr/bin/clang++", "-std=c++20", "-O2", "-fobjc-arc"]
    for framework in ("Foundation", "Metal"):
        flags.extend(["-framework", framework])
    if name == "host":
        flags.extend(["-framework", "MetalPerformanceShaders"])
    if name in _METAL_LIBRARIES:
        flags.append("-dynamiclib")
    if name in _CPU_HOSTS:
        source = source.with_suffix(".cpp")
        compiler = shutil.which("c++")
        if compiler is None:
            raise RuntimeError("Native solver requires a C++ compiler")
        flags = [
            compiler,
            f"-std={_CPU_HOSTS[name]}",
            "-O3",
            "-ffp-contract=off",
            "-shared",
            "-fPIC",
        ]
    env = None
    dependencies = []
    bridge = None
    emit = []
    portable = None
    kernels = tuple(source.with_name(k + ".lisp") for k in _LISPECT_KERNELS.get(name, ()))
    emitter = source.with_name("buffer_emit.lisp")
    if name in _PACKAGE_SOURCES:
        source = source.parents[1] / _PACKAGE_SOURCES[name]
    if name in _PORTABLE_UNITS and (name == "core_rules" or not os.getenv("LISPECT")):
        # Build only pinned C or prove the checked-in source using host tools.
        from astrally.scripts.cel_law import tool_path

        path = tool_path()
        portable = lispect.verified_c_bundle(source)
        if portable:
            clang = shutil.which("clang", path=path) or shutil.which("cc", path=path)
            if not clang:
                raise RuntimeError("A C compiler is required for the bundled Lispect rules")
            env = {"PATH": path, "TMPDIR": gettempdir()}
            flags = [clang, "-O3", "-std=c11", "-shared", "-fPIC", "-I", str(portable.parent),
                     "-pthread", "-lm"]
            dependencies.extend([sha256(portable), sha256(portable.with_name("lispect.h"))])
        else:
            tool = lispect.compiler(trusted_path=path)
            if not tool:
                raise RuntimeError("Lispect is required for the production rules")
            env = lispect.compiler_env(tool, trusted_path=path)
            flags = [tool, "build", "--shared", "--verified"]
            if name in _LISPECT_BATCHES:
                flags.extend(["--jobs", "8", "--batch", _LISPECT_BATCHES[name]])
            dependencies.extend(sha256(p) for p in lispect.build_inputs(Path(tool).resolve(), env))
    elif name in _LISPECT_UNITS or name in _LISPECT_BATCHES or name in _BRIDGES or kernels:
        if not kernels and name not in _PACKAGE_SOURCES:
            source = source.with_suffix(".lisp")
        tool = lispect.compiler(prefer_venv=bool(kernels))
        if not tool:
            raise RuntimeError("Lispect unavailable")
        exe = Path(tool).resolve()
        env = lispect.compiler_env(exe)
        runtime = env.get("LISPECT_RUNTIME_DIR")
        dependencies.extend(sha256(path) for path in lispect.build_inputs(exe, env))
        clang = shutil.which("clang")
        if name in {"crop", "fiber_damage"} and clang is None:
            clang = shutil.which("cc")
        if clang:
            dependencies.extend([clang, Path(clang).stat().st_mtime_ns])
        if kernels:
            metal = Path(runtime) / "lispect-metal.h" if runtime else None
            if not metal or not metal.is_file():
                raise RuntimeError("Set LISPECT_RUNTIME_DIR to the Lispect compiler directory")
            flags.extend(["-dynamiclib", "-I", str(metal.parent)])
            dependencies.extend([sha256(metal), *(sha256(k) for k in kernels)])
        elif name in ("hybrid_guard", "gnm_model"):
            flags = [str(exe), "build", "--shared", "--verified"]
        elif name in _BUFFER_PROGRAMS:
            if not clang:
                raise RuntimeError(f"{name} requires Clang for the native Lispect target")
            emit.append([str(exe), "run", str(emitter), str(source)])
            flags = [clang, "-O3", "-std=c11", "-shared", "-fPIC", "-lm"]
            if name in {"fields", "gnm_cpu"}:
                flags.append("-ffp-contract=off")
            dependencies.append(sha256(emitter))
        elif name in _BRIDGES:
            if not clang:
                raise RuntimeError(f"{name} requires Clang")
            source, *inputs = bridge_sources(name)
            emit.append([str(exe), "emit-c", "--shared", "--verified", str(source)])
            if name in _BUFFER_BRIDGES:
                buffer, generator = inputs[:2]
                emit.append([str(exe), "run", str(generator), str(buffer)])
            if inputs[-1].suffix == ".c":
                bridge = inputs[-1]
            dependencies.extend(sha256(item) for item in inputs)
            flags = [clang, "-O3", "-std=c11", "-shared", "-fPIC", "-x", "c"]
            if name in {
                "mesh_scan", "motion_scan", "placements", "layer_scan", "score_mix", "fiber_damage",
            }:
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
            if runtime and (Path(runtime) / "lispect.h").is_file():
                flags.extend(["-I", runtime])
        else:
            flags = [
                str(exe),
                "build",
                "--shared",
                "--verified",
                "--jobs",
                "8",
                "--batch",
                _LISPECT_BATCHES[name],
            ]
    key = fingerprint(
        [
            name,
            sha256(source),
            flags,
            emit,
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
        if portable:
            source = Path(tmp) / "verified.c"
            source.write_bytes(gzip.decompress(portable.read_bytes()))
        elif emit:
            sections = []
            for command in emit:
                code = subprocess.run(command, capture_output=True, timeout=60, env=env, cwd=stage)
                if code.returncode:
                    message = code.stderr.decode(errors="replace")[-2000:]
                    raise RuntimeError(message or "Lispect failed")
                sections.append(code.stdout)
            if bridge:
                sections.append(bridge.read_bytes())
            source = Path(tmp) / "generated.c"
            source.write_bytes(b"\n".join(sections))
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
