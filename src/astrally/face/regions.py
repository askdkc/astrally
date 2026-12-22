"""Fixed anatomical regions and part-wise, fail-closed portrait comparisons."""

from __future__ import annotations

from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field

from astrally.direct.shot import Asset
from astrally.movie.project import Record, Text

# Anatomical sides, not screen directions. Positive yaw exposes the subject's right.
from .region_views import LABELS
from .region_views import ORBIT as ORBIT

FRONT = "hair hairline ear_r brow_r eye_r forehead cheek_r nose mouth chin jaw_r neck"
BOTH = FRONT + " brow_l eye_l cheek_l jaw_l"
VISIBLE = {
    "front": (BOTH + " ear_l").split(),
    "oblique": BOTH.split(),
    "side": (FRONT + " nape").split(),
    "rear_oblique": ["hair", "hairline", "ear_r", "cheek_r", "chin", "jaw_r", "neck", "nape"],
    "back": ["hair", "nape", "neck"],
}
OWNERS = {k: k for k in LABELS}
OWNERS.update(hairline="hair", nape="hair")
Box = Annotated[list[int], Field(min_length=4, max_length=4)]


class Annotation(Record):
    labels: Asset
    boxes: dict[str, Box]


def check_groups(groups: dict[str, list[Text]], head: str):
    if groups.keys() != set(LABELS) or head not in groups["head"] or not all(groups.values()):
        raise ValueError("Bind head, hair, both ears, neck and clothing")
    objects = [n for group in groups.values() for n in group]
    if len(set(objects)) != len(objects):
        raise ValueError("A mesh cannot supply two anatomical roles")


def labels_at(spec, root, size, mask, name, *, required=None):
    with Image.open(spec.labels.resolve(root)) as image:
        if image.mode != "L" or image.size != size or image.n_frames != 1 or image.format != "PNG":
            raise ValueError(f"{name}: require a native-size grayscale part map")
        labels = np.asarray(image)
    if labels.max() > len(LABELS) or not np.array_equal(labels > 0, mask):
        raise ValueError(f"{name}: label the entire person and no background")
    required = set(VISIBLE[name] if required is None else required)
    if spec.boxes.keys() != required:
        raise ValueError(f"{name}: incorrect region set {sorted(required ^ spec.boxes.keys())}")
    w, h = size
    seen = set()
    for part, box in spec.boxes.items():
        x, y, r, b = box
        if (
            not (0 <= x < r <= w and 0 <= y < b <= h and min(r - x, b - y) >= 8)
            or tuple(box) in seen
        ):
            raise ValueError(f"{name}.{part}: invalid or duplicate bounds")
        seen.add(tuple(box))
        owner = OWNERS.get(part, "head")
        region = labels == LABELS.index(owner) + 1
        count = np.count_nonzero(region[y:b, x:r])
        if count < 64 or (part in LABELS and count != np.count_nonzero(region)):
            raise ValueError(f"{name}.{part}: incomplete part coverage")
    return labels


def structure(a, b):
    """Local SSIM on luminance, 11x11 Gaussian windows, in millionths."""
    # Reflect the frame edges for a separable, normalized Gaussian window.

    def mean(v):
        p = np.arange(-5, 6, dtype=float)
        weights = np.exp(-0.5 * (p / 1.5) ** 2)
        weights /= weights.sum()
        for axis in (0, 1):
            pad = [(0, 0)] * 2
            pad[axis] = (5, 5)
            windows = np.lib.stride_tricks.sliding_window_view(
                np.pad(v, pad, mode="reflect"), 11, axis=axis
            )
            v = np.einsum("ijk,k->ij", windows, weights)
        return v

    a = a @ np.array([0.299, 0.587, 0.114])
    b = b @ np.array([0.299, 0.587, 0.114])
    ma, mb = mean(a), mean(b)
    covariance = mean(a * b) - ma * mb
    variance = mean(a * a + b * b) - ma * ma - mb * mb
    value = (
        (2 * ma * mb + 2.55**2)
        * (2 * covariance + 7.65**2)
        / ((ma * ma + mb * mb + 2.55**2) * (variance + 7.65**2))
    )
    return np.rint(np.clip(value, -1, 1) * 1_000_000).astype(np.int32)


