"""Analytic multi-view fixture. No renderer or fitted mesh supplies the masks."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def create(folder, *, eight=False):
    folder.mkdir(parents=True, exist_ok=False)
    views = []
    cameras = [("front", 0), ("side", 90)]
    if eight:
        cameras.extend((f"yaw{angle}", angle) for angle in range(45, 360, 45) if angle != 90)
    else:
        cameras.append(("oblique", 37))
    for name, yaw in cameras:
        angle = np.deg2rad(yaw)
        c, s = np.cos(angle), np.sin(angle)
        locks = {}
        for index, lock in enumerate(("left", "middle", "right")):
            k = index - 1
            v, u = np.ogrid[:512, :512]
            t = (v - 32) / (390 + 45 * (1 - abs(k)))
            x = k * (40 + 86 * np.sin(2.3 * t)) + 22 * np.sin(t * 5)
            z = 68 * np.sin(t * 3 + k * 0.7) + k * 36
            taper = (0.65 + 0.48 * np.sin(t * 3)) * (1 - 0.96 * t**5)
            width = np.hypot(c * 52, s * 34) * taper
            mask = (abs(u - 256 - (x * c - z * s)) <= width) & (t >= 0) & (t <= 1)
            file = f"{name}-{lock}.png"
            if not cv2.imwrite(str(folder / file), mask.astype(np.uint8) * 255):
                raise OSError(file)
            locks[lock] = {"image": file}
        views.append(
            dict(
                id=name,
                yaw_deg=yaw,
                px_per_m=2000,
                origin_px=[256, 32],
                holdout=name not in ("front", "side"),
                locks=locks,
            )
        )
    path = folder / "views.json"
    path.write_text(
        json.dumps(dict(version="astrally.hair-views/1", diagnostic=True, views=views), indent=2)
        + "\n"
    )
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--eight", action="store_true", help="Check six held-out angles")
    args = parser.parse_args()
    create(args.folder, eight=args.eight)
