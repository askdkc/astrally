from copy import deepcopy

import pytest

from astrally.production.shot_lighting import compile_lighting, pattern_catalog


def brief():
    return dict(
        pattern="night-practical",
        narrative_focus="watch the performer",
        reference="board-A",
        targets=["performer.face"],
        protected=["set.clock"],
        motivated_by="table lamp",
        frame_kind="dialogue",
        transition="continuous",
    )


def test_common_patterns_have_different_optical_jobs():
    patterns = pattern_catalog()
    assert {
        "dialogue-close",
        "day-overcast",
        "sunset-exterior",
        "night-practical",
        "stage-live",
        "backlit-fog",
        "reflective-prop",
        "local-graze",
    } <= patterns.keys()
    assert patterns["night-practical"]["roles"] != patterns["day-overcast"]["roles"]


def test_brief_compiles_independent_evidence_and_never_approves():
    raw = brief()
    before = deepcopy(raw)
    plan = compile_lighting(raw)
    assert raw == before
    assert plan["targets"] == ["performer.face"]
    assert plan["protected"] == ["set.clock"]
    assert plan["human_approval"] == "pending"
    assert {"camera", "motion", "exposure", "display_transform", "materials"} <= set(plan["lock"])
    assert plan["pattern"]["id"] == "night-practical"
    assert "receivers" in plan["isolation_steps"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.update(protected=b["targets"]),
        lambda b: b.update(motivated_by=" "),
        lambda b: b.update(transition="guess"),
        lambda b: b.update(pattern="every-light"),
        lambda b: b.update(targets=["x", "x"]),
        lambda b: b.update(mystery="autorender"),
    ],
)
def test_ambiguous_plans_rejected(mutate):
    raw = brief()
    mutate(raw)
    with pytest.raises(ValueError):
        compile_lighting(raw)
