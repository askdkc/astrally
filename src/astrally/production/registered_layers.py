"""Native-resolution comparison for registered RGBA layers and their source-over composite."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageChops

from . import line_detail, opencv_accel, overlay

SCALE = 1_000_000
MAX_LAYERS = 64
_FRACTIONAL = [0, *([255] * 254), 0]
_MATTES = ("black", "white")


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


def _antialias_deltas(a, b, box):
    deltas = dict.fromkeys(_MATTES, 0)
    if box is None:
        return deltas
    x, top, right, bottom = box
    for y in range(top, bottom, 256):
        bounds = x, y, right, min(y + 256, bottom)
        pair = [image.crop(bounds) for image in (a, b)]
        alpha = [image.getchannel("A").point(_FRACTIONAL) for image in pair]
        fractional = ImageChops.lighter(*alpha)
        if fractional.getbbox() is None:
            continue
        for color in _MATTES:
            matte = Image.new("RGBA", pair[0].size, color)
            diff = ImageChops.difference(*(Image.alpha_composite(matte, image) for image in pair))
            red, green, blue, _ = diff.split()
            largest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
            _, peak = ImageChops.darker(largest, fractional).getextrema()
            deltas[color] = max(deltas[color], peak)
    return deltas


def measure(ideal, candidate):
    """Compare unassociated channels first. A matte would hide transparent RGB errors."""
    if candidate.size != ideal.size:
        raise ValueError("Registration requires equal pixel dimensions")
    a, b = (im if im.mode == "RGBA" else im.convert("RGBA") for im in (ideal, candidate))
    pixels = a.width * a.height
    changed, box, backend = opencv_accel.rgba_diff(np.asarray(a), np.asarray(b))
    lines = _line_check(a, b, box)
    antialias = _antialias_deltas(a, b, box)
    antialias_ppm = (255 - max(antialias.values())) * SCALE // 255
    return dict(
        backend=backend,
        pixels=pixels,
        changed_pixels=changed,
        difference_box=box,
        same_ppm=(pixels - changed) * SCALE // pixels,
        exact=changed == 0,
        line_ppm=min(int(lines["score"] * SCALE), antialias_ppm),
        line_detail=lines,
        antialias_max_rgb_delta=antialias,
    )


def claims(row, threshold, exact):
    """Return only closed arithmetic over bounded host observations for Lispect."""
    pixels, changed = row["pixels"], row["changed_pixels"]
    same, line = row["same_ppm"], row["line_ppm"]
    stroke = int(row["line_detail"]["score"] * SCALE)
    antialias = row.get("antialias_max_rgb_delta")
    if (
        any(type(v) is not int for v in (pixels, changed, same, line, threshold))
        or type(exact) is not bool
        or type(row["exact"]) is not bool
        or not 0 < pixels <= 25_000_000
        or not 0 <= changed <= pixels
        or not 0 <= min(same, line) <= max(same, line) <= SCALE
        or not 0 <= stroke <= SCALE
        or not isinstance(antialias, dict)
        or antialias.keys() != set(_MATTES)
        or any(type(v) is not int or not 0 <= v <= 255 for v in antialias.values())
        or not 900000 <= threshold <= SCALE
    ):
        raise ValueError("Invalid registered layer evidence")
    # A large frame can have fewer than one part per million changed.
    # Bracket integer division exactly, never round a near match to 100 percent.
    numerator = f"(* (- {pixels} {changed}) {SCALE})"
    bound = SCALE if exact else threshold
    # All three line components share denominator 255. The weakest determines the floor.
    line_numerators = [f"(* {stroke} 255)"]
    line_numerators.extend(f"(* (- 255 {antialias[color]}) {SCALE})" for color in _MATTES)
    line_lower = " ".join(f"(<= (* {line} 255) {value})" for value in line_numerators)
    line_upper = " ".join(f"(< {value} (* (+ {line} 1) 255))" for value in line_numerators)
    facts = f"""(and (<= (* {same} {pixels}) {numerator})
                 (< {numerator} (* (+ {same} 1) {pixels}))
                 (= (= {changed} 0) (= {same} {SCALE}))
                 (= (= {changed} 0) (= {int(row["exact"])} 1))
                 {line_lower} (or {line_upper}))"""
    check = f"(and (>= {line} {threshold}) (>= {same} {bound}))"
    return facts, check
