"""Read-only reference-score diagnostics for a sequence of registered stills."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
from html import escape
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

from astrally.movie.project import fingerprint, sha256

from . import fit, overlay, reference_ora, reference_score, registered_layers

MINIMUM = reference_score.MINIMUM


def _preview(image):
    image.thumbnail((800, 800))
    image.info.clear()
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def _images(reference, ideal, candidate, report):
    colors = np.zeros((reference.count, 3), dtype=np.uint8)
    for row in report["regions"]:
        score = min(row["shape"], row["color"])
        colors[row["id"]] = (25, 142, 101) if score >= 95 else (200, int(score), 45)
    difference = ImageChops.difference(ideal, candidate)
    rgba = [difference.getchannel(i) for i in range(4)]
    delta = ImageChops.lighter(ImageChops.lighter(*rgba[:2]), ImageChops.lighter(*rgba[2:]))
    return [
        _preview(ideal.copy()),
        _preview(candidate.copy()),
        _preview(Image.fromarray(colors[reference.labels])),
        _preview(delta),
    ]


def _layer_images(a, b, box):
    # A one-pixel error can disappear in a thumbnail. Crop around the full
    # changed area, and mark every changed pixel even if its magnitude is one.
    x, y, right, bottom = box
    crop = max(0, x - 12), max(0, y - 12), min(a.width, right + 12), min(a.height, bottom + 12)
    a, b = a.crop(crop), b.crop(crop)
    mask, _ = fit._difference(a, b)
    return [_preview(image) for image in (a, b, fit.half_overlay(a, b), mask)]


def _html(results, images):
    yield """<!doctype html><meta charset="utf-8"><title>Astrally · Reference score</title>
