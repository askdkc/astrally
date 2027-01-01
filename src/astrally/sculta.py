"""Local Sculta modeling. Only Sculta-Pipe source goes to the geometry engine."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import fingerprint, sha256


def executable() -> str | None:
    override = os.getenv("ASTRALLY_SCULTA")
    if override:
        program = shutil.which(os.path.expanduser(override))
        if not program:
            raise ValueError(f"ASTRALLY_SCULTA is not executable: {override}")
        return program
    return shutil.which("sculta") or shutil.which(str(Path.home() / ".local/bin/sculta"))


def select(source: bytes) -> str | None:
    from . import sculta_boxes

    if (
        not os.getenv("ASTRALLY_SCULTA")
        and sculta_boxes.parse(source)
        and sculta_boxes.executable()
    ):
        return sculta_boxes.ENGINE
    return executable()


def engine_digest(program: str) -> str:
    from . import sculta_boxes

    if program == sculta_boxes.ENGINE:
        binary = sculta_boxes.executable()
        if not binary:
            raise ValueError("The bundled Lispect box engine is unavailable")
        sources = (Path(binary), sculta_boxes.PROGRAM, Path(sculta_boxes.__file__))
        return fingerprint([sha256(path) for path in sources])
    return sha256(Path(program))


def evaluate(program: str, source: bytes, output: Path, timeout: int = 120) -> dict:
    """Use an isolated directory and a fixed filename (Sculta splits commas in --out)."""
    from . import sculta_boxes

    if program == sculta_boxes.ENGINE:
        return sculta_boxes.evaluate(source, output, timeout)
    with TemporaryDirectory() as work:
        name = "scene" + output.suffix
        try:
            proc = subprocess.run(
                [
                    str(Path(program).resolve()),
                    "eval",
                    "--strict",
                    "--scene",
                    "--no-fs",
                    "--json",
                    "--out",
                    name,
                ],
                input=source,
                capture_output=True,
                cwd=work,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"Sculta timed out after {timeout}s") from exc
        if proc.returncode:
            detail = (proc.stdout or proc.stderr).decode(errors="replace")[-2000:]
            raise ValueError(f"Sculta rejected the model: {detail}")
        report = json.loads(proc.stdout)
        artifact = Path(work) / name
        if report.get("ok") is not True or not artifact.is_file() or not artifact.stat().st_size:
            raise ValueError("Sculta returned no verified geometry")
        shutil.copyfile(artifact, output)
        return report


@lru_cache(maxsize=4)
def _primitive(program: str, version: tuple[int, int], kind: str) -> dict:
    # Keep welded quads for editable bevels. Blender uses a two-unit box and
    # a unit-radius 32 x 16 UV sphere. Only fixed source strings go here.
    code = {"box": b"body=box(2,2,2)", "sphere": b"body=sphere(1,segs=32,rings=16)"}
    with TemporaryDirectory() as folder:
        obj = Path(folder) / "primitive.obj"
        evaluate(program, code[kind], obj)
        vertices, faces = [], []
        for line in obj.read_text().splitlines():
            if line.startswith("v "):
                vertices.append([float(x) for x in line.split()[1:]])
            elif line.startswith("f "):
                faces.append([int(x) - 1 for x in line.split()[1:]])
        if not vertices or not faces:
            raise ValueError("empty Sculta primitive")
        return dict(vertices=vertices, faces=faces)


def primitive(kind: str) -> dict | None:
    from . import sculta_boxes

    if kind == "box" and not os.getenv("ASTRALLY_SCULTA") and (binary := sculta_boxes.executable()):
        vertices, faces = sculta_boxes._box(binary, (2_000_000,)*3, 120)
        return dict(vertices=vertices.tolist(), faces=faces.tolist())
    program = executable()
    if program is None:
        return None
    stat = Path(program).stat()
    return _primitive(program, (stat.st_mtime_ns, stat.st_size), kind)
