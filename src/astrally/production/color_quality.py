"""Shared advisory color checks for CG and cel production. No image writes."""

from __future__ import annotations

import ctypes as ct
import math
from functools import cache
from pathlib import Path
from subprocess import TimeoutExpired


def recommendations() -> dict[str, str]:
    return {
        "guide": "color-quality",
        "cli": "astrally docs color-quality",
        "palette": "Sheet 06: keep approved colors. Compare OKLCH base, shadows, highlights "
        "and ink by scene instead of mixing fixed amounts of black and white.",
        "surface": "Review true black/white dielectric albedo against references. Keep data "
        "maps Non-Color. Protect intentional ink, mattes and emission.",
        "lighting": "Check neutral vs motivated light, source size and bounce separately. "
        "Composite light in scene-linear EXR. Compare AgX for realistic CG.",
        "delivery": "Lock exposure and view for lighting A/B. Verify alpha, tone mapping, "
        "thin lines and gradients on decoded output. Counts alone cannot approve art.",
    }


def swatch(value: str) -> dict:
    """Convert an sRGB code to D65 OKLCH via the linear-sRGB Oklab matrices."""
    from astrally.surface.catalog import srgb_linear

    r, g, b = srgb_linear(value)
    long_root = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    medium_root = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    short_root = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    lightness = 0.2104542553 * long_root + 0.7936177850 * medium_root - 0.0040720468 * short_root
    a = 1.9779984951 * long_root - 2.4285922050 * medium_root + 0.4505937099 * short_root
    b_axis = 0.0259040371 * long_root + 0.7827717662 * medium_root - 0.8086757660 * short_root
    neutral = r == g == b
    return {
        "srgb": value.upper(),
        "linear_srgb": [r, g, b],
        "oklch": {
            "L": round(lightness, 7),
            "C": 0.0 if neutral else round(math.hypot(a, b_axis), 7),
            "h": None if neutral else math.degrees(math.atan2(b_axis, a)) % 360,
        },
    }


@cache
def _library():
    from astrally.direct.host_cache import compiled_host

    try:
        with compiled_host("color_scan") as binary:
            lib = ct.CDLL(str(binary))
        lib.color_counts.argtypes = [ct.c_size_t, ct.c_char_p, ct.POINTER(ct.c_uint64)]
        lib.color_counts.restype = ct.c_int
        return lib
    except (AttributeError, OSError, RuntimeError, TimeoutExpired):
        return None


def _numpy_counts(rgba: bytes) -> tuple[int, ...]:
    import numpy as np

    r, g, b, a = np.frombuffer(rgba, np.uint8).reshape(-1, 4).T
    visible = a != 0
    return tuple(
        int(x)
        for x in (
            np.count_nonzero(visible),
            np.count_nonzero(visible & ((r | g | b) == 0)),
            np.count_nonzero(visible & ((r & g & b) == 255)),
            np.count_nonzero(visible & ((r == 255) | (g == 255) | (b == 255))),
        )
    )


@cache
def _metal():
    from astrally.direct.host_cache import compiled_host

    with compiled_host("color_metal") as binary:
        fn = ct.CDLL(str(binary)).color_metal
    fn.argtypes = [ct.c_size_t, ct.c_void_p, ct.POINTER(ct.c_uint64)]
    fn.restype = ct.c_int
    return fn


def _gpu_counts(n, pointer):
    result = (ct.c_uint64 * 4)()
    if _metal()(n, pointer, result):
        raise RuntimeError("Lispect Metal color scan failed")
    return "lispect-metal", tuple(result)


def counts(rgba: bytes, *, device="cpu") -> tuple[str, tuple[int, ...]]:
    if not isinstance(rgba, bytes) or len(rgba) % 4:
        raise ValueError("Expected packed RGBA8 bytes")
    if device == "metal":
        if not 0 < len(rgba) // 4 <= 4096 * 2160:
            raise ValueError("Metal color checks require 1 to 8,847,360 pixels")
        return _gpu_counts(len(rgba) // 4, rgba)
    if device != "cpu":
        raise ValueError("Expected cpu or metal")
    lib = _library()
    if lib is None:
        return "numpy", _numpy_counts(rgba)
    result = (ct.c_uint64 * 4)()
    if lib.color_counts(len(rgba) // 4, rgba, result):
        raise RuntimeError("Lispect color scan failed")
    return "lispect", tuple(result)


def _scan_png(path, device, decoded=None):
    """Keep the same PNG admission checks when reusing a compositing decode."""
    from PIL import Image

    with path.open("rb") as stream:
        header = stream.read(26)
        if (
            header[:8] != b"\x89PNG\r\n\x1a\n"
            or header[12:16] != b"IHDR"
            or header[24:26] not in (b"\x08\x02", b"\x08\x06")
        ):
            raise ValueError("Expected a single RGB8 or RGBA8 PNG")
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        if not 0 < width * height <= 4096 * 2160:
            raise ValueError("Use a PNG up to 8,847,360 pixels")
        stream.seek(0)
        with Image.open(stream, formats=["PNG"]) as image:
            if image.size != (width, height) or image.is_animated:
                raise ValueError("Use a single still PNG")
            if decoded is None or "transparency" in image.info:
                return width, height, counts(image.convert("RGBA").tobytes(), device=device)
            import cv2
            import numpy as np

            if decoded.shape != (height, width, len(image.getbands())) or decoded.dtype != np.uint8:
                raise ValueError("Color scan and source PNG disagree")
            # The counters are symmetric in R,G,B. Alpha must remain the last byte.
            pixels = (
                cv2.cvtColor(decoded, cv2.COLOR_BGR2BGRA)
                if image.mode == "RGB"
                else np.ascontiguousarray(decoded)
            )
            if device == "metal":
                return width, height, _gpu_counts(width * height, pixels.ctypes.data)
            return width, height, counts(pixels.tobytes(), device=device)


def frame_counts(width, height, measurements):
    backend, (visible, black, white, ceiling) = measurements
    return dict(
        width=width,
        height=height,
        backend=backend,
        visible=visible,
        true_black=black,
        true_white=white,
        any_255=ceiling,
        any_255_fraction=ceiling / visible if visible else None,
    )


def inspect_png(path: Path, *, device="cpu", decoded=None) -> dict:
    """Count stored display codes. Reject implicit 16 to 8 bit conversion."""
    return frame_counts(*_scan_png(path, device, decoded))


def report(frame: Path | None = None, swatches: list[str] | None = None, *, device="cpu") -> dict:
    result = {
        "version": "astrally.color-quality/1",
        "recommendations": recommendations(),
        "human_approval": "pending",
    }
    if swatches is not None:
        if not 1 <= len(swatches) <= 64:
            raise ValueError("Use 1 to 64 sRGB swatches")
        result["swatches"] = [swatch(value) for value in swatches]
    if frame is not None:
        result["frame"] = inspect_png(frame, device=device)
    return result
