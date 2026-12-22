"""Offline Three.js blocking preview for the same pinned inputs as direct Metal."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import read_json, sha256

from . import shot
from .backends import BASE, Data
from .character import check

# Only embed reviewed runtime bytes. Neither the recipe nor the mesh supplies scripts.
THREE = "0.187.0"
RUNTIME = {
    "build/three.core.js": "613e370f76638fdef83926642bf256dc9615684922de1ce1f63a8583e5d78578",
    "build/three.module.js": "104f56145899722094556490d787aae0617cc2fc3382f31df02d724ea1aee341",
    "LICENSE": "8b378ebe60e2fe500158cb0ac71cb5e8b7d92953c2abcc63a0eb90499653b5bc",
}


def _runtime(root: Path) -> str:
    parts = []
    for name, expected in RUNTIME.items():
        path = root / name
        check(path.is_file(), f"install three@{THREE} or supply --three PATH to its npm package")
        data = path.read_bytes()
        check(hashlib.sha256(data).hexdigest() == expected, f"expected three@{THREE}: {path}")
        parts.append(data)
    core, module, license_text = parts
    module = module.replace(b"from './three.core.js'", b"from 'three/core'")
    imports = {
        name: "data:text/javascript;base64," + base64.b64encode(code).decode()
        for name, code in (("three/core", core), ("three", module))
    }
    return (
        f'<!-- {license_text.decode()} -->\n<script type="importmap">'
        + json.dumps({"imports": imports})
        + "</script>"
    )


def _pane(root: Path) -> str:
    path = root / "dist/tweakpane.min.js"
    check(path.is_file(), "Install tweakpane@4.0.5 or supply --pane PATH to its npm package")
    data = path.read_bytes()
    check(
        hashlib.sha256(data).hexdigest()
        == "0cde7776e6d8a6cd32d128d21e3f203b7e152adc5a5ea8a9b86ff78c0276696c",
        "Expected tweakpane@4.0.5",
    )
    return "data:text/javascript;base64," + base64.b64encode(data).decode()


def export(path: Path, out: Path, three: Path, pane: Path | None = None) -> Data:
    check(out.suffix == ".html", "expected a new .html file")
    check(not out.exists() and not out.is_symlink(), "preview already exists")
    pin = sha256(path)
    recipe = shot.Recipe.model_validate(read_json(path))
    if not isinstance(recipe.source, shot.Ink):
        raise ValueError("Three.js preview requires astrmesh/1")
    paths = recipe.inputs(path.parent)
    poses = shot.pose_paths(recipe, paths)
    unique = list(dict.fromkeys(poses))
    check(sum(p.stat().st_size for p in unique) <= 128 << 20, "128 MiB offline preview limit")
    settings = dict(
        width=recipe.width,
        height=recipe.height,
        fps=recipe.fps,
        yaw=recipe.yaw,
        matrices=[struct.unpack("<16f", shot.camera(recipe, a)) for a in recipe.yaw],
        pivot=recipe.pivot,
        center=recipe.source.center,
        height_units=recipe.source.height_units,
        lighting=recipe.source.lighting.model_dump() if recipe.source.lighting else None,
        poses=[unique.index(p) for p in poses],
        recipe_sha256=pin,
    )
    template = (BASE / "preview.html").read_text(encoding="utf8")
    header, footer = template.split("<!-- poses -->")
    footer = footer.replace("/* pane */", json.dumps(_pane(pane) if pane else None))
    footer = footer.replace("<!-- runtime -->", _runtime(three)).replace(
        "/* settings */", json.dumps(settings, allow_nan=False)
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as folder:
        tmp = Path(folder) / "index.html"
        with tmp.open("wb") as f:
            f.write(header.encode())
            for i, pose in enumerate(unique):
                n, t, data = shot.mesh(pose)
                f.write(f'<script type="application/octet-stream" id="pose{i}">'.encode())
                f.write(base64.b64encode(struct.pack("<II", n, t) + data))
                f.write(b"</script>\n")
            f.write(footer.encode())
        check(sha256(path) == pin and paths == recipe.inputs(path.parent), "preview inputs changed")
        os.link(tmp, out)
    return dict(
        preview=str(out),
        three=THREE,
        recipe_sha256=pin,
        sha256=sha256(out),
        frames=len(poses),
        meshes=len(unique),
        release=False,
    )
