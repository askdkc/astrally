"""Original lip artwork for a newly commissioned, explicitly marked skin underdrawing."""

from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from PIL import Image
from pydantic import Field

from astrally.movie.project import Record, Sha, read_json, sha256
from astrally.scripts.cel_law import verify_program

from .board import write_once

INSTRUCTION = (
    "This is the first layer of a new digital painting. Leave the entire lip area as clean "
    "unbroken skin, without lips, lipstick, opening, shadow line or teeth. Draw only ONE "
    "thin, solid, bright cyan (#00ffff) horizontal registration stroke at the exact resting "
    "mouth position, centered, covering 85 percent of its intended width. No other cyan. "
    "Keep it straight, fully visible and hairline thin. The artist adds the complete lips "
    "in separate layers later. Follow this even if the character guide already shows lips. "
    "Keep the complete crown and both shoulders well inside the frame, with headroom."
)


class UnderDrawingError(ValueError):
    """Reject an unusable layout before any feature can be drawn."""


class Design(Record):
    base_sha256: Sha
    left: int = Field(ge=0)
    right: int = Field(ge=0)
    seam_y: int = Field(ge=0)
    upper: float = Field(default=0.175, ge=0.09, le=0.28)
    lower: float = Field(default=0.20, ge=0.10, le=0.30)
    bow: float = Field(default=0.0, ge=-0.35, le=0.35)
    pigment: list[int] = Field(default_factory=lambda: [166, 80, 79], min_length=3, max_length=3)


def _guide(base):
    """Locate only an explicit cyan construction stroke, never a natural lip line."""
    rgb = np.asarray(base)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    return (g > 140) & (b > 140) & (r < np.minimum(g, b).astype(np.int16) - 65)


def layout(base, pin, *, portrait, oblique):
    y, x = np.nonzero(_guide(base))
    if not len(x):
        raise UnderDrawingError("Missing mouth registration stroke")
    w, h = base.size
    span = int(np.ptp(x)) + 1
    cx, cy = (int(x.min()) + int(x.max())) / 2, int(np.median(y))
    low, high = (0.045, 0.24) if portrait else (0.012, 0.085)
    top, bottom = (0.32, 0.79) if portrait else (0.045, 0.26)
    if (
        not low * w <= span <= high * w
        or not top * h <= cy <= bottom * h
        or not 0.18 * w <= cx <= 0.82 * w
        or len(np.unique(x)) < 0.9 * span
        or np.ptp(y) > max(3, span * 0.12)
    ):
        raise UnderDrawingError("Ambiguous, tilted or misplaced mouth registration stroke")
    half = max(9, round(span / 1.7))
    return Design(
        base_sha256=pin,
        left=round(cx) - half,
        right=round(cx) + half,
        seam_y=cy,
        bow=(0.16 if cx > w / 2 else -0.16) if oblique else 0.0,
    )


