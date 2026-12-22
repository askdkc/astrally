"""Pinned, untextured anatomical comparisons for a shared eight-view mesh."""

from typing import Literal

import numpy as np
from PIL import Image
from pydantic import FiniteFloat

from astrally.movie.project import Record, read_json, sha256
from astrally.scripts.cel_law import verify_program

from .head_template import ANCHORS
from .match import ANGLES, View, check_unique
from .regions import LABELS, OWNERS, VISIBLE, labels_at


def opposite(k):
    return k[:-1] + ("l" if k.endswith("r") else "r") if k.endswith(("_r", "_l")) else k


VIEWS = {
    **ANGLES,
    **{k + "_l": (-b, -a) for k, (a, b) in ANGLES.items() if k not in ("front", "back")},
}
PARTS = {
    **VISIBLE,
    **{k + "_l": [opposite(p) for p in VISIBLE[k]] for k in ANGLES if k + "_l" in VIEWS},
}


def anchors(view, part, mapping=ANCHORS):
    ids = mapping[part]
    if view.startswith("side"):
        if part == "nose":
            return [ids[2 if view.endswith("_l") else 0], ids[1], ids[3]]
        if part == "mouth":
            return [ids[2 if view.endswith("_l") else 0], ids[1], ids[3]]
        if part.startswith("eye"):
            return [ids[0], ids[1], ids[3]]
    return ids


class Camera(View):
    pitch: FiniteFloat = 0.0
    roll: FiniteFloat = 0.0
    features: dict[str, list[list[FiniteFloat]]]


class Pack(Record):
    version: Literal["astrally.head-fit/1"]
    humanoit: Literal["portrait", "female-bob"]
    views: dict[str, Camera]


def load_pack(path, pin):
    if sha256(path) != pin:
        raise ValueError("Changed head-fit lock")
    pack = Pack.model_validate(read_json(path))
    if pack.views.keys() != VIEWS.keys():
        raise ValueError("Require eight distinct directions")
    labels = {}
    seen = set()
    masks = set()
    for name, (lo, hi) in VIEWS.items():
        v = pack.views[name]
        with (
            Image.open(v.reference.resolve(path.parent)) as ref,
            Image.open(v.mask.resolve(path.parent)) as m,
        ):
            w, h = ref.size
            if not (
                lo <= v.yaw <= hi
                and max(abs(v.pitch), abs(v.roll)) <= 12
                and 0 < v.cx < w
                and 0 < v.cy < h
                and 0 < v.px_m <= 100000
                and v.regions
                and min(w, h) >= 256
                and w * h <= 16777216
                and m.mode == "L"
                and m.size == ref.size
                and ref.mode in ("RGB", "RGBA")
                and m.n_frames == ref.n_frames == 1
                and np.ptp(np.asarray(ref.convert("RGB"))) >= 10
            ):
                raise ValueError(f"{name}: invalid fixed view")
            for image, cache in [(ref.convert("RGB"), seen), (m, masks)]:
                check_unique(image, cache)
                check_unique(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT), cache)
            mask = np.asarray(m) >= 128
            if not 0.1 <= mask.mean() <= 0.97:
                raise ValueError("Invalid subject coverage")
            labels[name] = labels_at(
                v.regions, path.parent, ref.size, mask, name, required=PARTS[name]
            )
        if v.features.keys() != set(PARTS[name]).intersection(ANCHORS):
            raise ValueError(f"{name}: missing or unexpected anatomical tracks")
        for part, xy in v.features.items():
            x, y, r, b = v.regions.boxes[part]
            points = np.array(xy)
            if (
                len(xy) != len(anchors(name, part))
                or len(set(map(tuple, xy))) != len(xy)
                or not all(x <= u < r and y <= t < b for u, t in xy)
                or np.linalg.norm(np.ptp(points, axis=0)) < 8
            ):
                raise ValueError(f"{name}.{part}: invalid landmark coordinates")
    if sha256(path) != pin:
        raise ValueError("Changed head-fit lock")
    return pack, labels


