"""Local macOS worker boundary for registered jobs. Never retry without the profile."""

import json
import subprocess
import sys
from pathlib import Path

PROFILE = """
(version 1)
(deny default)
(import "dyld-support.sb")
(allow sysctl-read)
(allow signal (target self))
(allow file-read-metadata)
(allow file-read* file-map-executable
    (subpath "/System/Library") (subpath "/usr/lib") (subpath "/usr/share")
    (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
    (literal (param "EXECUTABLE"))
    (subpath (param "RUNTIME")) (subpath (param "LIBRARY")))
(allow file-read* (literal (param "PROGRAM")) (literal (param "VENV"))
    (subpath (param "TRIAL")))
(allow process-exec (literal (param "EXECUTABLE")))
"""


def isolated_run(program, folder, packet, *, writable):
    if sys.platform != "darwin":
        raise ValueError("Registered local jobs require macOS worker isolation")
    folder = folder.resolve(strict=True)
    program = program.resolve(strict=True)
    with program.open("rb") as f:
        first = f.readline(512)
    if first.startswith(b"#!"):
        if b"python" not in first.lower():
            raise ValueError("Only Python or native adapters are allowed in isolated jobs")
        # Use the host interpreter, never an interpreter selected by the worker.
        executable = Path(sys.executable).resolve(strict=True)
        argv = [sys.executable, "-I", "-B", str(program)]
    else:
        executable = program
        argv = [str(program)]
    params = dict(
        TRIAL=folder,
        PROGRAM=program,
        EXECUTABLE=executable,
        RUNTIME=Path(sys.base_prefix).resolve() / "lib",
        LIBRARY=Path(sys.prefix).resolve() / "lib",
        VENV=Path(sys.prefix).resolve() / "pyvenv.cfg",
    )
    profile = PROFILE
    if writable:
        work = folder / "work"
        if not work.is_dir() or work.is_symlink():
            raise ValueError("Expected an isolated output directory")
        params["WORK"] = work
        profile += '(allow file-write* (subpath (param "WORK")))\n'
    definitions = [arg for k, v in params.items() for arg in ("-D", f"{k}={v}")]
    result = subprocess.run(
        ["/usr/bin/sandbox-exec", *definitions, "-p", profile, *argv],
        cwd=folder,
        env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
        text=True,
        input=json.dumps(packet, ensure_ascii=False, allow_nan=False),
        capture_output=True,
        timeout=3600,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"Isolated worker failed ({result.returncode}): {result.stderr[-800:]}")
    return result.stdout
