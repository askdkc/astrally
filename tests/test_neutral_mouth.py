"""Synthetic studio reviews exercise the gate without creating character artwork."""

import json
from types import SimpleNamespace

import pytest
from PIL import Image

from astrally.production import studio_master as studio


def judge(tmp_path, monkeypatch, *, heights=(386, 387, 387), angle="front", veto=None):
    images = {}
    for i, name in enumerate(studio.PAIRS):
        images[name] = tmp_path / (name + ".png")
        Image.new("RGB", (649, 641), (i, 44, 22)).save(images[name])
    marks = dict(
        top_y=5,
        chin_y=463,
        neck_base_y=535,
        face_x=[182, 490],
        shoulder_x=[42, 610],
        mouth=[[312, 387], [348, 387], [384, 387]],
    )
    pair = dict(front=marks.copy(), three_quarter=marks.copy(), oblique="front_right")
    if heights is None:
        del pair[angle]["mouth"]
    else:
        pair[angle]["mouth"] = [[x, y] for x, y in zip((312, 348, 384), heights, strict=True)]

    def ask(role, prompt, data, refs, schema):
        assert studio.NEUTRAL in prompt and studio.CHECK_MOUTH in prompt
        if role == "art_director":
            assert "mouth" in data["portrait_schema"]["$defs"]["NeutralMarks"]["required"]
            return dict(
                selected="a",
                a="one",
                b="two",
                portrait=json.dumps(pair),
                **dict.fromkeys(studio.CRITERIA, "test"),
            )
        assert role == "reviewer"
        return dict(
            a="pass",
            b="pass",
            observations="test",
            neutral_mouth={k: "revise" if k == veto else "pass" for k in studio.PAIRS},
        )

    monkeypatch.setattr(studio.ai_team, "ask", ask)
    return studio._judge(SimpleNamespace(task="test"), tmp_path, images, [])


@pytest.mark.parametrize("angle", ["front", "three_quarter"])
@pytest.mark.parametrize(
    "heights",
    [(386, 387, 381), (381, 387, 386), (381, 387, 381), (386, 387, 388), (387, 387, 389), None],
)
def test_no_master_for_raised_or_missing_mouth(tmp_path, monkeypatch, angle, heights):
    assert not judge(tmp_path, monkeypatch, heights=heights, angle=angle)
    assert not (tmp_path / "master.json").exists()
    if heights:
        assert f"{angle}.reference.mouth" in (tmp_path / "portrait-rejection.json").read_text()


def test_qa_can_reject_even_when_points_are_level(tmp_path, monkeypatch):
    assert not judge(tmp_path, monkeypatch, veto="a_three_quarter")
    assert not (tmp_path / "master.json").exists()


def test_one_pixel_sampling_tolerance_and_unselected_veto(tmp_path, monkeypatch):
    assert judge(tmp_path, monkeypatch, veto="b_front")
    proof = json.loads((tmp_path / "portrait-proof.json").read_text())
    assert proof["status"] == "proved"
    assert proof["measurements"]["front"]["reference"]["mouth"][0] == [312, 386]
