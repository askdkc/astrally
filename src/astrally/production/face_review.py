"""Offline inspection of a completed face replay. Never consumed as a receipt."""

import base64
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256

from .face_edges import ANGLES, LINES, PARTS, _edge_samples, _file, _image, unpack


def _png(payload):
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


def _layer(reference, capture, part, scale, metric):
    samples = _edge_samples(reference, capture, part in LINES, scale)
    if samples is None:
        if metric is not None:
            raise ValueError("Missing measured review edges")
        return None
    box, a, b, ar, br = samples
    missing, extra = a & ~ar, b & ~br
    sizes = int(a.sum()), int(b.sum())
    if (
        metric is None
        or sizes != (metric["ref"], metric["cg"])
        or int(ar.sum()) / max(1, sizes[0]) != metric["recall"]
        or int(br.sum()) / max(1, sizes[1]) != metric["precision"]
    ):
        raise ValueError("Review edge counts differ from measurement")
    # Do not conflate coincident edges from different parts, or misses with
    # small offsets that were within the native tolerance.
    flags = np.zeros(a.shape, dtype=np.uint8)
    flags[ar | br] = 1
    flags[missing] = 2
    flags[extra] = 3
    overlay = Image.fromarray(flags)
    overlay.putpalette([0, 0, 0, 175, 255, 208, 255, 107, 54, 0, 207, 255])
    stream = io.BytesIO()
    overlay.save(stream, format="PNG", bits=2, transparency=bytes([0, 160, 255, 255]))
    return dict(
        x=int(box[1].start),
        y=int(box[0].start),
        width=a.shape[1],
        height=a.shape[0],
        missing=int(missing.sum()),
        extra=int(extra.sum()),
        image=_png(stream.getvalue()),
    )


def _view(root, row, scores):
    ref, cg = (unpack(_image(root, row[k], True)) for k in ("reference_parts", "capture_parts"))
    scale = row["camera"]["samples_per_pixel"]
    layers = {part: _layer(ref[part], cg[part], part, scale, scores[part]) for part in PARTS}
    images = {}
    for name in ("reference", "capture"):
        pin = row[name]
        payload = _file(root, pin).read_bytes()
        if hashlib.sha256(payload).hexdigest() != pin["sha256"]:
            raise ValueError("Changed review image")
        images[name] = _png(payload)
    return dict(
        **images,
        layers=layers,
        scores=scores,
        scale=scale,
        origin=row["origin"],
        reviewed=row["reviewed"],
        hidden=row.get("hidden", {}),
    )


def write_review(path, report, output):
    path = Path(path).absolute()
    if not report["provenance_verified"] or sha256(path) != report["manifest_sha256"]:
        raise ValueError("Review needs an unchanged replayed manifest")
    record = read_json(path)
    views = {d: _view(path.parent, record["views"][d], report["views"][d]) for d in ANGLES}
    if sha256(path) != report["manifest_sha256"]:
        raise ValueError("Changed manifest during review")
    data = dict(
        actor=record["actor"],
        views=views,
        source=report["source_sha256"],
        manifest=report["manifest_sha256"],
        diagnostic=report["diagnostic_only"],
        failures=report["failures"],
        passed=report["passed"],
        threshold=report["threshold"],
        radius=report["tolerance_px"],
    )
    template = Path(__file__).with_name("face_review.html").read_text(encoding="utf-8")
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    with output.open("x", encoding="utf-8") as file:
        file.write(template.replace("__FACE_REVIEW__", payload))
