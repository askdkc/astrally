"""Measure every region on one immutable ideal. Only the host submits scores to Lispect."""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image

from astrally.core.rules import decide
from astrally.scripts.cel_law import verify_program

from . import _reference_regions as regions
from . import registered_layers

ROUNDS = 10
MINIMUM = 950000
SCALE = registered_layers.SCALE


def _pixels(image):
    rgba = image if image.mode in ("RGB", "RGBA") else image.convert("RGBA")
    # Match reference-score's white matte. The gateway also measures alpha and black matte.
    if rgba.mode != "RGB" and rgba.getchannel("A").getextrema()[0] < 255:
        rgba = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    rgb = np.asarray(rgba if rgba.mode == "RGB" else rgba.convert("RGB"))
    if max(image.size) <= regions.LONG:
        return rgb, 1
    # Reduce before expanding to doubles to bound memory on large originals.
    reduced, factor = regions.shrink(rgb)
    return reduced / 255, factor


def _labs(rgb, longest):
    if rgb.dtype == np.uint8:
        rgb = rgb.astype(float) / 255
    fine = regions.to_lab(regions.smooth(rgb, regions.SOFT))
    wide = regions.to_lab(regions.smooth(rgb, 6 * longest / 1500))
    return fine, wide


def _edges(labels, count):
    """Four scanline envelopes for all regions, in a single traversal per axis."""
    h, w = labels.shape
    y, x = np.indices(labels.shape, dtype=np.int32)
    edges = {}
    for axis, coord, lines, first, last in ((y, x, h, "left", "right"), (x, y, w, "top", "bottom")):
        index = labels * lines + axis
        lo = np.full(count * lines, regions.LONG, np.int32)
        hi = np.full_like(lo, -1)
        np.minimum.at(lo, index, coord)
        lo[lo == regions.LONG] = -1
        np.maximum.at(hi, index, coord)
        edges[first] = lo.reshape(count, lines)
        edges[last] = hi.reshape(count, lines)
    return edges


def _offsets(old, new, group, factor):
    result = {}
    for key in old:
        a, b = old[key][group], new[key][group]
        shared = (a >= 0) & (b >= 0)
        result[key] = float(np.median((b - a)[shared]) * factor) if shared.any() else None
    return result


