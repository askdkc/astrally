"""Pack the default gait-motion-lab exports after its upstream checks. See GaitReferences.md."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path

UPSTREAM = "https://github.com/na-bey/gait-motion-lab/tree/ff9599b90a14a932f018c80e59bf910113df4df5"


def sample(frame):
    """Keep SI mechanics and rigid sole anchors, omitting muscle and display geometry."""
    d, p, angles = frame["d"], frame["p"], frame["a"]

    def point(key):
        return [v / 1000 for v in p[key]]

    def vector(key):
        return [d[key + axis] for axis in "xyz"]

    def cop(prefix):
        x, z = d[prefix + "cop_x"], d[prefix + "cop_z"]
        if (x is None) != (z is None):
            raise ValueError("Partial center of pressure")
        return None if x is None else [x, 0, z]

    def foot(side):
        prefix = side + "_"
        return dict(
            contact=bool(d[prefix + "contact"]),
            grf_n=vector(prefix + "F"),
            cop_m=cop(prefix),
            heel_m=point("heel." + side),
            ball_m=point("toe." + side),
            toe_m=point("toe." + side + "_end"),
            knee_deg=angles[prefix + "knee"],
            mtp_deg=angles[prefix + "mtp"],
        )

    return dict(
        pelvis_m=point("hips"),
        segment_com_m=vector("body_"),
        reference_com_m=vector("ref_"),
        cop_m=cop(""),
        left=foot("L"),
        right=foot("R"),
    )


def pack(folder, output):
    clips = {}
    for clip in json.loads((folder / "data.json").read_text(encoding="utf-8"))["clips"]:
        name = clip["id"]
        frames = clip["frames"]
        bvh = (folder / f"{name}.bvh").read_text(encoding="ascii")
        header, motion = bvh.split("\nMOTION\n")
        count, clock, *rows = motion.splitlines()
        if (
            clip["fps"] != 60
            or count != f"Frames: {len(frames)}"
            or float(clock.removeprefix("Frame Time: ")) != 1 / 60
            or len(rows) != len(frames)
            or header.count("JOINT ") != 28
            or "CHANNELS 6 Xposition Yposition Zposition" not in header
            or any(len(row.split()) != 90 for row in rows)
            or any(f["d"]["frame0"] != i for i, f in enumerate(frames))
        ):
            raise ValueError(f"Unexpected gait timeline or hierarchy for {name}")
        clips[name] = {
            **{k: clip[k] for k in ("mode", "fps", "speed_m_s", "step_cm", "mass_kg", "heel_cm")},
            "hierarchy": header,
            "rows": rows,
            "samples": [sample(f) for f in frames],
        }
    raw = json.dumps(
        dict(source=UPSTREAM, clips=clips), allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()
    output.write_bytes(gzip.compress(raw, mtime=0))
    print("Uncompressed SHA-256", hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pack(args.folder, args.output)
