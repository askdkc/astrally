"""Register original head and costume layers at drawing time, before art review."""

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


def _assemble(source, join, overlap):
    """Two unscaled, disjoint original pieces. Trim only the blank join allowance."""
    w, h = source.size
    if not 0 < join <= join + overlap < h:
        raise ValueError("Invalid construction bounds")
    upper = source.crop((0, 0, w, join))
    lower = source.crop((0, join + overlap, w, h))
    canvas = Image.new("RGB", (w, h - overlap))
    canvas.paste(upper, (0, 0))
    canvas.paste(lower, (0, join))
    return upper, lower, canvas


def compose(work, images):
    rows = _measure(images)
    write_once(work / "draft-landmarks.json", rows)
    shifts = {}
    for option in ("a", "b"):
        for suffix in ("", "_portrait"):
            shifts.update(
                _placement(rows, [option + "_" + a + suffix for a in ("front", "three_quarter")])
            )
    draft = work / "layout"
    draft.mkdir()
    placements = {}
    for key, target in images.items():
        folder = work / "layers" / key
        under = draft / key
        folder.rename(under)
        target.rename(under / "study.png")
        folder.mkdir()
        info = rows[key]
        with Image.open(under / "base.png") as original:
            upper, lower, canvas = _assemble(original.convert("RGB"), info["join_y"], shifts[key])
        upper.save(under / "head.png")
        lower.save(under / "costume.png")
        canvas.save(folder / "base.png")
        mouth_layer.draw(
            folder / "base.png",
            target,
            portrait=key.endswith("_portrait"),
            oblique="three_quarter" in key,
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
    for key, row in placements.items():
        path = work / "layout" / key
        with Image.open(local(path, "base.png")) as im:
            parts = _assemble(im.convert("RGB"), row["join_y"], row["overlap"])
        for file, expected in zip(
            [path / "head.png", path / "costume.png", work / "layers" / key / "base.png"],
            parts,
            strict=True,
        ):
            with Image.open(local(file.parent, file.name)) as actual:
                if actual.size != expected.size or actual.tobytes() != expected.tobytes():
                    raise ValueError("Changed drawing layer or assembly")