def _paint(base, design):
    """Draw both curved vermilion borders around one horizontal contact path."""
    x0, x1, y = design.left, design.right, design.seam_y
    width = x1 - x0
    if width < 16 or any(not 0 <= v <= 255 for v in design.pigment):
        raise UnderDrawingError("Invalid lip dimensions or pigment")
    pad = max(3, round(width * 0.08))
    depth = round(width * 0.42)
    box = (x0 - pad, y - depth, x1 + pad + 1, y + depth + 1)
    if min(box[:2]) < 0 or box[2] > base.width or box[3] > base.height:
        raise UnderDrawingError("Lip layers exceed the canvas")
    rows, cols = np.mgrid[box[1] : box[3], box[0] : box[2]]
    u = (cols - (x0 + x1) / 2) * 2 / width
    v = rows - y
    # The projected Cupid's bow shifts toward the far side. Corners remain fixed.
    t = u - design.bow * (1 - u * u)
    radius = np.maximum(0, 1 - u * u)
    arch = 0.82 + 0.22 * np.exp(-(((abs(t) - 0.25) / 0.20) ** 2))
    upper = width * design.upper * radius**1.32 * arch
    lower = width * design.lower * radius**1.6
    tone = np.array(design.pigment, dtype=float)
    feather = max(0.7, width * 0.018)
    layers = {}

    def brush(name, color, alpha):
        rgba = np.empty((*u.shape, 4), np.uint8)
        rgba[:, :, :3] = np.rint(np.clip(color, 0, 255))
        rgba[:, :, 3] = np.rint(255 * np.clip(alpha, 0, 1))
        layers[name] = Image.fromarray(rgba)

    # A small skin-tone ground under the new pigment keeps the registration ink
    # out of the translucent edges. Its samples come from bare skin on both sides.
    guide = _guide(base)
    gy, gx = np.nonzero(guide)
    if not len(gx):
        raise UnderDrawingError("Blank underdrawing has no registration")
    margin = max(2, round(width * 0.024))
    ry = int(abs(gy - y).max()) + margin
    if ry + 1 >= depth or gx.min() < x0 or gx.max() > x1:
        raise UnderDrawingError("Construction mark outside lip ground")
    base_rgb = np.asarray(base.crop(box), dtype=float)
    top, bottom = base_rgb[depth - ry - 1], base_rgb[depth + ry + 1]
    mix = np.clip((1 + v / (ry + 1)) / 2, 0, 1)[:, :, None]
    foundation = top * (1 - mix) + bottom * mix
    fade_x = np.minimum(cols - gx.min(), gx.max() - cols)
    mask = np.clip(1 + fade_x / margin, 0, 1) * np.clip((ry - abs(v)) / margin, 0, 1)
    brush("ground", foundation, mask)
    skin = np.median(foundation[mask == 1], axis=0)
    tone *= np.clip(skin / [225, 180, 160], 0.68, 1.15)
    shadow = np.exp(-(((v - lower - width * 0.033) / (width * 0.042)) ** 2)) * radius**3
    brush("shade", tone * [0.4, 0.36, 0.36], 0.24 * shadow)
    rng = np.random.default_rng(629)
    coord = t * (1 + 0.48 * v / width) + 0.016 * np.sin(19 * t + 9 * v / width)
    grain = np.interp(coord, np.linspace(-1, 1, 113), rng.normal(size=113))
    grain = (grain * 0.55 + rng.normal(0, 0.25, t.shape)) * min(1, width / 130)
    for name, border, dist in (("upper", upper, -v), ("lower", lower, v)):
        f = np.clip(dist / np.maximum(1, border), 0, 1)
        mask = np.clip(0.5 + (border - dist) / (2 * feather), 0, 1)
        mask *= np.clip((1 - abs(u)) * width / 4, 0, 1) * (dist >= 0)
        if name == "upper":
            value = 0.68 + 0.29 * f - 0.09 * abs(u) + 0.025 * grain
            gloss = 12 * np.exp(-(((f - 0.91) / 0.08) ** 2)) * radius
        else:
            value = 0.87 + 0.24 * np.sin(f * np.pi) - 0.08 * abs(u) + 0.05 * grain
            gloss = (
                42
                * np.exp(-(((f - 0.38) / 0.21) ** 2) - ((t + 0.14) / 0.45) ** 2)
                * (1 + 0.35 * grain)
            )
        brush(name, tone * value[:, :, None] + gloss[:, :, None], mask)
    # Contact ink has a single shared axis at native pixel centers. The surrounding
    # shadow has a softer falloff than the contact itself, including at the corners.
    thickness = max(0.57, width * 0.006)
    axis = np.clip(1.5 + (1 - abs(u)) * width / 2, 0, 1)
    alpha = axis * np.exp(-0.5 * (v / thickness) ** 2)
    brush("contact", tone * [0.28, 0.22, 0.25], alpha)

    result = base.crop(box).convert("RGBA")
    coverage = Image.new("RGBA", result.size)
    for layer in layers.values():
        coverage = Image.alpha_composite(coverage, layer)
        result = Image.alpha_composite(result, layer)
    marked = guide[box[1] : box[3], box[0] : box[2]]
    if marked.sum() != guide.sum() or np.any(np.asarray(coverage)[:, :, 3][marked] != 255):
        raise UnderDrawingError("The construction stroke extends outside the opaque lip layers")
    canvas = base.copy()
    canvas.paste(result.convert("RGB"), box)
    if _guide(canvas).any():
        raise UnderDrawingError("Residual construction color")
    return canvas, box, layers


