"""Check only the synthetic lab contract, using Astrally's measured reports."""

import json
import math
import sys
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pairs(left, right):
    # Python 3.9 on macOS lacks zip(strict=True).
    require(len(left) == len(right), "Mismatched sample counts")
    return ((value, right[i]) for i, value in enumerate(left))


def check(root):
    def read(name):
        return json.loads((root / name).read_text())

    ids = {c["id"] for c in read("probes.json")["contacts"]}
    require(len(ids) == 6, "Missing probe")
    geometry = read("geometry.json")
    base = read("before.trace.json")["samples"]
    require(len(base) == 33, "Incomplete baseline")
    for stage in ("before", "weights", "shape", "after"):
        report = read(stage + ".report.json")
        points = report["contacts"]
        require(report["breaks"] == [] and report["samples"] == 33 and report["fps"] == 192, stage)
        require(len(points) == 6 and {p["point"] for p in points} == ids, stage)
        for p in points:
            require(
                (p["first_frame"], p["last_frame"], p["samples"], p["support"])
                == (8, 24, 17, "floor"),
                p["point"],
            )
            expected = [0, 0, 0, 0] if stage == "after" else [8, 4, 3, 0]
            actual = [
                p["slip_m"],
                p["excursion_m"]["max"],
                p["normal_abs_m"]["max"],
                p["net_drift_m"],
            ]
            require(all(abs(x * 1000 - y) < 0.01 for x, y in pairs(actual, expected)), p)
        rows = read(stage + ".trace.json")["samples"]
        for i, (a, b) in enumerate(pairs(base, rows)):
            require(a["frame"] == b["frame"] == i, stage)
            for bone in ("Upper", "Lower", "Thigh", "Shin", "Foot"):
                if stage == "after" and 8 < i < 24 and bone in ("Thigh", "Shin", "Foot"):
                    continue
                q, r = a["rotations"][bone], b["rotations"][bone]
                require(min(math.dist(q, r), math.dist(q, [-x for x in r])) < 1e-6, (bone, i))
        geo = geometry[stage]
        require(geo["protected_max_mm"] <= 0.001, stage)
        expected = [
            80,
            63.24555 if stage == "before" else 80,
            56.56854 if stage in ("before", "weights") else 80,
            80,
            80,
        ]
        require(
            all(abs(x - y) < 0.01 for x, y in pairs(geo["min_diameters_mm"], expected)),
            stage,
        )
        print(
            stage,
            "worst slip / normal (mm)",
            max(p["slip_m"] for p in points) * 1000,
            max(p["normal_abs_m"]["max"] for p in points) * 1000,
        )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
