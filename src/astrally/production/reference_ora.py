"""Read the flat, normal-blend OpenRaster subset exported by Astrally."""

from __future__ import annotations

import hashlib
import io
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image

from . import opencv_accel, registered_layers

MAX_PIXELS = 24_000_000


def _read(archive, name, limit):
    if archive.getinfo(name).file_size > limit:
        raise ValueError("Oversized OpenRaster member")
    return archive.read(name)


def _image(archive, name):
    data = _read(archive, name, 128 * 1024 * 1024)
    with Image.open(io.BytesIO(data), formats=("PNG",)) as im:
        if (
            im.width * im.height > MAX_PIXELS
            or im.mode not in ("RGB", "RGBA")
            or data[24] != 8
            or getattr(im, "n_frames", 1) != 1
            or im.getexif().get(274, 1) != 1
        ):
            raise ValueError("Expected an upright 8-bit RGB or RGBA OpenRaster layer")
        return im.convert("RGBA"), hashlib.sha256(data).hexdigest()


def _layout(archive):
    files = archive.namelist()
    if len(files) != len(set(files)) or _read(archive, "mimetype", 32) != b"image/openraster":
        raise ValueError("Invalid OpenRaster members")
    xml = _read(archive, "stack.xml", 128 * 1024).decode("utf-8")
    if "<!" in xml:
        raise ValueError("Unsupported OpenRaster declarations")
    root = ET.fromstring(xml)
    size = int(root.attrib["w"]), int(root.attrib["h"])
    if (
        min(size) < 1
        or size[0] * size[1] > MAX_PIXELS
        or root.tag != "image"
        or len(root) != 1
        or root[0].tag != "stack"
        or root[0].attrib
        or not 1 <= len(root[0]) <= registered_layers.MAX_LAYERS
    ):
        raise ValueError("Expected one flat OpenRaster stack")
    items = {}
    for node in reversed(root[0]):
        attrs = node.attrib
        if (
            node.tag != "layer"
            or len(node)
            or set(attrs) - {"src", "name", "x", "y", "composite-op", "opacity", "visibility"}
            or attrs.get("composite-op", "svg:src-over") != "svg:src-over"
            or attrs.get("visibility", "visible") != "visible"
            or float(attrs.get("opacity", "1")) != 1
        ):
            raise ValueError("Unsupported OpenRaster layer settings")
        name = attrs["name"]
        if not name.strip() or name in items:
            raise ValueError("Missing or duplicate OpenRaster layer name")
        items[name] = (attrs["src"], int(attrs.get("x", 0)), int(attrs.get("y", 0)))
    return size, items


def read(path):
    """Yield full-canvas, straight RGBA layers bottom first. Never extract archive paths."""
    try:
        with ZipFile(path) as archive:
            size, items = _layout(archive)
            merged = Image.new("RGBA", size)
            for name, (src, x, y) in items.items():
                tile, pin = _image(archive, src)
                # Parts exported at the edge may have a clear two-pixel gutter.
                if x < 0 or y < 0 or x + tile.width > size[0] or y + tile.height > size[1]:
                    box = Image.fromarray(np.any(np.asarray(tile), axis=2)).getbbox()
                    if box and (
                        box[0] + x < 0
                        or box[1] + y < 0
                        or box[2] + x > size[0]
                        or box[3] + y > size[1]
                    ):
                        raise ValueError("Data outside the OpenRaster canvas")
                layer = Image.new("RGBA", size)
                layer.paste(tile, (x, y))
                merged.alpha_composite(tile, (x, y))
                yield name, pin, (x, y, *tile.size), layer
            preview, _ = _image(archive, "mergedimage.png")
            if (
                preview.size != size
                or opencv_accel.rgba_diff(np.asarray(merged), np.asarray(preview))[0]
            ):
                raise ValueError("Stale OpenRaster composite")
    except (BadZipFile, ET.ParseError, KeyError, RuntimeError, OverflowError) as exc:
        raise ValueError("Invalid OpenRaster input") from exc