def measure(name, cam, ref, actual, projection, mapping=ANCHORS):
    rows = {}
    for part in PARTS[name]:
        code = LABELS.index(OWNERS.get(part, "head")) + 1
        x, y, r, b = cam.regions.boxes[part]
        roi = np.s_[:, :] if part in LABELS else np.s_[y:b, x:r]
        a = ref[roi] == code
        z = actual[roi] == code
        i = int((a & z).sum())
        u = int((a | z).sum())
        row = dict(intersection=i, union=u, iou=i / u)
        if part in cam.features:
            target = np.array(cam.features[part])
            xy = projection[anchors(name, part, mapping), :2]
            # Worst correspondence relative to the measured feature, never the image size.
            err = np.linalg.norm(target - xy, axis=1).max()
            span = np.linalg.norm(np.ptp(target, axis=0))
            row.update(
                max_error_mpx=int(np.ceil(err * 1000)),
                span_mpx=int(np.floor(span * 1000)),
                projected=xy.tolist(),
            )
        rows[part] = row
    return rows


def prove(rows):
    if rows.keys() != PARTS.keys():
        raise ValueError("Incomplete geometry measurements")
    failures = []
    laws = []
    tests = []
    for name, expected in PARTS.items():
        if rows[name].keys() != set(expected):
            raise ValueError(f"{name}: incomplete shape evidence")
        for part in expected:
            row = rows[name][part]
            a, b = row["intersection"], row["union"]
            if not (type(a) is type(b) is int and 0 <= a <= b <= 16777216 and b >= 64):
                raise ValueError("Invalid geometry counts")
            ok = 100 * a >= 95 * b
            expr = f"(>= (* 100 {a}) (* 95 {b}))"
            if part in ANCHORS:
                e, s = row["max_error_mpx"], row["span_mpx"]
                if not (
                    type(e) is type(s) is int and 0 <= e < 1000000000 and 8000 <= s <= 24000000
                ):
                    raise ValueError("Invalid projected feature")
                ok = ok and 20 * e <= s
                expr = f"(and {expr} (<= (* 20 {e}) {s}))"
            if not ok:
                failures.append(name + "." + part)
            tests.append(expr)
            tag = (name + "-" + part).replace("_", "-")
            laws.append(
                f"(defthm shape-{tag} ((n i64)) (requires (= n {b})) "
                f"(and (>= n 64) (= (= {int(ok)} 1) {expr})))"
            )
    laws.append(
        f"(defthm head-fit ((n i64)) (requires (= n 8)) "
        f"(and (= n {len(rows)}) (= (= {int(not failures)} 1) (and {' '.join(tests)}))))"
    )
    source = "\n".join(laws)
    proof = verify_program(source, len(laws), subject="head geometry")
    return dict(
        shape_passed=not failures, below_target=failures, lispect=dict(**proof, program=source)
    )


def conflicts(pack, mapping=ANCHORS):
    """Necessary conditions for a common height in the fixed, level cameras.

    Enclose the permitted height interval outwards in micrometres. A disjoint
    pair proves an inconsistency of these annotations and projection assumptions.
    """
    import math
    from fractions import Fraction

    if any(getattr(c, "pitch", 0) or getattr(c, "roll", 0) for c in pack.views.values()):
        return ray_conflicts(pack, mapping)
    tracks = {}
    for name, cam in pack.views.items():
        for part, xy in cam.features.items():
            # Round outward, in contrast to the stricter rounding for acceptance.
            radius = Fraction(math.ceil(np.linalg.norm(np.ptp(xy, axis=0)) * 1000), 20000)
            for idx, (_, y) in zip(anchors(name, part, mapping), xy, strict=True):
                height = Fraction(y) - Fraction(cam.cy)
                scale = 1000000 / Fraction(cam.px_m)
                low = math.floor((height - radius) * scale)
                high = math.ceil((height + radius) * scale)
                tracks.setdefault((part, idx), {})[name] = [low, high]
    cases = []
    laws = []
    for (part, idx), ranges in tracks.items():
        low = max(ranges.values(), key=lambda pair: pair[0])[0]
        high = min(ranges.values(), key=lambda pair: pair[1])[1]
        if low <= high:
            continue
        cases.append(dict(part=part, vertex=idx, height_ranges_um=ranges, gap_um=low - high))

        def literal(n):
            return str(n) if n >= 0 else f"(- 0 {-n})"

        laws.append(
            f"(defthm disjoint-{idx} ((y i64)) (requires (>= y {literal(low)})) "
            f"(> y {literal(high)}))"
        )
    if not cases:
        return dict(conflicts=[])
    source = "\n".join(laws)
    proof = verify_program(source, len(laws), subject="fixed camera height intervals")
    return dict(conflicts=cases, lispect=dict(**proof, program=source))


