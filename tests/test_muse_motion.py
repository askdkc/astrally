"""Regression tests for held, shifted, untracked and overactive Muse motion."""
import json
from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from astrally.production.muse_motion import review

_EXAMPLES = Path(__file__).resolve().parents[1]/"examples"/"muse-motion"
PICTURE = run_path(str(_EXAMPLES/"make_observations.py"))["picture"]


@pytest.fixture
def spec():
    return json.loads((_EXAMPLES/"review.json").read_text())


def _pictures(opens=()):
    return [PICTURE(i, 10 if i in opens else 0) for i in range(24)]


def test_independent_extra_and_frozen_hair(spec):
    hair, lips = review(spec, _pictures((3, 6, 11, 15, 20)))["checks"]
    assert hair["codes"] == ["HAIR_FROZEN"]
    assert lips["codes"] == ["LIP_OVERACTIVE"]
    assert lips["evidence"]["extra"] == 3
    for check in hair, lips:
        repair = check["repair"]
        assert repair["brief"]["interval"] == ["0", "1"]
        assert repair["packet"]["shot"]["change"] == [check["feature"]]
        assert repair["packet"]["human_final_approval"] == "pending"


def test_planned_holds_normal_mouth_and_frozen_mouth(spec):
    spec["checks"][0]["expect_motion"] = False
    assert [r["codes"] for r in review(spec, _pictures((6, 15)))["checks"]] == [[], []]
    assert review(spec, _pictures())["checks"][1]["codes"] == ["LIP_FROZEN"]


def test_lost_mouth_or_unavailable_timing_never_suggests_repair(spec):
    frames = _pictures((3, 6, 11, 15, 20))
    frames[10]["marks"]["upper"] = None
    hair, lips = review(spec, frames)["checks"]
    assert hair["codes"] == ["HAIR_FROZEN"]
    assert lips["status"] == "review_required"
    assert "repair" not in lips
    spec["checks"][1].pop("guide")
    result = review(spec, _pictures())["checks"][1]
    assert "no timed dialogue" in result["evidence"]["reason"]
    assert "repair" not in result


def test_clock_holes_cuts_and_anchor_failure(spec):
    pictures = _pictures()
    missing = deepcopy(pictures)
    del missing[10]
    with pytest.raises(ValueError, match="dense"):
        review(spec, missing)
    pictures[4]["anchors"] = None
    assert all(r["evidence"]["reason"] == "unobserved head" for r in review(spec, pictures)["checks"])
    spec["cut_ordinals"] = [4]
    assert all("edit boundary" in r["evidence"]["reason"] for r in review(spec, pictures)["checks"])


def test_shifted_not_fast_and_moving_hair(spec):
    pictures = _pictures((8, 17))
    for row in pictures:
        row["marks"]["tip"][1] += row["ordinal"] * .4
    hair, lips = review(spec, pictures)["checks"]
    assert "HAIR_FROZEN" not in hair["codes"]
    assert lips["codes"] == ["LIP_TIMING_OFFSET"]
    assert lips["evidence"]["lags"] == ["1/12", "1/12"]


def test_protected_composite_cannot_touch_locked_pixels():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from astrally.finish.local_patch import protected_patch

    base = np.zeros((20, 20, 3), dtype=np.uint8)
    donor = np.full_like(base, 255)
    outline = np.array([[3, 3], [15, 3], [15, 15], [3, 15]], np.int32)
    allowed = np.zeros((20, 20), dtype=bool)
    allowed[3:15, 3:15] = True
    locked = np.zeros_like(allowed)
    locked[7:10, 7:10] = True
    result = protected_patch(base, donor, [(2, [outline])], allowed=allowed, protected=locked)
    assert not result[~allowed | locked].any()
    assert result[5, 5].min() == 255


def test_seeded_flow_translation_and_lost_marker():
    np = pytest.importorskip("numpy")
    cv = pytest.importorskip("cv2")
    from astrally.production.muse_tracking import _follow, _patch
    a = np.zeros((64, 64), dtype=np.uint8)
    a[26:35, 28:36] = np.random.default_rng(7).integers(1, 255, size=(9, 8), dtype=np.uint8)
    p = [31, 31]
    template = _patch(p, a, cv)
    b = np.roll(a, 2, axis=1)
    kept = _follow(a, b, {"tip": p}, {"tip": template}, cv, np)
    assert tuple(kept["tip"]) == pytest.approx((33, 31), abs=.1)
    lost = _follow(a, np.zeros_like(a), {"tip": p}, {"tip": template}, cv, np)
    assert lost == {}


def test_source_bound_observations_and_unattested_source(spec):
    spec["source_sha256"] = "known"
    with pytest.raises(ValueError, match="source-bound"):
        review(spec, _pictures())
    obs = {"version":"astrally.muse-observations/1", "source_sha256":"wrong",
           "end_pts":"1", "frames":_pictures(), "cut_ordinals":[]}
    with pytest.raises(ValueError, match="source or clock"):
        review(spec, obs)
    obs["source_sha256"] = "known"
    assert review(spec, obs)["frames"] == 24
