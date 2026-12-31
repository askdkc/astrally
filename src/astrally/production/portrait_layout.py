"""Register original head and costume layers at drawing time, before art review."""

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256

from . import ai_team, live_sessions, mouth_layer
from .board import write_once
from .gates import local


def _measure(images):
    fields = ai_team._object(
        {k: {"type": "integer"} for k in ("top_y", "chin_y", "neck_base_y", "join_y")}
    )
    with live_sessions.require_images(set(images.values())):
        return ai_team.ask(
            "designer",
            "Lay out a new original illustration in two separate layers. Measure each drawing "
            "individually in its own native pixels from the upper left. Locate top_y at the "
            "crown, chin_y at the bottom of the chin, neck_base_y at the center of the neck "
            "base at the shoulder line. Place join_y on a quiet unpatterned strip across the "
            "neck above the collar closure and below the chin. Preserve ornaments, hair and "
            "the entire jaw on the appropriate layer. Do not estimate common values across "
            "angles, round measurements to match, or make an approval decision.",
            dict(panels=list(images)),
            list(images.items()),
            ai_team._object(dict.fromkeys(images, fields)),
        )


def _placement(rows, keys):
    """Fit the overlap of the neck allowances, preserving face and shoulder shapes."""
    proportions = []
    for key in keys:
        m = rows[key]
        h = m["chin_y"] - m["top_y"]
        n = m["neck_base_y"] - m["chin_y"]
        if not (h > 0 and 0 < n < h and m["chin_y"] < m["join_y"] < m["neck_base_y"]):
            raise mouth_layer.UnderDrawingError("Missing neck construction landmarks")
        proportions.append(n / h)
    # Use the shorter of the two observed lengths so neither panel needs new pixels.
    target = min(proportions)
    shifts = {}
    for k in keys:
        m = rows[k]
        h = m["chin_y"] - m["top_y"]
        delta = m["neck_base_y"] - m["chin_y"] - round(h * target)
        if not 0 <= delta <= h * 0.08 or m["join_y"] + delta >= m["neck_base_y"]:
            raise mouth_layer.UnderDrawingError("Incompatible collar allowances")
        shifts[k] = delta
    return shifts


def _assemble(source, marks, overlap):
    """Two unscaled layers with a graded mask inside the blank neck allowance."""
    w, h = source.size
    join = marks["join_y"]
    if not 0 < join <= join + overlap < h:
        raise ValueError("Invalid construction bounds")
    radius = round((marks["chin_y"] - marks["top_y"]) * 0.042) if overlap else 0
    start = max(join - radius, marks["chin_y"] + 1)
    end = min(join + radius, marks["neck_base_y"] - overlap)
    upper = source.crop((0, 0, w, end)).convert("RGBA")
    lower = source.crop((0, start + overlap, w, h))
    if end > start:
        # Keep the original head and collar shapes at full resolution. Limit
        # the mixing distance at high-contrast edges to avoid double contours.
        a = np.asarray(source.crop((0, start, w, end)), dtype=float)
        b = np.asarray(lower.crop((0, 0, w, end - start)), dtype=float)
        diff = np.abs(a - b).max(axis=2)
        t = (np.arange(end - start)[:, None] + 0.5) / (end - start)
        t = np.clip(0.5 + (t - 0.5) * (1 + np.maximum(0, diff - 48) / 9), 0, 1)
        mask = np.rint(255 * (1 - t * t * (3 - 2 * t))).astype("uint8")
        alpha = Image.new("L", upper.size, 255)
        alpha.paste(Image.fromarray(mask), (0, start))
        upper.putalpha(alpha)
    canvas = Image.new("RGB", (w, h - overlap))
    canvas.paste(lower, (0, start))
    canvas.paste(upper, (0, 0), upper.getchannel("A"))
    return upper, lower, canvas


def _width(work, key, rows):
    if key.endswith("_portrait"):
        return None
    detail = key + "_portrait"
    lips = read_json(local(work / "layers" / detail, "mouth.json"))

    def height(name):
        return rows[name]["chin_y"] - rows[name]["top_y"]

    return round((lips["right"] - lips["left"]) * height(key) / height(detail))


def _shifts(rows):
    shifts = {}
    for option in ("a", "b"):
        for suffix in ("", "_portrait"):
            shifts.update(
                _placement(rows, [option + "_" + a + suffix for a in ("front", "three_quarter")])
            )
    return shifts


def compose(work, images):
    rows = _measure(images)
    write_once(work / "draft-landmarks.json", rows)
    shifts = _shifts(rows)
    draft = work / "layout"
    draft.mkdir()
    placements = {}
    for key in sorted(images, key=lambda key: not key.endswith("_portrait")):
        target = images[key]
        folder = work / "layers" / key
        under = draft / key
        folder.rename(under)
        target.rename(under / "study.png")
        folder.mkdir()
        info = rows[key]
        with Image.open(under / "base.png") as original:
            upper, lower, canvas = _assemble(original.convert("RGB"), info, shifts[key])
        upper.save(under / "head.png")
        lower.save(under / "costume.png")
        canvas.save(folder / "base.png")
        mouth_layer.draw(
            folder / "base.png",
            target,
            portrait=key.endswith("_portrait"),
            oblique="three_quarter" in key,
            measured_width=_width(work, key, rows),
        )
        placements[key] = dict(
            upper_sha256=sha256(under / "head.png"),
            lower_sha256=sha256(under / "costume.png"),
            top_y=info["top_y"],
            chin_y=info["chin_y"],
            neck_base_y=info["neck_base_y"] - shifts[key],
            join_y=info["join_y"],
            overlap=shifts[key],
        )
    write_once(work / "layout.json", placements)


def verify(work, keys):
    placements = read_json(local(work, "layout.json"))
    rows = read_json(local(work, "draft-landmarks.json"))
    if set(placements) != set(keys) or set(rows) != set(keys):
        raise ValueError("Incomplete illustration layout")
    shifts = _shifts(rows)
    for key, row in placements.items():
        path = work / "layout" / key
        expected = dict(
            rows[key],
            neck_base_y=rows[key]["neck_base_y"] - shifts[key],
            upper_sha256=sha256(local(path, "head.png")),
            lower_sha256=sha256(local(path, "costume.png")),
            overlap=shifts[key],
        )
        if row != expected:
            raise ValueError("Changed drawing layer placement")
        with Image.open(local(path, "base.png")) as im:
            parts = _assemble(im.convert("RGB"), rows[key], row["overlap"])
        width = _width(work, key, rows)
        lips = read_json(local(work / "layers" / key, "mouth.json"))
        if width is not None and lips["right"] - lips["left"] != width:
            raise ValueError("Inconsistent full-figure mouth width")
        for file, expected in zip(
            [path / "head.png", path / "costume.png", work / "layers" / key / "base.png"],
            parts,
            strict=True,
        ):
            with Image.open(local(file.parent, file.name)) as actual:
                if actual.size != expected.size or actual.tobytes() != expected.tobytes():
                    raise ValueError("Changed drawing layer or assembly")
