"""Call the verified Lispect decisions used by CLI and MCP workflows."""

import ctypes as ct
from functools import cache
from pathlib import Path

from astrally import lispect

PROGRAM = Path(__file__).with_name("core_rules.lisp")


@cache
def _library():
    if binary := lispect.native_policy(PROGRAM):
        return ct.CDLL(binary)
    from astrally.direct.host_cache import compiled_host

    with compiled_host("core_rules") as binary:
        return ct.CDLL(str(binary))


@cache
def _function(name, arity):
    function = getattr(_library(), "lispect_call_" + name)
    function.argtypes = [ct.c_int64] * arity + [ct.POINTER(ct.c_int64)]
    function.restype = ct.c_int
    return function


def decide(name, *facts):
    if any(
        type(value) not in (int, bool) or not -(1 << 63) <= value < (1 << 63) for value in facts
    ):
        raise ValueError("Expected bounded Lispect facts")
    result = ct.c_int64()
    if _function(name, len(facts))(*facts, ct.byref(result)):
        raise ValueError(f"Lispect rejected facts for {name}")
    return result.value
