"""Diagnostic multi-view contour comparisons. Never modifies a board or a model."""

import json
import math
import struct
from typing import Annotated, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from pydantic import Field, TypeAdapter

from astrally.direct.event_proof import conjunction
from astrally.movie.project import Record, read_json, sha256
from astrally.scripts.cel_law import verify_program

from .overlay import _still

Fraction = Annotated[float, Field(ge=0, le=1)]
Byte = Annotated[int, Field(ge=0, le=255)]
Lines = TypeAdapter(
    dict[
        str,
        Annotated[
            list[Annotated[list[Fraction], Field(min_length=2, max_length=2)]], Field(min_length=2)
        ],
    ]
)


class View(Record):
    align: Literal["same", "box"] = "box"
    center_band: Annotated[list[Fraction], Field(min_length=2, max_length=2)] = [0.0, 1.0]
    measure: Annotated[list[Fraction], Field(min_length=4, max_length=4)] = [0.0, 0.0, 1.0, 1.0]
    color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    tol: Byte = 15
    bg_tol: Byte = 14


def inventory(folder):
    files = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            if path.stem in files or path.is_symlink() or not path.is_file():
                raise ValueError(f"Duplicate or invalid view: {path}")
            files[path.stem] = path
    if not files:
        raise ValueError(f"No views in {folder}")
    return files


def metadata(path):
    if path.is_symlink():
        raise ValueError(f"Linked metadata: {path}")
    return read_json(path) if path.exists() else {}


def load(path, cfg):
    import cv2

    image = _still(path)
    data = np.asarray(image)
    rgb, alpha = data[:, :, :3], data[:, :, 3]
    if cfg.color:
        color = np.array(list(bytes.fromhex(cfg.color[1:])))
        mask = (alpha > 127) & (np.abs(rgb - color).max(2) <= cfg.tol)
    elif alpha.min() <= 127:
        mask = alpha > 127
    else:
        border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        bg = np.median(border, axis=0)
        if (np.abs(border - bg).max(1) > 20).mean() > 0.35:
            raise ValueError(f"Uneven background: {path}")
        mask = np.abs(rgb.astype(np.float32) - bg.astype(np.float32)).max(2) > cfg.bg_tol
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        raise ValueError(f"No foreground: {path}")
    bounds = np.array(image.size) - 1
    edge = np.vstack(contours).reshape(-1, 2)
    valid = ((edge > 0) & (edge < bounds)).all(1)
    lines = Lines.validate_python(metadata(path.with_suffix(".lines.json")), strict=True)
    points = {key: np.array(value) * bounds for key, value in lines.items()}
    if not valid.all() and ("_anchor" not in points or cfg.align == "same"):
        raise ValueError(
            f"Clipped outline: {path}. Recapture or mark intentional crop with _anchor"
        )
    edge = edge[valid]
    if not len(edge) or np.ptp(edge[:, 1]) == 0:
        raise ValueError(f"Insufficient outline: {path}")
    return image, edge, points, not valid.all()


def register(ref, model, cfg):
    if ref[2].keys() != model[2].keys():
        raise ValueError("Trace names must match")
    if cfg.align == "same":
        scale = np.array(ref[0].size) / model[0].size
        if not np.isclose(*scale):
            raise ValueError("same requires matching aspect ratios")
        return "same", np.eye(2) * scale, (scale - 1) / 2
    if "_anchor" in ref[2]:
        a, b = model[2]["_anchor"], ref[2]["_anchor"]
        if a.shape != b.shape or any(len(np.unique(p, axis=0)) != len(p) for p in (a, b)):
            raise ValueError("Use matching distinct anchors")
        x, y = a - a.mean(0), b - b.mean(0)
        # Fit a direct similarity, never mirror a profile.
        dot = (x * y).sum()
        cross = (x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]).sum()
        matrix = np.array([[dot, cross], [-cross, dot]]) / (x * x).sum()
        if not np.isfinite(matrix).all() or np.linalg.det(matrix) < 1e-12:
            raise ValueError("Degenerate anchors")
        return "anchor", matrix, b.mean(0) - a.mean(0) @ matrix

    def origin(edge):
        top = edge[:, 1].min()
        height = np.ptp(edge[:, 1])
        low, high = top + np.array(cfg.center_band) * height
        xs = edge[(edge[:, 1] >= low) & (edge[:, 1] <= high), 0]
        if not len(xs):
            raise ValueError("Empty center_band")
        return np.array([(xs.min() + xs.max()) / 2, top]), height

    a, h = origin(model[1])
    b, k = origin(ref[1])
    return "box", np.eye(2) * (k / h), b - a * (k / h)


