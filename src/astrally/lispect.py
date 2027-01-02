"""Build and locate Astrally's pinned Lispect compiler and its runtime headers."""

import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

_SOURCE = Path(__file__).resolve().with_name("_lispect") / "compiler"
_HEADERS = ("lispect.h", "lispect-metal.h")
_PREFIX = "astrally-lispect-"
_NATIVE = _SOURCE.parent / "native" / "macos-arm64"


def _private_home_cache():
    import pwd

    directory = Path(pwd.getpwuid(os.getuid()).pw_dir)
    try:
        for part in (".cache", "astrally", "lispect"):
            directory /= part
            directory.mkdir(mode=0o700, exist_ok=True)
            info = directory.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o022
            ):
                return None
        if os.access(directory, os.W_OK):
            return directory
    except OSError:
        pass
    return None


def _build(staging, cc, path):
    staging.mkdir(mode=0o700)
    headers = staging / "compiler"
    headers.mkdir()
    for name in _HEADERS:
        shutil.copyfile(_SOURCE / name, headers / name)
    with gzip.open(_SOURCE / "lispect.c.gz", "rb") as code:
        result = subprocess.run(
            [cc, "-std=c11", "-O1", "-I", str(headers), "-x", "c", "-",
             "-pthread", "-lm", "-o", str(staging / "lispect")],
            input=code.read(),
            cwd=staging,
            env={"PATH": path, "TMPDIR": str(staging)},
            capture_output=True,
            timeout=120,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(
            "Astrally could not build the bundled Lispect compiler: "
            + result.stderr.decode(errors="replace")[-1500:]
        )


@cache
def _private_temporary_cache():
    # Keep the generated executable alive for the lifetime of this process.
    return TemporaryDirectory(prefix=_PREFIX)


def _cache_dir():
    if home := _private_home_cache():
        return home
    temp = Path(gettempdir()).resolve()
    info = temp.stat()
    if info.st_uid == os.getuid() and not info.st_mode & 0o077:
        root = temp / "astrally-lispect"
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077:
            return root
    return Path(_private_temporary_cache().name).resolve()


@cache
def _bundled(cc, path):
    digest = hashlib.sha256()
    for name in ("lispect.c.gz", *_HEADERS):
        digest.update((_SOURCE / name).read_bytes())
    tool = Path(cc).stat()
    digest.update(repr((cc, tool.st_size, tool.st_mtime_ns, platform.machine())).encode())
    root = _cache_dir()
    entry = root / (_PREFIX + digest.hexdigest()[:24])
    executable = entry / "lispect"
    if not os.access(executable, os.X_OK):
        with TemporaryDirectory(dir=root, prefix="build-") as work:
            staged = Path(work) / "bundle"
            _build(staged, cc, path)
            try:
                staged.rename(entry)
            except OSError:
                if not os.access(executable, os.X_OK):
                    raise
    if entry.is_symlink() or executable.is_symlink():
        raise RuntimeError("Unexpected symlink in Astrally's Lispect cache")
    return str(executable)


@cache
def _bundle_manifest():
    manifest = _NATIVE / "manifest.json"
    return json.loads(manifest.read_bytes()) if manifest.is_file() else {}


def _native_manifest():
    return _bundle_manifest() if sys.platform == "darwin" and platform.machine() == "arm64" else {}


@cache
def native_binary(name="lispect"):
    """Install the pinned native executable without running a host compiler."""
    artifact = _native_manifest().get(name)
    if artifact is None:
        return None
    expected = artifact["binary_sha256"]
    root = _cache_dir()
    entry = root / (_PREFIX + expected[:24])
    executable = entry / name
    if not executable.is_file():
        with TemporaryDirectory(dir=root, prefix="build-") as work:
            stage = Path(work) / "bundle"
            stage.mkdir(mode=0o700)
            source = gzip.decompress((_NATIVE / (name + ".gz")).read_bytes())
            if hashlib.sha256(source).hexdigest() != expected:
                raise RuntimeError(f"Bundled Lispect artifact changed: {name}")
            binary = stage / name
            binary.write_bytes(source)
            binary.chmod(0o700)
            try:
                stage.rename(entry)
            except OSError:
                if not executable.is_file():
                    raise
    if (
        entry.is_symlink()
        or executable.is_symlink()
        or not os.access(executable, os.X_OK)
        or hashlib.sha256(executable.read_bytes()).hexdigest() != expected
    ):
        raise RuntimeError(f"Invalid cached Lispect artifact: {name}")
    return str(executable)


def native_policy(program):
    """Select a verified executable only for the exact bundled program source."""
    pin = _native_manifest().get(program.stem, {}).get("source_sha256")
    if pin and hashlib.sha256(program.read_bytes()).hexdigest() == pin:
        return native_binary(program.stem)
    return None


def verified_c_bundle(program):
    """Return the previously verified C translation for the exact source revision."""
    entry = _bundle_manifest().get(program.stem, {})
    pin = entry.get("c_sha256")
    if not pin or hashlib.sha256(program.read_bytes()).hexdigest() != entry["source_sha256"]:
        return None
    archive = _SOURCE / f"{program.stem}.c.gz"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != pin:
        raise RuntimeError(f"Bundled Lispect translation changed: {program.stem}")
    return archive


def policy_command(program, path, subject):
    if binary := native_policy(program):
        return [binary], {"PATH": ""}
    if not shutil.which("z3", path=path) or not (executable := compiler(trusted_path=path)):
        raise ValueError(f"Lispect and Z3 are required for {subject}")
    return (
        [executable, "run", "--safe", str(program)],
        compiler_env(executable, trusted_path=path),
    )


def compiler(*, trusted_path=None, prefer_venv=False):
    """Resolve the bundled compiler, with explicit overrides for local tools."""
    if trusted_path is None and (override := os.getenv("LISPECT")):
        return shutil.which(os.path.expanduser(override))
    if native := native_binary():
        return native
    path = trusted_path if trusted_path is not None else os.defpath
    if trusted_path is None:
        # Build from host tools. Never compile via a relative or project PATH entry.
        path = os.pathsep.join(("/opt/homebrew/bin", "/usr/local/bin", os.defpath))
    if sys.platform in ("darwin", "linux") and (_SOURCE / "lispect.c.gz").is_file():
        cc = shutil.which("clang", path=path)
        if cc:
            return _bundled(cc, path)
    venv = None
    if trusted_path is None and sys.prefix != sys.base_prefix:
        venv = shutil.which(str(Path(sys.prefix) / "bin" / "lispect"))
        if prefer_venv and venv:
            return venv
    return shutil.which("lispect", path=trusted_path) or venv


def version(executable):
    """Report the selected compiler's version, including local overrides."""
    result = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, timeout=10, check=False
    )
    label, _, number = result.stdout.strip().partition(" ")
    return number if result.returncode == 0 and label == "lispect" and number else None


