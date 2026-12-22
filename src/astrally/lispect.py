"""Locate matching headers for both installed Lispect wrappers and build trees."""

import os
from pathlib import Path


def runtime_dir(executable):
    if directory := os.getenv("LISPECT_RUNTIME_DIR"):
        return Path(directory).resolve()
    root = Path(executable).resolve().parent
    for base in (root, root.parent.parent):
        folder = base / "compiler"
        if (folder / "lispect.h").is_file():
            return folder
    return None