def dense(points):
    return np.vstack(
        [
            np.linspace(a, b, 1 + math.ceil(np.linalg.norm(b - a)))
            for a, b in zip(points, points[1:], strict=False)
        ]
    )


def metrics(a, b, unit, near, box=None):
    from scipy.spatial import cKDTree

    def distances(p, q):
        if box is not None:
            p = p[((p >= box[:2]) & (p <= box[2:])).all(1)]
        if not len(p):
            raise ValueError("No contour inside measure")
        return cKDTree(q).query(p)[0]

    d = np.concatenate([distances(a, b), distances(b, a)])
    return dict(
        mean_px=float(d.mean()),
        max_px=float(d.max()),
        mean=float(d.mean() * unit),
        maximum=float(d.max() * unit),
        within_pct=float(100 * (d * unit < near).mean()),
    )


def spans(points, box):
    rows = {}
    for x, y in np.rint(points).astype(int):
        if box[1] <= y <= box[3]:
            left, right = rows.get(int(y), (int(x), int(x)))
            rows[int(y)] = min(left, int(x)), max(right, int(x))
    return rows


def scan(a, b, box, count, unit, claims):
    ref, model = spans(a, box), spans(b, box)
    top, bottom = int(a[:, 1].min()), int(a[:, 1].max())
    groups = {}
    for y in sorted(ref.keys() & model.keys()):
        i = (y - top) * count // (bottom - top + 1)
        groups.setdefault(i, []).append(y)
    result = []
    for i, ys in groups.items():
        band = dict(index=i, from_pct=i * 100 / count, to_pct=(i + 1) * 100 / count, rows=len(ys))
        for j, side in enumerate(("left", "right")):
            # Select the side on the reference after finding both full silhouettes.
            selected = [y for y in ys if box[0] <= ref[y][j] <= box[2]]
            if not selected:
                continue
            r = sum(ref[y][j] for y in selected)
            m = sum(model[y][j] for y in selected)
            delta = (m - r) * (2 * j - 1)
            claims.append(f"(= (+ {m} {delta}) {r})" if j == 0 else f"(= (+ {r} {delta}) {m})")
            band[side] = dict(px=delta / len(selected), value=delta * unit / len(selected))
        if "left" in band or "right" in band:
            result.append(band)
    return result


def regressions(current, previous, claims):
    warnings = []
    if previous is None:
        return warnings

    def check(key, now, old):
        # Compare the exact host ordering via integer ranks, without rounding small differences.
        flag = now > old

        def bits(x):
            if not math.isfinite(x) or x < 0:
                raise ValueError("Invalid contour error")
            return int.from_bytes(struct.pack(">d", x), "big")

        claims.append(f"(= (if (> {bits(now)} {bits(old)}) 1 0) {int(flag)})")
        if flag:
            warnings.append(key)

    for k in ("mean", "maximum"):
        check(k, current[k], previous[k])
        for name, line in current["lines"].items():
            check(f"{name}.{k}", line[k], previous["lines"][name][k])
    prior = {s["index"]: s for s in previous["bands"]}
    for s in current["bands"]:
        old = prior.pop(s["index"], None)
        if old:
            for side in ("left", "right"):
                if side not in s or side not in old:
                    if side in old:
                        warnings.append(f"missing.band.{s['index']}.{side}")
                    continue
                check(f"band.{s['index']}.{side}", abs(s[side]["px"]), abs(old[side]["px"]))
    warnings.extend(f"missing.band.{i}" for i in prior)
    return warnings


def tile(image, label):
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    pic = Image.new("RGB", (420, 460), "white")
    pic.paste(ImageOps.pad(white, (400, 400), color="white"), (10, 40))
    ImageDraw.Draw(pic).text((10, 8), label, fill="black", font_size=15)
    return pic