class Reference:
    """One partition, two smoothing scales, stable IDs for the whole revision sequence."""

    def __init__(self, rgb, factor):
        self.factor = factor
        self.rgb = rgb
        self.longest = max(rgb.shape[:2])
        self.fine, self.wide = _labs(rgb, self.longest)
        h, w = rgb.shape[:2]
        self.colors, self.positions, self.groups = regions.split(self.fine)
        self.count = int(self.groups.max()) + 1
        self.labels = self._label(self.fine, self.colors)
        self.edges = _edges(self.labels, self.count)
        self.parts = {}
        self.indices = {}
        used = {}
        order = np.argsort(self.labels.ravel().astype(np.int32), kind="stable")
        sizes = np.bincount(self.labels.ravel(), minlength=self.count)
        for group, indices in enumerate(np.split(order, np.cumsum(sizes)[:-1])):
            if not len(indices):
                continue
            self.indices[group] = indices
            y, x = np.divmod(indices, w)
            colors = self.fine.reshape(-1, 3)[indices]
            title = regions.name(y, x, h, w, colors.mean(0))
            used[title] = used.get(title, 0) + 1
            plain = title.startswith("背景") and bool(
                (np.linalg.norm(colors - np.median(colors, 0), axis=1) > regions.PLAIN).mean() < 0.1
            )
            self.parts[group] = dict(
                id=group,
                name=title if used[title] == 1 else f"{title}{used[title]}",
                area=len(indices) / (h * w),
                plain=plain,
                spot=[i * factor for i in regions.spot(y, x)],
            )

    def _label(self, fine, colors):
        cells = regions.nearest(
            fine, colors, self.positions, regions.REACH, regions.FAR, regions.cells(*fine.shape[:2])
        )
        return self.groups[cells]

    def compare(self, rgb):
        if rgb.shape != self.fine.shape:
            raise ValueError("Mismatched reference grid")
        local = self._local_color(rgb)
        if local is not None:
            return self._report(local)
        fine, wide = _labs(rgb, self.longest)
        drift = (fine - self.fine).reshape(-1, 3)
        offsets = np.zeros((self.count, 3))
        for group, indices in self.indices.items():
            d = np.median(drift[indices], 0, overwrite_input=True)
            offsets[group] = d * min(1.0, regions.DRIFT / max(np.linalg.norm(d), 1e-9))
        labels = self._label(fine, self.colors + offsets[self.groups])
        edges = _edges(labels, self.count)
        sizes = np.bincount(labels.ravel(), minlength=self.count)
        delta = (wide - self.wide).reshape(-1, 3)
        rows = []
        for group, indices in self.indices.items():
            both = indices[labels.ravel()[indices] == group]
            union = len(indices) + int(sizes[group]) - len(both)
            selected = both if len(both) >= 0.2 * len(indices) else indices
            difference = delta[selected]
            light, red, yellow = difference.mean(0)
            error = np.linalg.norm(difference, axis=1)
            row = dict(
                **self.parts[group],
                shape=100 * len(both) / union,
                color=max(0.0, 100 - 4 * float(error.mean())),
                light=float(light),
                red=float(red),
                yellow=float(yellow),
                **_offsets(self.edges, edges, group, self.factor),
            )
            rows.append(row)
        return self._report(rows)

    def _local_color(self, rgb):
        """Exact shortcut for small edits. Fall back if shape or median drift can change."""
        h, w = self.labels.shape
        if h * w < 16384:
            return None
        changed = rgb != self.rgb
        ys = np.flatnonzero(changed.any(axis=(1, 2)))
        xs = np.flatnonzero(changed.any(axis=0).any(axis=1))
        if not ys.size:
            return self._unchanged()
        # The first halo covers every affected output, the second supplies its filter inputs.
        radius = math.ceil(3 * max(regions.SOFT, 6 * self.longest / 1500))
        y0, y1 = max(0, int(ys[0]) - radius), min(h, int(ys[-1]) + radius + 1)
        x0, x1 = max(0, int(xs[0]) - radius), min(w, int(xs[-1]) + radius + 1)
        if (y1 - y0) * (x1 - x0) > h * w // 8:
            return None
        old = self.labels[y0:y1, x0:x1]
        touched = np.bincount(old.ravel(), minlength=self.count)
        # A strict majority of zero differences forces the same per-region median.
        if any(touched[g] * 2 >= len(ix) for g, ix in self.indices.items()):
            return None
        top, left = max(0, y0 - radius), max(0, x0 - radius)
        crop = rgb[top : y1 + radius, left : x1 + radius]
        fine, wide = _labs(crop, self.longest)
        inner = np.s_[y0 - top : y1 - top, x0 - left : x1 - left]
        cells = regions.assign(
            np.ascontiguousarray(fine[inner]),
            self.colors,
            self.positions,
            *regions.grid(h, w),
            regions.REACH,
            regions.FAR,
            window=(h, w, y0, x0),
        )
        if cells is None or not np.array_equal(old, self.groups[cells]):
            return None
        rows = self._unchanged()
        delta = wide[inner] - self.wide[y0:y1, x0:x1]
        for row in rows:
            g = row["id"]
            if touched[g]:
                diff = delta[old == g]
                n = len(self.indices[g])
                error = np.linalg.norm(diff, axis=1).sum() / n
                row["color"] = max(0.0, 100 - 4 * float(error))
                row["light"], row["red"], row["yellow"] = map(float, diff.sum(0) / n)
        return rows

    def _unchanged(self):
        return [
            dict(
                **part,
                shape=100.0,
                color=100.0,
                left=0.0,
                right=0.0,
                top=0.0,
                bottom=0.0,
                light=0.0,
                red=0.0,
                yellow=0.0,
            )
            for part in self.parts.values()
        ]

    def _report(self, rows):
        # The square-root area weighted summary is for diagnosis only. Include even plain regions
        # in the acceptance check so a background regression cannot go unnoticed.
        worst = min(min(r["shape"], r["color"]) for r in rows)
        return dict(
            overall=regions.mean(rows), minimum=int(worst * 10000), factor=self.factor, regions=rows
        )


