"""Only synthetic registration cards are used in these tests."""

import json
import sys
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pytest
from PIL import Image, ImageDraw

from astrally.production import ai_team, automatic, host_policy, mouth_layer, supervision


@pytest.mark.parametrize("n,thickness", [(24, 3), (31, 2), (125, 3), (160, 4)])
def test_reopened_layers(tmp_path, n, thickness):
    folder = tmp_path / "layers/main"
    folder.mkdir(parents=True)
    base = Image.new("RGB", (1024, 1254), (225, 180, 160))
    y = 700 if n > 100 else 200
    ImageDraw.Draw(base).line((400 - n // 2, y, 400 + n // 2, y), fill="cyan", width=thickness)
    base.save(folder / "base.png")
    target = tmp_path / "main.png"
    mouth_layer.draw(folder / "base.png", target, portrait=n > 100, oblique=n % 2 == 1)
    assert mouth_layer.verify(tmp_path, ["main"])["status"] == "proved"
    with ZipFile(folder / "painting.ora") as f:
        assert f.namelist()[0] == "mimetype" and f.read("mimetype") == b"image/openraster"
        stack = ET.fromstring(f.read("stack.xml")).find("stack")
        assert [item.attrib["name"] for item in stack] == [
            "contact",
            "lower",
            "upper",
            "shade",
            "ground",
            "Underdrawing",
        ]
        composite = Image.new("RGBA", base.size)
        for item in reversed(stack):
            layer = Image.open(BytesIO(f.read(item.attrib["src"]))).convert("RGBA")
            composite.alpha_composite(layer, (int(item.attrib["x"]), int(item.attrib["y"])))
    with Image.open(target) as saved:
        assert composite.convert("RGB").tobytes() == saved.tobytes()
        assert not mouth_layer._guide(saved).any()
    facts = json.loads((folder / "measurement.json").read_text())
    assert len({p[1] for p in facts["points"]}) == 1
    defect = np.array(composite.convert("RGB"))
    x, y = facts["points"][1]
    defect[y + 2, x] = 0
    recipe = mouth_layer.Design.model_validate_json((folder / "mouth.json").read_text())
    with pytest.raises(ValueError, match="curved"):
        mouth_layer._measure(Image.fromarray(defect), recipe)
    Image.fromarray(defect).save(target)
    with pytest.raises(ValueError, match="composite"):
        mouth_layer.verify(tmp_path, ["main"])


def test_reject_without_new_layout(tmp_path):
    base = Image.new("RGB", (320, 480), (235, 180, 170))
    path = tmp_path / "base.png"
    for ink in (None, "#713239", "cyan"):
        if ink:
            ImageDraw.Draw(base).line((132, 180, 181, 198), fill=ink, width=2)
        base.save(path)
        with pytest.raises(mouth_layer.UnderDrawingError):
            mouth_layer.draw(path, tmp_path / "draft.png", portrait=True, oblique=False)
    assert not (tmp_path / "draft.png").exists()


def test_explicit_registration_and_no_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    monkeypatch.setattr(ai_team, "preflight", lambda: None)
    monkeypatch.setattr(ai_team, "executable", lambda: Path(sys.executable))
    monkeypatch.setattr(automatic.studio_job, "binary", lambda name: Path(sys.executable))
    project = tmp_path / "project"
    options = dict(
        task="Create an original adult character.",
        engine="character",
        humanoit="portrait",
        layered_mouth=True,
        prepare_only=True,
    )
    with pytest.raises(ValueError, match="new original"):
        automatic.produce(project, **options, sources={"front": tmp_path / "existing.png"})
    assert not project.exists()
    result = automatic.produce(project, **options)
    assert result["status"] == "plan_pinned"
    assert supervision.Plan.model_validate_json(
        (project / "job.json").read_bytes()
    ).studio.layered_mouth
    with pytest.raises(ValueError, match="Resume"):
        automatic.produce(project, layered_mouth=True)


def test_registration_drift_is_independent_of_ink_thickness(tmp_path):
    for label in ("solid", "diagonal", "split"):
        card = Image.new("RGB", (1024, 1536), (208, 172, 155))
        draw = ImageDraw.Draw(card)
        if label == "solid":
            draw.rectangle((460, 235, 493, 241), fill="cyan")
        elif label == "diagonal":
            draw.line((460, 235, 493, 241), fill="cyan", width=1)
        else:
            draw.rectangle((460, 235, 493, 237), fill="cyan")
            draw.rectangle((460, 240, 493, 241), fill="cyan")
        if label == "solid":
            spec = mouth_layer.layout(card, "a" * 64, portrait=False, oblique=True)
            painted, *_ = mouth_layer._paint(card, spec)
            assert mouth_layer._measure(painted, spec)["maximum_error"] == 0
        else:
            with pytest.raises(mouth_layer.UnderDrawingError):
                mouth_layer.layout(card, "a" * 64, portrait=False, oblique=True)


def test_corner_shadow_does_not_move_contact_axis():
    # A dark pore adjacent to the right commissure must not displace its measured minimum.
    card = Image.new("RGB", (1122, 1402), (216, 168, 148))
    draw = ImageDraw.Draw(card)
    draw.rectangle((495, 824, 652, 830), fill="cyan")
    card.putpixel((663, 828), (193, 143, 126))
    spec = mouth_layer.layout(card, "a" * 64, portrait=True, oblique=False)
    painted, *_ = mouth_layer._paint(card, spec)
    assert mouth_layer._measure(painted, spec)["maximum_error"] == 0