def overlay(image, a, b, traces, result, label):
    base = Image.blend(Image.new("RGBA", image.size, "white"), image, 0.25)
    pic = tile(base, label)
    draw = ImageDraw.Draw(pic)
    scale = 400 / max(image.size)
    offset = np.array([210, 240]) - scale * (np.array(image.size) - 1) / 2
    for pair in [(a, b), *traces]:
        for points, color in zip(pair, ("#e12b31", "#1255ed"), strict=True):
            for x, y in points * scale + offset:
                radius = min(3, max(1, scale * 0.65))
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    occupied = {"left": [], "right": []}
    for item in result["top"]:
        s = item["side"]
        y = (a[:, 1].min() + np.ptp(a[:, 1]) * item["from_pct"] / 100) * scale + offset[1]
        if any(abs(y - other) < 17 for other in occupied[s]):
            continue
        occupied[s].append(y)
        draw.text(
            (4 if s == "left" else 416, y),
            f"{item['px']:+.2f}px",
            anchor="lm" if s == "left" else "rm",
            fill="#007333",
            font_size=15,
            stroke_width=1,
            stroke_fill="white",
        )
    draw.text(
        (10, 442), f"mean {result['mean_px']:.3f}px   max {result['max_px']:.3f}px", fill="black"
    )
    return pic


def evaluate(ref, model, cfg, count, unit, near, previous, claims, label):
    mode, matrix, shift = register(ref, model, cfg)
    a, b = ref[1], model[1] @ matrix + shift
    if not np.isfinite(b).all() or np.abs(b).max() > 1e8:
        raise ValueError("Unstable registration")
    box = np.array(cfg.measure) * np.tile(np.array(ref[0].size) - 1, 2)
    if (box[:2] >= box[2:]).any() or cfg.center_band[0] >= cfg.center_band[1]:
        raise ValueError("Invalid measure or center_band")
    # Interpolate only neighboring chain samples when enlarging a render.
    # Never bridge disconnected components or intentionally cropped edges.
    steps = math.ceil(np.linalg.norm(matrix[0]))
    if steps > 1:
        connected = (np.abs(np.diff(model[1], axis=0)) <= 1).all(1)
        if steps * len(b) > 8_000_000 or steps > 4096:
            raise ValueError("Excessive registration scale")
        start = b[:-1][connected]
        delta = np.diff(b, axis=0)[connected]
        b = np.vstack([b, *(start + delta * (k / steps) for k in range(1, steps))])
    if cfg.measure == [0, 0, 1, 1]:
        box = np.array([-np.inf, -np.inf, np.inf, np.inf])
    result = metrics(a, b, unit, near, box)
    result.update(
        align=mode,
        matrix=matrix.tolist(),
        shift=shift.tolist(),
        lines={},
        cropped=ref[3] or model[3],
        outside_frame=bool(((b < 0) | (b > np.array(ref[0].size) - 1)).any()),
        bands=scan(a, b, box, count, unit, claims),
    )
    traces = []
    for key in ref[2]:
        if key != "_anchor":
            pair = dense(ref[2][key]), dense(model[2][key]) @ matrix + shift
            result["lines"][key] = metrics(*pair, unit, near)
            traces.append(pair)
    candidates = [
        dict(
            side=side,
            from_pct=row["from_pct"],
            to_pct=row["to_pct"],
            correction="inward" if row[side]["px"] > 0 else "outward",
            **row[side],
        )
        for row in result["bands"]
        for side in ("left", "right")
        if side in row and row[side]["px"]
    ]
    merged = []
    for side in ("left", "right"):
        for candidate in candidates:
            if candidate["side"] != side:
                continue
            if (
                merged
                and merged[-1]["side"] == side
                and merged[-1]["to_pct"] == candidate["from_pct"]
                and merged[-1]["px"] == candidate["px"]
            ):
                merged[-1]["to_pct"] = candidate["to_pct"]
            else:
                merged.append(candidate)
    result["top"] = sorted(merged, key=lambda c: -abs(c["px"]))[:3]
    result["regressions"] = regressions(result, previous, claims)
    return result, overlay(ref[0], a, b, traces, result, label)