def measure(ref, labels, rgba, actual, boxes):
    if actual.shape != labels.shape or actual.max() > len(LABELS):
        raise ValueError("Invalid rendered part map")
    visible = rgba[:, :, 3] >= 128
    actual = np.where(visible, actual, 0)
    err = np.abs(ref.astype(np.int16) - rgba[:, :, :3]).sum(2)
    # Use exactly the same neutral surround on both sides of the silhouette.
    ssim = structure(
        np.where((labels > 0)[:, :, None], ref, 128),
        np.where(visible[:, :, None], rgba[:, :, :3], 128),
    )
    result = {}
    for part, (x, y, r, b) in boxes.items():
        owner = OWNERS.get(part, "head")
        code = LABELS.index(owner) + 1
        # For a whole part, include *all* extra projected pixels, even beyond the box.
        roi = np.s_[:, :] if part in LABELS else np.s_[y:b, x:r]
        target = labels[roi] == code
        seen = actual[roi] == code
        both = seen & target
        union = seen | target
        count = int(both.sum())
        pixels = int(union.sum())
        if not pixels or not target.any():
            raise ValueError(f"{part}: no reference support")
        rgb = int(err[roi][both].sum())
        detail = int(ssim[roi][target].sum())
        samples = int(target.sum())
        result[part] = dict(
            bounds=[x, y, r, b],
            owner=owner,
            reference_pixels=samples,
            intersection=count,
            union=pixels,
            absolute_rgb_error=rgb,
            ssim_sum_ppm=detail,
            iou=count / pixels,
            rgb=1 - rgb / (765 * count) if count else 0,
            ssim=detail / (1e6 * samples),
        )
    return result


def obligations(name, parts):
    """Emit an obligation per region, not one score for the entire face."""
    if parts.keys() != set(VISIBLE[name]):
        raise ValueError(f"{name}: missing or unexpected part evidence")
    laws = []
    failures = {}
    thresholds = []
    for k in VISIBLE[name]:
        row = parts[k]
        a, b, e, n, d = (
            row[f]
            for f in (
                "intersection",
                "union",
                "absolute_rgb_error",
                "reference_pixels",
                "ssim_sum_ppm",
            )
        )
        if any(type(x) is not int for x in (a, b, e, n, d)) or not (
            0 <= a <= n <= b <= 16_777_216
            and n >= 64
            and 0 <= e <= 765 * a
            and abs(d) <= n * 1_000_000
        ):
            raise ValueError(f"{name}.{k}: invalid counts")
        checks = {
            "iou": (a * 100 >= 95 * b, f"(>= (* 100 {a}) (* 95 {b}))"),
            "rgb": (
                a > 0 and e * 100 <= 5 * 765 * a,
                f"(and (> {a} 0) (<= (* 100 {e}) (* 3825 {a})))",
            ),
            "ssim": (d >= 950000 * n, f"(>= {d} (* 950000 {n}))"),
        }
        errors = [key for key, (ok, _) in checks.items() if not ok]
        thresholds.append("(and " + " ".join(expr for _, expr in checks.values()) + ")")
        if errors:
            failures[k] = errors
        clauses = " ".join(f"(= (= {int(ok)} 1) {expr})" for ok, expr in checks.values())
        laws.append(
            f"(defthm part-{name.replace('_', '-')}-{k.replace('_', '-')} "
            f"((n i64)) (requires (= n {n})) (and (>= n 64) {clauses}))"
        )
    return laws, failures, "(and " + " ".join(thresholds) + ")"
