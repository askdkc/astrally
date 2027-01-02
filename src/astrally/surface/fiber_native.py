"""Load the bundled, verified fabric bridge."""

import ctypes as ct
from functools import cache

import numpy as np

from astrally.direct.host_cache import compiled_host


@cache
def library():
    with compiled_host("fiber_damage") as binary:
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
