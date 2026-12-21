"""Prepare body and hair through a pinned local Humanoit checkout before inference."""

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np

from astrally.movie.project import sha256

from .gate import DATA, MESHES

REVISION = "7c9c8984a696cb7cc65d9bc0a5bf421b79cc6da4"
MODULES = {
    "character/anatomy.js": "c747c8a0b1fe7deb6bb8689f89940c62f9013b1c175097a175f3f15722de373e",
    "character/morph.js": "4383aaadfcf4c7df8fe7ea5ac46e17c8d1d9574e211a92da6ffd7f83ee80247f",
    "portrait/scalp.js": "19d17635b1c262a8906e7e2665abbf94b3f4a19a93acf49aae5e0396b867ad7b",
    "portrait/surface.js": "ad7e1bb064a5da9b2e243c92dde4ec4d692376465a14ae0b5832c1083ecf43ca",
    "conform/import-axis.js": "ab491965e30cd90e4c17d77ab9419454b133093ffc88a60b008e2c3d334fde89",
    "hair-studio/wig-fit.js": "38fe2d23e8669a45420cfff7deebd522f2e3e0c9c07ae8bf8f67b6b8efbbb7d4",
}


def prepare_humanoit(profile):
    folder = os.environ.get("ASTRALLY_HUMANOIT_HOME")
    if not folder:
        raise ValueError("Set ASTRALLY_HUMANOIT_HOME to the pinned Humanoit checkout")
    root = Path(folder).resolve(strict=True)
    for name, digest in MODULES.items():
        if sha256(root / "src" / name) != digest:
            raise ValueError(f"Humanoit module mismatch: {name}")
    inputs = {"knobs": [0.11, 0.025] if profile == "female-bob" else [0.01, 0.0]}
    for key in MESHES:
        with np.load(DATA / f"{key}.npz", allow_pickle=False) as data:
            inputs[key] = {
                name: base64.b64encode(data[name].tobytes()).decode("ascii")
                for name in ["xyz", "tri"]
            }
    result = subprocess.run(
        ["node", Path(__file__).with_name("humanoit.mjs"), root],
        input=json.dumps(inputs),
        text=True,
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise ValueError(f"Humanoit fit rejected: {result.stderr[:500]}")
    record = json.loads(result.stdout)
    if (
        len(record["radii"]) != 72
        or not all(30 < r < 160 for r in record["radii"])
        or len(record["active"]) != 2
        or min(record["active"]) <= 0
    ):
        raise ValueError("Incomplete Humanoit fit")
    geometry = {}
    record.update(revision=REVISION, knobs=inputs["knobs"], modules=MODULES)
    for name, (_, _, count, _) in MESHES.items():
        raw = base64.b64decode(record.pop(name), validate=True)
        geometry[name] = np.frombuffer(raw, dtype="<f4").reshape(count, 3)
        if not np.isfinite(geometry[name]).all():
            raise ValueError("Invalid Humanoit geometry")
        record[name + "_sha256"] = hashlib.sha256(raw).hexdigest()
    return record, geometry
