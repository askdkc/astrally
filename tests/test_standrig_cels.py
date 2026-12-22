import base64
import io

import pytest
from PIL import Image

from astrally.finish.standrig import prepare


def model():
    png = io.BytesIO()
    Image.new("RGBA", (4, 4), (124, 51, 32, 255)).save(png, format="PNG")
    src = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
    parts = [
        dict(id="root", name="Root", kind="group", parentId=None, visible=True, drawOrder=-10000),
        dict(
            id="eyes",
            name="Eyes",
            kind="image",
            parentId="root",
            visible=True,
            drawOrder=10,
            assetId="a",
        ),
        dict(
            id="face",
            name="Face",
            kind="image",
            parentId="root",
            visible=True,
            drawOrder=0,
            assetId="a",
        ),
    ]
    for part in parts:
        part["transform"] = dict(
            x=0, y=0, rotation=0, scaleX=1, scaleY=1, pivotX=0, pivotY=0, opacity=1
        )
    rig = dict(
        schemaVersion="0.1.0",
        name="fixture",
        parts=parts,
        stage=dict(width=16, height=12, background="transparent"),
        assets=[dict(id="a", name="paint", type="image", src=src, width=4, height=4)],
        metadata=dict(source="psd-import", importReport=dict(warnings=[], layers=[])),
        parameters=[],
        physics=dict(enabled=True, chains=[]),
    )
    return dict(format="standrig-bundle", version=1, rig=rig)


def sheet():
    return dict(
        fps="24",
        frames=3,
        cues=[
            dict(frame=2, part="eyes", visible=False),
            dict(frame=3, part="eyes", visible=True, dx=2, dy=0),
        ],
    )


def test_distinct_exposures_preserve_paint_and_back_to_front_order():
    output, assets = prepare(model(), sheet())
    assert output["size"] == [16, 12]
    assert [p["id"] for p in output["parts"]] == ["face", "eyes"]
    assert output["parts"][1]["keys"] == [[1, 0, 0, True], [2, 0, 0, False], [3, 2, 0, True]]
    assert len(assets) == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"artMesh": {}},
        {"warp": {}},
        {"blendMode": "multiply"},
        {"clippingBaseId": "face"},
        {"rasterMaskPartId": "face"},
        {"affineBinding": {}},
        {"drawOrderBinding": {}},
    ],
)
def test_reject_effects_even_on_hidden_layers(extra):
    value = model()
    value["rig"]["parts"][1].update(extra, visible=False)
    with pytest.raises(ValueError):
        prepare(value, sheet())


def test_reject_non_native_assets_and_unknown_cues():
    value = model()
    value["rig"]["assets"][0]["src"] = "file:///tmp/external.png"
    with pytest.raises(ValueError, match="embedded PNG"):
        prepare(value, sheet())
    cues = sheet()
    cues["cues"][0]["scale"] = 1.5
    with pytest.raises(ValueError, match="cue"):
        prepare(model(), cues)


def test_reject_group_effects_and_warned_draft():
    value = model()
    value["rig"]["parts"][0]["transform"]["opacity"] = 0.8
    with pytest.raises(ValueError, match="transform"):
        prepare(value, sheet())
    value = model()
    value["rig"]["metadata"]["importReport"]["warnings"] = ["paint was skipped"]
    with pytest.raises(ValueError, match="warnings"):
        prepare(value, sheet())


def test_exclusive_cel_bank_rejects_a_gap_and_double_exposure():
    draft = model()
    closed = {**draft["rig"]["parts"][1], "id": "eyes-closed", "drawOrder": 20, "visible": False}
    draft["rig"]["parts"].append(closed)
    plan = {
        "fps": "24",
        "frames": 3,
        "cues": [
            {"frame": 2, "part": "eyes", "visible": False},
            {"frame": 2, "part": "eyes-closed", "visible": True},
        ],
        "exclusive": {"blink": ["eyes", "eyes-closed"]},
    }
    assert len(prepare(draft, plan)[0]["parts"]) == 3
    for missing in (0, 1):
        cues = [row for i, row in enumerate(plan["cues"]) if i != missing]
        with pytest.raises(ValueError, match="blink.*frame 2"):
            prepare(draft, dict(plan, cues=cues))


def test_exclusive_bank_cannot_hide_a_typo():
    with pytest.raises(ValueError, match="exclusive"):
        prepare(model(), dict(sheet(), exclusive={"eye": ["eyes", "wrong"]}))


def test_stepped_exposure_sets_actual_curves_not_only_preferences():
    from types import SimpleNamespace

    from astrally.scripts.standrig_cels import step_exposures

    pts = [SimpleNamespace(interpolation="BEZIER"), SimpleNamespace(interpolation="BEZIER")]
    step_exposures([SimpleNamespace(keyframe_points=pts)])
    assert [point.interpolation for point in pts] == ["CONSTANT", "CONSTANT"]
    with pytest.raises(ValueError, match="No editable"):
        step_exposures([])


def test_planar_hinge_is_anchored_and_does_not_modify_paint_or_exposures():
    draft = model()
    base = dict(
        fps="24",
        frames=6,
        cues=[
            dict(frame=3, part="eyes", rotation_deg=20),
            dict(frame=5, part="eyes", rotation_deg=-16, dx=2),
        ],
    )
    plan, assets = prepare(draft, dict(base, pivots={"eyes": [2, 1]}))
    layer = plan["parts"][1]
    assert layer["pivot"] == [2, 1]
    assert layer["angles"] == [[1, 0], [3, 20], [5, -16]]
    assert layer["keys"] == [[1, 0, 0, True], [3, 0, 0, True], [5, 2, 0, True]]
    assert assets == prepare(draft, sheet())[1]


@pytest.mark.parametrize(
    "pivot,cue,error",
    [
        ({}, {"rotation_deg": 5}, "pivot"),
        ({"eyes": [5, 1]}, {"rotation_deg": 5}, "pivot"),
        ({"eyes": [2, -1]}, {"rotation_deg": 5}, "pivot"),
        ({"eyes": [True, 1]}, {"rotation_deg": 5}, "pivot"),
        ({"root": [2, 1]}, {"rotation_deg": 5}, "pivot"),
        ({"eyes": [2, 1]}, {"rotation_deg": True}, "angle"),
        ({"eyes": [2, 1]}, {"rotation_deg": float("nan")}, "angle"),
        ({"eyes": [2, 1]}, {"rotation_deg": 181}, "angle"),
        ({"eyes": [2, 1]}, {"rotation_deg": 5, "rotation_x": 2}, "cue"),
    ],
)
def test_hinge_rejects_missing_anchor_and_invalid_operations(pivot, cue, error):
    with pytest.raises(ValueError, match=error):
        prepare(
            model(),
            dict(fps="24", frames=4, pivots=pivot, cues=[dict(frame=2, part="eyes", **cue)]),
        )
