"""Optional strict numeric checks on large, already-decoded world meshes."""

import ctypes as ct
import sys
import sysconfig
from functools import cache
from subprocess import TimeoutExpired

from .host_cache import compiled_host


@cache
def library():
    if sys.implementation.name != "cpython" or sysconfig.get_config_var("Py_GIL_DISABLED"):
        return None
    try:
        with compiled_host("mesh_check") as binary:
            scan = ct.PyDLL(str(binary)).mesh_rows
        scan.argtypes = [ct.py_object, ct.c_int, ct.c_int]
        scan.restype = ct.c_int
        return scan
    except (OSError, AttributeError, RuntimeError, TimeoutExpired):
        return None


def accepted(data):
    vertices, faces = data["vertices"], data["faces"]
    if (
        not isinstance(vertices, list)
        or not 1024 <= len(vertices) <= 100000
        or not isinstance(faces, list)
        or not 1 <= len(faces) <= 150000
        or ("optics_rgba" in data and "colors_srgb" not in data)
        or ("corner_uv" in data and "uv" in data)
        or (scan := library()) is None
    ):
        return False
    n = len(vertices)
    corners = scan(faces, 0, n)
    if corners < 0 or scan(vertices, 3, 0) < 0:
        return False
    for key, width, limit, size in (
        ("colors_srgb", 3, 256, n),
        ("optics_rgba", 4, 256, n),
        ("uv", 2, 0, n),
        ("corner_uv", 2, 0, corners),
    ):
        if key in data:
            rows = data[key]
            if not isinstance(rows, list) or len(rows) != size or scan(rows, width, limit) < 0:
                return False
    return True
