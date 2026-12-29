"""Measure registered costume comparison and in-memory output review separately."""

import io
import json
import statistics
import timeit
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from astrally.production import opencv_accel
from astrally.production.output_check import digest, review_still


def png(image):
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def median_ms(action):
    action()
    return round(statistics.median(timeit.repeat(action, repeat=21, number=1)) * 1000, 4)


def main():
    path = Path(__file__).resolve().parents[1] / "examples/costume/fit-ref.png"
    image = Image.open(path).convert("RGBA").resize((1920, 1080), Image.Resampling.NEAREST)
    reference = png(image)
    a = np.asarray(image)
    b = a.copy()
    b[400, 1200, 0] ^= 1
    candidate = png(Image.fromarray(b))
    box = [0, 0, *image.size]
    spec = json.dumps(
        {
            "cut": "test",
            "phase": "test",
            "producer": "bench",
            "stage": "finished_still",
            "standard": "hand_cel",
            "pose_reference": {"id": "pose", "version": "1"},
            "production_reference": {"id": "chart", "version": "1", "sha256": digest(reference)},
            "costume_regions": {"chart": {"reference": box, "candidate": box}},
        }
    ).encode()

    def compare():
        return opencv_accel.costume_diff(a, b)

    def review():
        return review_still(candidate, spec, None, reference)

    expected = (1, [1200, 400, 1201, 401])
    assert compare()[:2] == expected and review()["status"] == "revise"
    print(compare()[2], "diff ms", median_ms(compare), "review ms", median_ms(review))
    with patch.object(opencv_accel, "_library", return_value=None):
        assert compare()[:2] == expected
        print("numpy diff ms", median_ms(compare))


if __name__ == "__main__":
    main()
