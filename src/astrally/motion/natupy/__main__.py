"""Command line: CSV of thorax input -> CSV of displacements in millimetres. No display needed."""

import argparse
import csv
import sys
from contextlib import nullcontext

from .model import CONDITIONS, POINTS, VOLUMES_ML, SwayModel

COLUMNS = ["t", "fx", "fy", "fz", "wx", "wy", "wz", "ax", "ay", "az", "p"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="natupy", description=__doc__)
    ap.add_argument("input", help="CSV with the header " + ",".join(COLUMNS) + " (use - for stdin)")
    ap.add_argument("-o", "--output", default="-", help="output CSV (default: stdout)")
    ap.add_argument(
        "--volume",
        type=float,
        required=True,
        help="mL of one breast (largest 984.55), one of " + ", ".join(f"{v:g}" for v in VOLUMES_ML),
    )
    ap.add_argument("--condition", choices=CONDITIONS, default="none")
    ap.add_argument("--side", choices=("L", "R"), default="L")
    ap.add_argument(
        "--softness", type=float, default=1.0, help="1 (standard) to 2: larger = stronger sway"
    )
    ap.add_argument(
        "--damping",
        type=float,
        default=1.0,
        help="1 (standard) down to 0.25: smaller = longer sway",
    )
    ap.add_argument(
        "--adult", action="store_true", help="required: confirms that the body is an adult"
    )
    a = ap.parse_args(argv)
    try:
        model = SwayModel(
            a.volume,
            a.condition,
            adult=a.adult,
            side=a.side,
            softness=a.softness,
            damping=a.damping,
        )
        with (
            nullcontext(sys.stdin)
            if a.input == "-"
            else open(a.input, encoding="utf-8-sig", newline="")
        ) as f:
            rows = list(csv.DictReader(f))
        if len(rows) < 2 or not set(COLUMNS) <= set(rows[0]):
            raise ValueError(
                "the input needs at least two rows and the columns " + ",".join(COLUMNS)
            )
        data = [[float(r[k]) for k in COLUMNS] for r in rows]
        out, last = [], None
        for t, *drive, p in data:
            dt = data[1][0] - t if last is None else t - last
            moved = model.step(dt, drive, p)
            out.append([f"{t:.9g}"] + [f"{1000 * x:.6f}" for k in POINTS for x in moved[k]])
            last = t
    except (ValueError, TypeError, OSError) as e:
        ap.exit(2, f"natupy: {e}\n")
    with (
        nullcontext(sys.stdout)
        if a.output == "-"
        else open(a.output, "w", encoding="utf-8", newline="")
    ) as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["t"] + [f"{k}_{x}_mm" for k in POINTS for x in "xyz"])
        w.writerows(out)


if __name__ == "__main__":
    main()