<style>
body{font:16px system-ui;margin:3vw;background:#f5f5f2;color:#232721}
section{display:grid;grid-template-columns:repeat(4,1fr);gap:1vw}
img{width:100%;display:block;margin-top:.5em}
.map{position:relative}.map a{position:absolute;transform:translate(-50%,-50%);
color:white;background:#16222b;border:1px solid white;border-radius:50%;
width:1.7em;line-height:1.7;text-align:center;font:600 clamp(9px,1vw,16px)/1.7 system-ui;
text-decoration:none}.map a:hover,.map a:focus{background:#144ecc;z-index:1}
tr:target{background:#f9e294}table{border-collapse:collapse;width:100%}
td,th{text-align:right;padding:.45em;border-bottom:1px solid #ccc}
td:first-child,th:first-child{text-align:left} .miss{color:#ad341e;font-weight:bold}
@media(max-width:750px){section{grid-template-columns:repeat(2,1fr)}table{font-size:12px}}
</style><h1>Reference score</h1>
<p>Green regions reach 95 in both measures. Red regions need work.
Select a number to see its measurements.
Fringe deltas are the largest RGB channel differences on black and white at
partially transparent pixels.
Offsets in pixels are positive to the right and down. Technical comparison only.</p>"""
    for row, (pictures, details) in zip(results["rounds"], images, strict=True):
        verdict = "Pass" if row["passed"] else "Revise"
        yield f"<h2>#{row['round']} · {escape(row['file'])} · {verdict}</h2>"
        yield (
            f"<p>Regional average {row['overall']:.2f} / 100 · "
            f"Lowest score {row['score_ppm'] / 10000:.4f} · "
            f"{'Exact RGBA required' if row['exact_required'] else '95% threshold'} · "
            f"{row['registration']['backend']}</p>"
        )
        yield """<table><tr><th>Layer</th><th>Line score</th><th>Fringe ΔRGB (black / white)</th>
<th>RGBA identical</th>
<th>Pixels changed</th><th>Difference bounds</th></tr>"""
        for layer in [*row.get("layers", []), row["registration"]]:
            name = escape(layer.get("name", "Composite" if "layers" in row else "Image"))
            style = ' class="miss"' if not layer["exact"] else ""
            fringe = layer["antialias_max_rgb_delta"]
            yield (
                f"<tr><td>{name}</td><td>{layer['line_ppm'] / 10000:.4f}</td>"
                f"<td>{fringe['black']} / {fringe['white']}</td>"
                f"<td{style}>{layer['same_ppm'] / 10000:.4f}%</td>"
                f"<td>{layer['changed_pixels']:,}</td>"
                f"<td>{layer['difference_box'] or '–'}</td></tr>"
            )
        yield "</table>"
        for layer_name, previews in details.items():
            yield f"<details><summary>Inspect {escape(layer_name)} · changes</summary><section>"
            for label, png in zip(
                ("Ideal", "Candidate", "50% overlay", "Changed pixels"), previews, strict=True
            ):
                yield f'<div>{label}<img alt="{label}" src="data:image/png;base64,{png}"></div>'
            yield "</section></details>"
        yield "<section>"
        for name, data in zip(
            ("Ideal", "Candidate", "Regional scores", "RGBA difference"), pictures, strict=True
        ):
            yield f'<div>{name}<div class="map">'
            yield f'<img alt="{name}" src="data:image/png;base64,{data}">'
            if name == "Regional scores":
                width, height = results["size"]
                for part in row["regions"]:
                    x, y = part["spot"]
                    label = part["id"] + 1
                    title = escape(part["name"])
                    yield (
                        f'<a href="#r{row["round"]}-{label}" title="{title}" '
                        f'style="left:{100 * x / width:.3f}%;'
                        f'top:{100 * y / height:.3f}%">{label}</a>'
                    )
            yield "</div></div>"
        yield """</section><table><tr><th>Region</th><th>Shape</th><th>Color</th>
<th>Left</th><th>Right</th><th>Top</th><th>Bottom</th></tr>"""
        for region in sorted(row["regions"], key=lambda r: min(r["shape"], r["color"])):
            label = region["id"] + 1
            yield f'<tr id="r{row["round"]}-{label}"><td>{label} · {escape(region["name"])}</td>'
            for field in ("shape", "color", "left", "right", "top", "bottom"):
                v = region[field]
                style = ' class="miss"' if field in ("shape", "color") and v < 95 else ""
                yield "<td>–</td>" if v is None else f"<td{style}>{v:.2f}</td>"
            yield "</tr>"
        yield "</table>"


def _inventory(path):
    if path.is_symlink():
        raise ValueError("Linked input")
    if path.is_file():
        return sha256(path)
    if not path.is_dir():
        raise ValueError(f"Missing input: {path}")
    files = sorted(path.iterdir())
    if not 1 <= len(files) <= registered_layers.MAX_LAYERS or any(
        f.is_symlink() or not f.is_file() or f.suffix.lower() != ".png" for f in files
    ):
        raise ValueError("Expected a directory of 1–64 unlinked PNG layers")
    return {f.name: sha256(f) for f in files}


def _layers(path, pin):
    if isinstance(pin, dict):
        for name, digest in pin.items():
            im = registered_layers.layer(path / name)
            yield name, digest, (0, 0, *im.size), im
    else:
        yield from reference_ora.read(path)


def _stack(ideal, take, pins, details):
    layers = []
    base = composite = None
    targets = _layers(ideal, pins[ideal])
    candidates = _layers(take, pins[take])
    for (name, pin, placement, a), (key, digest, other, b) in zip(targets, candidates, strict=True):
        if name != key or placement != other or a.size != b.size:
            raise ValueError("Changed layer order, name, position or RGBA PNG layer dimensions")
        measurement = registered_layers.measure(a, b)
        if details is not None and measurement["changed_pixels"]:
            details[name] = _layer_images(a, b, measurement["difference_box"])
        layers.append(
            dict(name=name, reference=pin, sha256=digest, placement=list(placement), **measurement)
        )
        base = registered_layers.over(base, a)
        composite = registered_layers.over(composite, b)
    return base, composite, layers


def diagnose(ideal_path, candidates, *, html=False, exact=False):
    if not 1 <= len(candidates) <= reference_score.ROUNDS:
        raise ValueError("Supply one to ten ordered revisions")
    pins = {path: _inventory(path) for path in [ideal_path, *candidates]}
    stack = isinstance(pins[ideal_path], dict)
    for path in candidates:
        if stack != isinstance(pins[path], dict) or (
            stack and pins[path].keys() != pins[ideal_path].keys()
        ):
            raise ValueError("Each revision must supply exactly the same layer names")
    ora = not stack and ideal_path.suffix.lower() == ".ora"
    if not stack and any((p.suffix.lower() == ".ora") != ora for p in candidates):
        raise ValueError("Compare OpenRaster sources with other OpenRaster sources")
    if not (stack or ora):
        ideal = overlay._still(ideal_path)
        reference = reference_score.prepare(ideal)
    rounds, images = [], []
    for i, path in enumerate(candidates, 1):
        details = {}
        if stack or ora:
            ideal, image, layers = _stack(ideal_path, path, pins, details if html else None)
            reference = reference_score.prepare(ideal)
        else:
            image = overlay._still(path)
        if image.size != ideal.size:
            raise ValueError("Registration requires equal pixel dimensions")
        report = reference.compare(reference_score._pixels(image)[0])
        report["registration"] = registered_layers.measure(ideal, image)
        if stack or ora:
            report["layers"] = layers
        reference_score.grade(
            report,
            MINIMUM,
            exact=exact,
            layer_order=[r["name"] for r in layers] if stack or ora else (),
        )
        rounds.append(
            dict(
                round=i,
                file=path.name,
                sha256=fingerprint(pins[path]) if stack else pins[path],
                **report,
            )
        )
        if html:
            images.append((_images(reference, ideal, image, report), details))
    if any(_inventory(path) != pin for path, pin in pins.items()):
        raise ValueError("Input changed during comparison")
    best = max(rounds, key=lambda row: (row["passed"], row["score_ppm"], row["overall"]))
    return dict(
        version="astrally.reference-score/2",
        reference=fingerprint(pins[ideal_path]) if stack else pins[ideal_path],
        size=list(ideal.size),
        threshold=MINIMUM,
        rounds=rounds,
        strongest_round=best["round"],
        art_approved=False,
    ), images


def command(args):
    try:
        report, images = diagnose(args.ideal, args.candidates, html=args.html, exact=args.exact)
        if args.html:
            print("\n".join(_html(report, images)))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if report["rounds"][-1]["passed"] else 1
    except (ValueError, OSError, subprocess.SubprocessError, Image.DecompressionBombError) as exc:
        print(f"reference-score: {exc}", file=sys.stderr)
        return 2


def register(commands):
    parser = commands.add_parser("reference-score", help="Compare registered stills with one ideal")
    parser.add_argument(
        "ideal", type=Path, help="Still, Astrally .ora or ordered RGBA PNG layer directory"
    )
    parser.add_argument(
        "--exact", action="store_true", help="Require zero RGBA differences (automatic for stacks)"
    )
    parser.add_argument("candidates", type=Path, nargs="+", help="One to ten revisions in order")
    parser.add_argument("--html", action="store_true", help="Print a local HTML score map")
    parser.set_defaults(func=command)