def ray_conflicts(pack, mapping=ANCHORS):
    """A separating linear combination of projection constraints for tilted cameras.

    For all points in a half-metre box, u·(b-Ax) >= u·b - 500 ||Aᵀu||₁.
    If every error disk were satisfied this would be <= sum(radius * ||u_i||).
    Use conservative outward rounding before the Lispect inequality check.
    """
    from .head_template import frame

    tracks = {}
    for name, cam in pack.views.items():
        matrix = frame(cam.yaw, cam.pitch, cam.roll)[:2] * cam.px_m / 1000
        for part, xy in cam.features.items():
            radius = np.linalg.norm(np.ptp(xy, axis=0)) * 0.05
            for idx, p in zip(anchors(name, part, mapping), xy, strict=True):
                tracks.setdefault((part, idx), []).append(
                    (matrix, np.array(p) - [cam.cx, cam.cy], radius, name)
                )
    cases = []
    laws = []
    for (part, idx), entries in tracks.items():
        matrices, points, radii, names = zip(*entries, strict=True)
        a, b = np.vstack(matrices), np.concatenate(points)
        scale = np.repeat(radii, 2)
        # Lawson's iteratively reweighted least squares concentrates on the
        # worst view. A witness is valid at any iteration, convergence is not
        # required and a failed search is never a feasibility certificate.
        weights = np.ones(len(names))
        best = None
        for _ in range(64):
            w = np.repeat(np.sqrt(weights), 2) / scale
            x = np.linalg.lstsq(a * w[:, None], b * w, rcond=None)[0]
            residual = b - a @ x
            candidate = residual * w**2
            candidate /= max(1, np.linalg.norm(candidate))
            observed = int(np.floor((candidate @ b - 1e-6) * 1e6))
            bound = int(np.ceil((500 * np.linalg.norm(a.T @ candidate, 1) + 1e-6) * 1e6))
            allowed = int(
                np.ceil((np.linalg.norm(candidate.reshape(-1, 2), axis=1) @ radii + 1e-6) * 1e6)
            )
            ratio = (observed - bound) / allowed
            if best is None or ratio > best[0]:
                best = (ratio, candidate, observed, bound, allowed)
            relative = np.linalg.norm((residual / scale).reshape(-1, 2), axis=1)
            if relative.max() <= 1:
                break
            weights *= np.maximum(relative, 1e-6)
            weights = np.maximum(weights / weights.sum(), 1e-12)
        ratio, u, observed, bound, allowed = best
        if observed <= bound + allowed:
            continue
        cases.append(
            dict(
                part=part,
                vertex=idx,
                views=names,
                weights=u.tolist(),
                lower_bound_fraction=ratio * 0.05,
                observed=observed,
                box_bound=bound,
                allowed=allowed,
            )
        )
        laws.append(
            f"(defthm ray-{idx} ((r i64)) (requires (<= r {allowed})) (< (+ r {bound}) {observed}))"
        )
    if not laws:
        return dict(conflicts=[])
    source = "\n".join(laws)
    proof = verify_program(source, len(laws), subject="incompatible camera rays")
    return dict(conflicts=cases, lispect=dict(**proof, program=source))
