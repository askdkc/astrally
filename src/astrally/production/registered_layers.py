"""Native-resolution comparison for registered RGBA layers and their source-over composite."""

from __future__ import annotations

import numpy as np
from PIL import Image

from . import line_detail, opencv_accel, overlay

SCALE = 1_000_000
MAX_LAYERS = 64


def layer(path, size=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected an unlinked PNG layer")
    # Pillow decodes 16-bit RGBA PNGs as RGBA8. Reject them before losing low bits.
    with path.open("rb") as stream:
        if stream.read(25)[24:] != b"\x08":
            raise ValueError(f"{path.name}: expected an 8-bit RGBA PNG layer")
    with Image.open(path, formats=("PNG",)) as src:
        if src.mode != "RGBA" or (size is not None and src.size != size):
            raise ValueError(f"{path.name}: expected a matching RGBA PNG layer")
    return overlay._still(path)


def over(base, image):
    if base is None:
        return image
    if image.size != base.size:
        raise ValueError("Layers must share one canvas")
    return Image.alpha_composite(base, image)


def composite(paths):
    result = None
    for path in paths:
        result = over(result, layer(path, result.size if result else None))
    if result is None:
        raise ValueError("Empty layer stack")
    return result


def _line_check(a, b, box):
    if box is None:
        return {"score": 1.0, "identical": True}
    x, y, right, bottom = box
    if (right - x) * (bottom - y) < a.width * a.height // 8:
        # A 5x5 closing can only alter ink within four pixels of the edit.
        # Its footprint extends four more pixels. In this opaque window, a
        # grayscale range below the ink threshold keeps both stroke masks empty.
        bounds = max(0, x - 8), max(0, y - 8), min(a.width, right + 8), min(a.height, bottom + 8)
        for image in (a, b):
            crop = image.crop(bounds)
            if crop.getchannel("A").getextrema()[0] != 255:
                break
            lo, hi = crop.convert("L").getextrema()
            if hi - lo >= 16:
                break
        else:
            return {"score": 1.0, "unchanged_ink_window": list(bounds)}
    return line_detail.measure_lines(a, b, device="cpu")


def measure(ideal, candidate):
    """Compare unassociated channels first. A matte would hide transparent RGB errors."""
    if candidate.size != ideal.size:
        raise ValueError("Registration requires equal pixel dimensions")
    a, b = (im if im.mode == "RGBA" else im.convert("RGBA") for im in (ideal, candidate))
    pixels = a.width * a.height
    changed, box, backend = opencv_accel.rgba_diff(np.asarray(a), np.asarray(b))
    lines = _line_check(a, b, box)
    return dict(
        backend=backend,
        pixels=pixels,
        changed_pixels=changed,
        difference_box=box,
        same_ppm=(pixels - changed) * SCALE // pixels,
        exact=changed == 0,
        line_ppm=int(lines["score"] * SCALE),
        line_detail=lines,
    )


def claims(row, threshold, exact):
    """Return only closed arithmetic over bounded host observations for Lispect."""
    pixels, changed = row["pixels"], row["changed_pixels"]
    same, line = row["same_ppm"], row["line_ppm"]
    if (
        any(type(v) is not int for v in (pixels, changed, same, line, threshold))
        or type(exact) is not bool
        or type(row["exact"]) is not bool
        or not 0 < pixels <= 25_000_000
        or not 0 <= changed <= pixels
        or not 0 <= min(same, line) <= max(same, line) <= SCALE
        or line != int(row["line_detail"]["score"] * SCALE)
        or not 900000 <= threshold <= SCALE
    ):
        raise ValueError("Invalid registered layer evidence")
    # A large frame can have fewer than one part per million changed.
    # Bracket integer division exactly, never round a near match to 100 percent.
    numerator = f"(* (- {pixels} {changed}) {SCALE})"
    bound = SCALE if exact else threshold
    facts = f"""(and (<= (* {same} {pixels}) {numerator})
                 (< {numerator} (* (+ {same} 1) {pixels}))
                 (= (= {changed} 0) (= {same} {SCALE}))
                 (= (= {changed} 0) (= {int(row["exact"])} 1)))"""
    check = f"(and (>= {line} {threshold}) (>= {same} {bound}))"
    return facts, check