def compare(ref, model, out, *, height_mm=None, near=None, bands=20):
    try:
        import cv2  # noqa: F401
        import scipy.spatial  # noqa: F401
    except ImportError as exc:
        raise ValueError("Install Astrally [head-fit] for contour comparison") from exc
    if not 1 <= bands <= 1000 or any(
        x is not None and (not math.isfinite(x) or x <= 0) for x in [height_mm, near]
    ):
        raise ValueError("Expected positive height and tolerance and 1..1000 bands")
    if (
        not model
        or len({p.name for p in model}) != len(model)
        or any(p.resolve() == ref.resolve() for p in model)
    ):
        raise ValueError("Use separate, uniquely named revisions")
    views = inventory(ref)
    versions = {p.name: inventory(p) for p in model}
    config = metadata(ref / "views.json")
    if (
        any(v.keys() != views.keys() for v in versions.values())
        or config.keys() - {"*"} - views.keys()
    ):
        raise ValueError("View names must match across all revisions and settings")
    if not all(isinstance(v, dict) for v in config.values()):
        raise ValueError("Expected per-view settings")
    near = near if near is not None else (height_mm or 100) / 100
    report = dict(
        unit="mm" if height_mm else "%",
        height_mm=height_mm,
        near=near,
        band_count=bands,
        art_approved=False,
        versions={v: {} for v in versions},
        summary={},
        references={},
    )
    if (1 + 2 * len(model)) * len(views) > 400:
        raise ValueError("Too many comparison tiles")
    sheet = Image.new("RGB", (420 * (1 + 2 * len(model)), 460 * len(views)), "white")
    claims = []
    panels = []
    for i, (name, path) in enumerate(views.items()):
        cfg = View(**{**config.get("*", {}), **config.get(name, {})})
        reference = load(path, cfg)
        unit = (height_mm or 100) / float(np.ptp(reference[1][:, 1]) + 1)
        report["references"][name] = dict(
            sha256=sha256(path), settings=cfg.model_dump(), units_per_px=unit
        )
        sheet.paste(tile(reference[0], f"{name} / reference"), (0, 460 * i))
        previous = None
        for j, (v, files) in enumerate(versions.items()):
            target = load(files[name], cfg)
            result, pic = evaluate(
                reference,
                target,
                cfg,
                bands,
                unit,
                near,
                previous,
                claims,
                f"{v} / {name}   red: ref   blue: CG",
            )
            result.update(sha256=sha256(files[name]), overlay=f"v{j + 1}-view{i + 1}.png")
            panels.append((result["overlay"], pic))
            sheet.paste(tile(target[0], f"{v} / {name}"), (420 * (2 * j + 1), 460 * i))
            sheet.paste(pic, (420 * (2 * j + 2), 460 * i))
            report["versions"][v][name] = previous = result
    for v, rows in report["versions"].items():
        report["summary"][v] = {
            key: float(np.mean([r[key] for r in rows.values()])) for key in ("mean", "within_pct")
        }
    claims.append(f"(= {len(panels)} (* {len(views)} {len(model)}))")
    laws = [
        f"(defthm contour-{i} ((n i64))\n (requires (= n 0))\n {conjunction(claims[i : i + 32])})\n"
        for i in range(0, len(claims), 32)
    ]
    source = "".join(laws)
    report["lispect"] = verify_program(source, len(laws), subject="contour diagnostics")
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    out.mkdir(parents=True)
    for filename, pic in panels:
        pic.save(out / filename)
    sheet.save(out / "compare.png")
    (out / "checks.lisp").write_text(source)
    (out / "result.json").write_text(data)
    return report


def overview(report, out):
    return dict(
        compare=str(out / "compare.png"),
        result=str(out / "result.json"),
        unit=report["unit"],
        summary=report["summary"],
        lispect=report["lispect"],
        views={
            v: {
                name: {
                    key: row[key]
                    for key in ("mean", "maximum", "top", "regressions", "cropped", "outside_frame")
                }
                for name, row in rows.items()
            }
            for v, rows in report["versions"].items()
        },
        art_approved=False,
    )
