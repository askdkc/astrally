"""Optional native polygon construction and validation on CPython lists."""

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
            lib = ct.PyDLL(str(binary))
        obj, integer = ct.py_object, ct.c_int
        lib.mesh_rows.argtypes = [obj, integer, integer]
        lib.mesh_fans.argtypes = [obj, integer, obj]
        lib.mesh_loft.argtypes = [obj, obj, obj]
        lib.mesh_band.argtypes = [obj, integer, integer, integer]
        return lib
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
        or (lib := library()) is None
    ):
        return False
    scan = lib.mesh_rows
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


def triangulate(faces, limit):
    if (
        not isinstance(faces, (list, tuple))
        or len(faces) < 128
        or not 3 <= limit <= 2**31 - 1
        or (lib := library()) is None
    ):
        return None
    rows = []
    return rows if lib.mesh_fans(faces, limit, rows) == 1 else None


def loft(vertices, faces, rings):
    return (
        len(vertices) >= 128
        and (lib := library()) is not None
        and lib.mesh_loft(vertices, faces, rings) == 1
    )


def band(faces, first, last, n):
    return (
        32 <= n <= 1000000
        and 0 <= min(first, last) <= max(first, last) <= 2**31 - 1 - n
        and (lib := library()) is not None
        and lib.mesh_band(faces, first, last, n) == 1
    )