def runtime_dir(executable, *, use_override=True):
    path = Path(executable).resolve()
    root = path.parent
    if root.name.startswith(_PREFIX) and str(path) == native_binary():
        return _SOURCE
    if root.name.startswith(_PREFIX) and (root / "compiler" / "lispect.h").is_file():
        return root / "compiler"
    if use_override and (directory := os.getenv("LISPECT_RUNTIME_DIR")):
        return Path(directory).resolve()
    # Release archives put tools/lispect next to compiler/, while development
    # builds put the executable two levels below the source tree.
    bases = (root, root.parent.parent)
    if root.name == "tools":
        bases = (root.parent, *bases)
    for base in bases:
        folder = base / "compiler"
        if (folder / "lispect.h").is_file():
            return folder
    return None


def compiler_env(executable, *, trusted_path=None):
    """Pair the compiler with its own headers and the caller's solver search path."""
    env = os.environ.copy() if trusted_path is None else {"PATH": trusted_path}
    if headers := runtime_dir(executable, use_override=trusted_path is None):
        env["LISPECT_RUNTIME_DIR"] = str(headers)
        if trusted_path is not None and headers.parent.name.startswith(_PREFIX):
            env["TMPDIR"] = _private_temporary_cache().name
    return env


def build_inputs(executable, env):
    """List compiler files that must invalidate a cached native build."""
    yield executable
    if directory := env.get("LISPECT_RUNTIME_DIR"):
        header = Path(directory) / "lispect.h"
        if header.is_file():
            yield header
    # tools/lispect can stay the same while its release or build is upgraded.
    if executable.parent.name == "tools":
        root = executable.parent.parent
        for binary in (
            root / "lispect",
            root / "target" / "arm64" / "lispect",
            root / "target" / "x86_64" / "lispect",
        ):
            if binary.is_file():
                yield binary


def run_json(executable, action, source, subject, **options):
    result = subprocess.run(
        [executable, "--json", action, "-"],
        input=source,
        text=True,
        capture_output=True,
        check=False,
        **options,
    )
    if result.returncode:
        diagnostic = (result.stderr or result.stdout).strip()
        raise ValueError(f"Lispect rejected {subject}: {diagnostic or 'no diagnostic'}")
    try:
        answer = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid Lispect response for {subject}") from exc
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        raise ValueError(f"Incomplete Lispect {subject} proof")
    return answer


def verify_proofs(executable, source, count, subject, *, count_divisions=False, **options):
    """Verify generated theorems and return the total number of discharged obligations."""
    if type(count) is not int or count < 1:
        raise ValueError(f"Incomplete Lispect {subject} proof")

    def obligations(program, size):
        return 2 * size + (program.count("(/ ") if count_divisions else 0)

    def verify(program, size):
        answer = run_json(executable, "verify", program, subject, **options)
        for key, expected in (("theorems", size), ("obligations", obligations(program, size))):
            if type(answer.get(key)) is not int or answer[key] != expected:
                raise ValueError(f"Incomplete Lispect {subject} proof")

    workers = min(4, os.cpu_count() or 1, count)
    prefix, *laws = re.split(r"(?m)^(?=\(defthm )", source)
    if count < 4 or workers < 2 or len(laws) != count or any("(defun " in law for law in laws):
        verify(source, count)
    else:
        # Check the complete source before splitting, including cross-batch name collisions.
        checked = run_json(executable, "check", source, subject, **options)
        if type(checked.get("theorems")) is not int or checked["theorems"] != count:
            raise ValueError(f"Incomplete Lispect {subject} proof")
        size = (count + workers - 1) // workers
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = []
            for start in range(0, count, size):
                batch = laws[start : start + size]
                jobs.append(pool.submit(verify, prefix + "".join(batch), len(batch)))
            for job in jobs:
                job.result()
    return obligations(source, count)