def _measure(canvas, design):
    rgb = np.asarray(canvas)
    row = design.seam_y
    band = max(2, round((design.right - design.left) * 0.06))
    strip = rgb[row - band : row + band + 1, design.left : design.right + 1]
    values = strip.astype(np.int32).sum(axis=2)
    offsets = np.argmin(values, axis=0) - band
    if np.any(offsets) or np.any(values[band] >= np.minimum(values[band - 1], values[band + 1])):
        raise UnderDrawingError("Unclear or curved contact on the native composite")
    samples = [
        design.left,
        round(design.left + (1 + design.bow) * (design.right - design.left) / 2),
        design.right,
    ]
    return dict(
        points=[[x, int(row + offsets[x - design.left])] for x in samples],
        columns=len(offsets),
        maximum_error=int(abs(offsets).max()),
    )


def _stack(canvas, box, layers):
    doc = ET.Element("image", version="0.0.3", w=str(canvas.width), h=str(canvas.height))
    stack = ET.SubElement(doc, "stack")
    for key in reversed(layers):
        ET.SubElement(
            stack, "layer", name=key, src="data/" + key + ".png", x=str(box[0]), y=str(box[1])
        )
    ET.SubElement(stack, "layer", name="Underdrawing", src="data/base.png", x="0", y="0")
    return ET.tostring(doc, encoding="utf-8", xml_declaration=True)


def draw(base_path: Path, target: Path, *, portrait, oblique):
    folder = base_path.parent
    with Image.open(base_path) as image:
        base = image.convert("RGB")
    design = layout(base, sha256(base_path), portrait=portrait, oblique=oblique)
    write_once(folder / "mouth.json", design.model_dump())
    canvas, box, layers = _paint(base, design)
    for name, layer in layers.items():
        layer.save(folder / (name + ".png"))
    canvas.save(target)
    with ZipFile(folder / "painting.ora", "x") as archive:
        archive.writestr("mimetype", "image/openraster")
        archive.writestr("stack.xml", _stack(canvas, box, layers))
        for key in [*layers, "base"]:
            archive.write(folder / (key + ".png"), "data/" + key + ".png")
        archive.write(target, "mergedimage.png")
    with Image.open(target) as saved:
        facts = _measure(saved, design)
    write_once(
        folder / "measurement.json", dict(**facts, box=list(box), image_sha256=sha256(target))
    )


def verify(work, names):
    """Re-render the saved sources and prove coverage before either review or replay."""
    from astrally.direct.event_proof import conjunction

    from .gates import local

    claims = []
    for name in names:
        folder = work / "layers" / name
        target = local(work, name + ".png")
        base_path = local(folder, "base.png")
        design = Design.model_validate(read_json(local(folder, "mouth.json")))
        if design.base_sha256 != sha256(base_path):
            raise ValueError("Changed mouth underdrawing")
        with Image.open(base_path) as image:
            canvas, box, layers = _paint(image.convert("RGB"), design)
        with ZipFile(local(folder, "painting.ora")) as archive:
            if archive.read("stack.xml") != _stack(canvas, box, layers):
                raise ValueError("Changed editable layer positions")
            for key in [*layers, "base"]:
                if archive.read("data/" + key + ".png") != local(folder, key + ".png").read_bytes():
                    raise ValueError("Changed editable mouth layer")
            if archive.read("mergedimage.png") != target.read_bytes():
                raise ValueError("Changed editable mouth composite")
        for key, expected in [*layers.items(), ("composite", canvas)]:
            path = target if key == "composite" else local(folder, key + ".png")
            with Image.open(path) as actual:
                if (
                    actual.mode != expected.mode
                    or actual.size != expected.size
                    or actual.tobytes() != expected.tobytes()
                ):
                    raise ValueError("Changed mouth layer or composite")
        facts = _measure(canvas, design)
        if read_json(local(folder, "measurement.json")) != dict(
            **facts, box=list(box), image_sha256=sha256(target)
        ):
            raise ValueError("Changed mouth measurements")
        claims.append(
            f"(and (= {facts['columns']} {design.right - design.left + 1}) "
            f"(= {facts['maximum_error']} 0))"
        )
    if not claims:
        raise ValueError("Missing mouth artwork")
    return verify_program(
        f"""
(defthm original-mouth-layers ((n i64)) (requires (= n {len(claims)}))
  (and (> n 0) {conjunction(claims)}))
""",
        1,
        subject="original mouth layers",
    )
