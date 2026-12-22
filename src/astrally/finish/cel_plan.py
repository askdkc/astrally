"""Check the typed StandRig exposure plan before starting a scene builder."""

from functools import lru_cache
from io import BytesIO
from itertools import combinations, pairwise
from math import cos, radians, sin

import numpy as np
from PIL import Image

from astrally.scripts.cel_guard import check_overlay, shared_detail
from astrally.scripts.cel_law import measurements, prove_cels


def _project(part, key, angle, uv, size):
    x, y, w, h = part["bounds"]
    pivot = np.asarray(part.get("pivot", (0, h)))
    a = radians(angle)
    xy = (uv * (w, h) - pivot) @ np.array([[cos(a), sin(a)], [-sin(a), cos(a)]])
    xy += pivot + (x + key[1], y + key[2])
    return np.column_stack((xy * 2 / size - 1, np.zeros(len(xy)), np.ones(len(xy))))


def verify_plan(plan, files):
    @lru_cache(maxsize=2)
    def pixels(name):
        with Image.open(BytesIO(files[name]), formats=["PNG"]) as image:
            return np.asarray(image.convert("RGBA"))

    @lru_cache(maxsize=512)
    def match(a, b):
        return shared_detail(pixels(a), pixels(b))

    facts = measurements()
    parts = plan["parts"]
    # Only stepped keys are accepted. An interval holds its starting pose.
    times = sorted({k[0] for p in parts for k in p["keys"]} | {plan["frames"] + 1})
    for first, stop in pairwise(times):
        visible = []
        for part in parts:
            key = next(k for k in reversed(part["keys"]) if k[0] <= first)
            if key[3]:
                angle = next((a for f, a in reversed(part.get("angles", [])) if f <= first), 0)
                visible.append((part, key, angle))
        span = stop - first
        n = len(visible)
        facts["frames"] += span
        facts["expected_pairs"] += span * n * (n - 1) // 2
        for left, right in combinations(visible, 2):
            uv = match(left[0]["image"], right[0]["image"])
            facts["checked_pairs"] += span
            if uv is not None:
                facts["copies"] += span
                size = plan["size"]
                check_overlay(
                    _project(*left, uv[0], size),
                    _project(*right, uv[1], size),
                    size,
                    (left[0]["id"], right[0]["id"]),
                    first,
                )
    return prove_cels(facts, plan["frames"])
