"""Locate matching headers for both installed Lispect wrappers and build trees."""

import os
from pathlib import Path


def runtime_dir(executable):
    if directory := os.getenv("LISPECT_RUNTIME_DIR"):
        return Path(directory).resolve()
    root = Path(executable).resolve().parent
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