@lru_cache(maxsize=4)
def _prepare(shape, pixels, factor):
    return Reference(
        np.frombuffer(pixels, dtype=np.uint8 if factor == 1 else float).reshape(shape), factor
    )


def prepare(image):
    rgb, factor = _pixels(image)
    return _prepare(rgb.shape, rgb.tobytes(), factor)


def compare(ideal, candidate):
    if ideal.size != candidate.size:
        raise ValueError("Registration requires equal pixel dimensions")
    reference = prepare(ideal)
    result = reference.compare(_pixels(candidate)[0])
    result["registration"] = registered_layers.measure(ideal, candidate)
    return result


def grade(report, threshold, *, exact=False, layer_order=()):
    """A layer can fail even if fully hidden in a perfect final composite."""
    checks = [report["registration"], *report.get("layers", [])]
    report["layer_order"] = list(layer_order)
    report["exact_required"] = exact or bool(layer_order)
    result = (report["minimum"] << 1) | 1
    for row in checks:
        result = decide("layer_score", result, row["line_ppm"], row["same_ppm"], row["exact"])
    report["exact"] = bool(result & 1)
    report["score_ppm"] = result >> 1
    report["passed"] = bool(decide("accept_score", result, threshold, report["exact_required"]))
    report["lispect"] = prove(report, threshold)
    return report


def prove(report, threshold):
    """Verify regional coverage, line and RGBA scores, and the combined decision."""
    values = [int(r[k] * 10000) for r in report["regions"] for k in ("shape", "color")]
    minimum = report["minimum"]
    if (
        not values
        or any(type(x) is not int or not 0 <= x <= SCALE for x in (threshold, minimum, *values))
        or threshold < 900000
    ):
        raise ValueError("Invalid reference-score evidence")
    if minimum not in values:
        raise ValueError("Missing weakest region")
    member = " ".join(f"(= {v} m)" for v in values)
    lower = " ".join(f"(>= {v} m)" for v in values)
    passing = " ".join(f"(>= {v} {threshold})" for v in values)
    if "registration" not in report:
        raise ValueError("Missing registered image evidence")
    order = report["layer_order"]
    layers = report.get("layers", [])
    if (
        len(order) > registered_layers.MAX_LAYERS
        or len(set(order)) != len(order)
        or order != [r["name"] for r in layers]
        or ("layers" in report and (not order or not report["exact_required"]))
    ):
        raise ValueError("Incomplete or reordered layers")
    checks = [report["registration"], *layers]
    claims = [f"(= {len(checks)} (+ 1 {len(order)}))"]
    decisions = []
    scores = [minimum]
    for row in checks:
        facts, check = registered_layers.claims(row, threshold, report["exact_required"])
        claims.extend([facts, f"(= {row['pixels']} {checks[0]['pixels']})"])
        decisions.append(check)
        scores.extend([row["line_ppm"], row["same_ppm"]])
    score = report["score_ppm"]
    if (
        type(score) is not int
        or score not in scores
        or type(report["passed"]) is not bool
        or type(report["exact"]) is not bool
    ):
        raise ValueError("Invalid joint reference score")
    claims.extend(f"(<= {score} {value})" for value in scores)
    unchanged = " ".join(f"(= {row['changed_pixels']} 0)" for row in checks)
    claims.append(f"(= (= {int(report['exact'])} 1) (and {unchanged}))")
    claims.append(
        f"(= (= {int(report['passed'])} 1) (and (>= m {threshold}) {' '.join(decisions)}))"
    )
    return verify_program(
        f"""
(defthm regional-verdict ((m i64))
  (requires (= m {minimum}))
  (and (or {member}) {lower} (= (>= m {threshold}) (and {passing})) {" ".join(claims)}))
""",
        1,
        subject="reference score",
    )
