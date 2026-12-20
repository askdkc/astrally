"""Compile once per process, without loading binaries from the panel directory."""

import ctypes as ct
import os
import shutil
import subprocess
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np


@cache
def library():
    exe = shutil.which(os.environ.get("LISPECT") or "lispect")
    cc = shutil.which("clang") or shutil.which("cc")
    if not exe or not cc:
        raise RuntimeError("Lispect, Z3 and a C compiler are required for --backend lispect")
    source = Path(__file__).resolve().with_name("fiber_damage.lisp")
    env = os.environ.copy()
    runtime = Path(exe).resolve().parents[2] / "compiler"
    if (runtime / "lispect.h").is_file():
        env.setdefault("LISPECT_RUNTIME_DIR", str(runtime))
    include = ["-I", env["LISPECT_RUNTIME_DIR"]] if env.get("LISPECT_RUNTIME_DIR") else []
    with TemporaryDirectory(prefix="astrally-fabric-") as tmp:

        def run(args, data=None):
            result = subprocess.run(
                args, input=data, capture_output=True, cwd=tmp, env=env, timeout=90
            )
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors="replace")[-1500:])
            return result.stdout

        code = run([str(Path(exe).resolve()), "emit-c", "--shared", "--verified", str(source)])
        binary = Path(tmp) / "fabric.so"
        run(
            [
                cc,
                *include,
                "-O3",
                "-ffp-contract=off",
                "-std=c11",
                "-shared",
                "-fPIC",
                "-x",
                "c",
                "-",
                "-o",
                str(binary),
            ],
            code + b"\n" + source.with_suffix(".c").read_bytes(),
        )
        lib = ct.CDLL(str(binary))
    array = np.ctypeslib.ndpointer
    vector = array(np.float64, flags="C_CONTIGUOUS")
    lib.update_damage.argtypes = [ct.c_size_t] + [array(np.int64, flags="C_CONTIGUOUS")] * 4
    lib.project_links.argtypes = [
        ct.c_size_t,
        ct.c_int,
        vector,
        array(np.int32, flags="C_CONTIGUOUS"),
        vector,
        vector,
        vector,
    ]
    lib.project_links.restype = None
    integers = array(np.int64, flags="C_CONTIGUOUS")
    lib.evaluate_edges.argtypes = [
        ct.c_size_t,
        vector,
        array(np.int32, flags="C_CONTIGUOUS"),
        vector,
        vector,
        ct.c_double,
        integers,
        integers,
        integers,
        vector,
        vector,
        ct.c_int,
    ]
    lib.contact_cells.argtypes = [
        ct.c_int,
        ct.c_int,
        integers,
        array(np.bool_, flags="C_CONTIGUOUS"),
    ]
    return lib
