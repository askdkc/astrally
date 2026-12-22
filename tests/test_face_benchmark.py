"""The two-view diagnostic is separate from production likeness approval."""

import runpy
from pathlib import Path

import pytest
from PIL import Image

from astrally.movie.project import sha256

BENCH = runpy.run_path(str(Path(__file__).parents[1] / "tools/benchmark_face.py"))


def test_fixed_reference_pair_is_present_and_distinct():
    assert BENCH["ANGLES"] == {"front": 0, "oblique": -38}
    assert BENCH["ANGLES"].keys() == BENCH["PINS"].keys()
    assert len(set(BENCH["PINS"].values())) == 2
    for name, pin in BENCH["PINS"].items():
        path = BENCH["REFERENCE"] / f"{name}.png"
        assert sha256(path) == pin
        with Image.open(path) as image:
            assert image.size == (768, 1024)
            image.verify()


def test_portrait_ratios_keep_horizontal_and_vertical_units_consistent():
    marks = {
        "image_left": [0.25, 0.3, 0.1, 0.03],
        "image_right": [0.65, 0.3, 0.1, 0.06],
        "mouth": [0.45, 0.6, 0.2],
        "lips": [0.45, 0.6, 0.2, 0.06],
        "nose": [0.45, 0.45, 0.12, 0.12],
        "contour": [0.45, 0.45, 0.6, 0.6],
    }
    assert BENCH["ratios"](marks) == {
        "left_eye_height": 10,
        "right_eye_height": 20,
        "nose_width": 30,
        "eye_to_nose_base": 70,
        "mouth_width": 50,
        "lip_height": 20,
        "eye_to_mouth": 100,
        "eye_to_chin": 150,
    }
    marks["image_right"] = marks["image_left"]
    with pytest.raises(ValueError, match="separated eyes"):
        BENCH["ratios"](marks)
