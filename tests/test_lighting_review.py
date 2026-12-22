from copy import deepcopy
from hashlib import sha256

import pytest
from PIL import Image

from astrally.production.lighting_review import review_lighting


def proof(tmp_path):
    def asset(name, values, mode):
        path = tmp_path / name
        pic = Image.new(mode, (4, 2))
        pic.putdata(values)
        pic.save(path)
        return dict(file=name, sha256=sha256(path.read_bytes()).hexdigest())

    state = dict(
        camera="same",
        motion="same",
        materials="same",
        exposure=0.0,
        display_transform="sRGB",
        editable_scene="same",
    )
    a = asset("before.png", [(40, 40, 40)] * 8, "RGB")
    b = asset("after.png", [(64, 64, 64)] * 4 + [(40, 40, 40)] * 4, "RGB")
    c = asset("spill.png", [(64, 64, 64)] * 5 + [(40, 40, 40)] * 3, "RGB")
    t = asset("target.png", [255] * 4 + [0] * 4, "L")
    p = asset("protect.png", [0] * 4 + [255] * 4, "L")
    return dict(
        version="astrally.lighting-review/1",
        fps="24",
        frame_count=2,
        brief=dict(
            pattern="local-graze",
            narrative_focus="ridge",
            reference="board-A",
            targets=["stone"],
            protected=["bell"],
            motivated_by="sun",
            frame_kind="establishing",
            transition="continuous",
        ),
        target_checks={
            "stone": dict(direction="brighter", min_codes=8, quantile=0.5, max_step_codes=4)
        },
        protected_checks={"bell": dict(max_rgb_codes=0)},
        rows=[
            dict(
                index=i,
                pts=tick,
                baseline=a,
                candidate=b,
                baseline_state=deepcopy(state),
                candidate_state=deepcopy(state),
                masks={"stone": t, "bell": p},
            )
            for i, tick in enumerate(("0", "1/24"))
        ],
    ), c


def test_gate_and_director_stays_pending(tmp_path):
    doc, _ = proof(tmp_path)
    a = review_lighting(doc, tmp_path)
    assert a["status"] == "review_required"
    assert a["frames_checked"] == 2
    assert a["human_approval"] == "pending"


@pytest.mark.parametrize("fault", ["lost", "clock", "exposure", "mask", "overlap", "digest"])
def test_untrustworthy_inputs(tmp_path, fault):
    doc, _ = proof(tmp_path)
    if fault == "lost":
        doc["rows"].pop()
    elif fault == "clock":
        doc["rows"][-1]["pts"] = "1/30"
    elif fault == "exposure":
        doc["rows"][-1]["candidate_state"]["exposure"] = 0.5
    elif fault == "mask":
        doc["rows"][-1]["masks"].pop("stone")
    elif fault == "overlap":
        doc["rows"][-1]["masks"]["stone"] = doc["rows"][-1]["masks"]["bell"]
    else:
        doc["rows"][-1]["candidate"]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        review_lighting(doc, tmp_path)


def test_one_protected_pixel_is_not_hidden_by_average(tmp_path):
    doc, bad = proof(tmp_path)
    doc["rows"][1]["candidate"] = bad
    r = review_lighting(doc, tmp_path)
    assert r["status"] == "blocked"
    assert [(v["index"], v["check"]) for v in r["findings"]] == [(1, "protected_spill")]


def test_one_missing_effect_and_flash_block_the_cut(tmp_path):
    doc, _ = proof(tmp_path)
    doc["rows"][1]["candidate"] = doc["rows"][1]["baseline"]
    r = review_lighting(doc, tmp_path)
    assert r["status"] == "blocked"
    assert {v["check"] for v in r["findings"]} == {"target_effect", "continuity"}


def test_visibility_checks_lost_region_before_color(tmp_path):
    from astrally.production.lighting_visibility import review_visibility

    doc, _ = proof(tmp_path)
    mask = doc["rows"][0]["masks"]["bell"]
    clipped = tmp_path / "clipped.png"
    img = Image.new("L", (4, 2))
    img.putdata([0] * 7 + [255])
    img.save(clipped)
    c = dict(file=clipped.name, sha256=sha256(clipped.read_bytes()).hexdigest())
    x = dict(
        version="astrally.lighting-visibility/1",
        fps="24",
        frame_count=2,
        comparisons={"bell": 0.0},
        rows=[
            dict(index=0, pts="0", baseline={"bell": mask}, candidate={"bell": mask}),
            dict(index=1, pts="1/24", baseline={"bell": mask}, candidate={"bell": c}),
        ],
    )
    o = review_visibility(x, tmp_path)
    assert o["status"] == "blocked"
    assert o["findings"] == [
        dict(
            index=1, region="bell", lost_pixels=3, protected_pixels=4, lost_fraction=0.75, limit=0.0
        )
    ]


def test_flattened_face_can_brighten_but_is_not_good_lighting(tmp_path):
    doc, _ = proof(tmp_path)

    def png(name, mode, data):
        p = tmp_path / name
        im = Image.new(mode, (4, 2))
        im.putdata(data)
        im.save(p)
        return dict(file=name, sha256=sha256(p.read_bytes()).hexdigest())

    lamps = {
        "window-cheek": png("key.png", "L", [255, 255, 0, 0, 0, 0, 0, 0]),
        "far-cheek": png("side.png", "L", [0, 0, 255, 255, 0, 0, 0, 0]),
    }
    a = png("shape-a.png", "RGB", [(54,) * 3] * 2 + [(27,) * 3] * 2 + [(40,) * 3] * 4)
    flat = png("shape-flat.png", "RGB", [(76,) * 3] * 4 + [(40,) * 3] * 4)
    good = png("shape-good.png", "RGB", [(86,) * 3] * 2 + [(46,) * 3] * 2 + [(40,) * 3] * 4)
    for row in doc["rows"]:
        row.update(baseline=a, candidate=flat)
    assert review_lighting(doc, tmp_path)["status"] == "review_required"
    doc["shape_checks"] = {
        "cheek volumes": dict(
            target="stone",
            key="window-cheek",
            shadow="far-cheek",
            minimum_gap_codes=19,
            minimum_gain_codes=0,
        )
    }
    for row in doc["rows"]:
        row["shape_masks"] = lamps.copy()
    result = review_lighting(doc, tmp_path)
    assert result["status"] == "blocked"
    assert {f["check"] for f in result["findings"]} == {"shape_gap", "shape_regression"}
    for row in doc["rows"]:
        row["candidate"] = good
    assert review_lighting(doc, tmp_path)["status"] == "review_required"
    doc["rows"][1]["shape_masks"]["window-cheek"] = doc["rows"][1]["masks"]["bell"]
    with pytest.raises(ValueError, match="Shape mask"):
        review_lighting(doc, tmp_path)


@pytest.mark.parametrize(
    "check",
    [
        {"target": "bell", "key": "light", "shadow": "shade", "minimum_gap_codes": 10},
        {"target": "stone", "key": "light", "shadow": "light", "minimum_gap_codes": 10},
        {"target": "stone", "key": "light", "shadow": "shade", "minimum_gap_codes": 0},
    ],
)
def test_shape_must_use_distinct_parts_of_declared_target(tmp_path, check):
    doc, _ = proof(tmp_path)
    doc["shape_checks"] = {"sculpt": check}
    with pytest.raises(ValueError):
        review_lighting(doc, tmp_path)
