"""Schedule checks run on the actual Lispect program without a renderer."""

import shutil
from pathlib import Path

import pytest

from astrally import creation
from astrally.direct import shorts_workflow
from astrally.movie.project import read_json
from astrally.scripts import cel_law

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/shorts.parts.json"
requires_lispect = pytest.mark.skipif(
    not (shutil.which("lispect") and shutil.which("z3")), reason="requires Lispect and Z3"
)


def recipe(**settings):
    data = read_json(EXAMPLE)
    data["shorts"].update(settings)
    return creation.Creation.model_validate(data)


@requires_lispect
def test_loop_and_hybrid_plan_via_mcp():
    from astrally.mcp import check_file

    report = check_file(EXAMPLE)
    assert report == {"kind": "routing", **creation.plan(recipe())}
    plan = report["shorts_workflow"]
    assert plan["schedule_proof"]["status"] == "proved"
    assert plan["schedule_proof"]["obligations"] == 8
    assert plan["visual_review"] == "pending"
    assert report["parts"]["shutter"]["geometry"] == "Sculta"
    assert report["parts"]["dust"]["geometry"] == "Blender"
    assert (plan["frames"], plan["fps"], plan["rate"]) == (192, 24, 48000)
    assert plan["views"] == ["wire", "clay", "real", "anime", "final"]
    assert plan["cues"]["open"]["window"] == [191, 0, 1]
    assert plan["cues"]["settle"]["window"] == [190, 191, 0]
    assert plan["capture_frames"] == [0, 1, 71, 72, 73, 190, 191]
    assert plan["cel_pose_frames"] == [0, 0, 70, 72, 72, 190, 190]
    assert any("checkpoint" in step for step in plan["steps"])


@requires_lispect
def test_fractional_sample_boundaries_and_shared_frame():
    cues = {
        name: dict(sample=sample, part="lamp", protect="rim")
        for name, sample in [("end", 44099), ("a", 1836), ("b", 1837), ("c", 1837)]
    }
    spec = recipe(frames=24, rate=44100, cues=cues, loop=False, hybrid=False, cel_hold=1)
    del spec.parts["dust"]
    plan = creation.plan(spec)["shorts_workflow"]
    assert plan["views"] == ["wire", "clay", "final"]
    assert [cue["window"] for cue in plan["cues"].values()] == [
        [0, 1],
        [0, 1, 2],
        [0, 1, 2],
        [22, 23],
    ]
    assert plan["capture_frames"] == [0, 1, 2, 22, 23]
    assert plan["cel_pose_frames"] == plan["capture_frames"]
    assert not any("checkpoint" in step for step in plan["steps"])


@requires_lispect
@pytest.mark.parametrize("lite", [[960, 544], [1920, 1080], [2560, 1440]])
def test_lispect_rejects_mismatched_tiers(lite):
    with pytest.raises(ValueError, match="Lispect rejected shorts"):
        creation.plan(recipe(lite=lite))


@requires_lispect
@pytest.mark.parametrize("window", ["70 71 72", "71 72 74", "0 72 73"])
def test_lispect_rejects_wrong_cue_or_neighbors(window):
    law = Path(shorts_workflow.__file__).with_suffix(".lisp").read_text()
    claim = (
        "(defthm wrong-window ((n i64)) (requires (= n 192)) "
        f"(review-window 144000 24 48000 n true {window}))"
    )
    with pytest.raises(ValueError, match="Lispect rejected"):
        cel_law.verify_program(law + claim, 4, subject="wrong window")


@requires_lispect
def test_lispect_rejects_cel_advanced_on_a_hold():
    law = Path(shorts_workflow.__file__).with_suffix(".lisp").read_text()
    claim = "(defthm early-pose ((f i64)) (requires (= f 71)) (cel-exposure f 2 36 72))"
    with pytest.raises(ValueError, match="Lispect rejected"):
        cel_law.verify_program(law + claim, 4, subject="early pose")


def test_invalid_inputs_and_no_silent_fallback(monkeypatch):
    with pytest.raises(ValueError, match="outside the cut"):
        creation.plan(recipe(frames=191))
    with pytest.raises(ValueError, match="assigned 3D part"):
        creation.plan(recipe(cues={"cue": dict(sample=0, part="missing", protect="rim")}))
    with pytest.raises(ValueError):
        recipe(fps=True)
    monkeypatch.setattr(cel_law, "tool_path", lambda: "/unavailable")
    with pytest.raises(ValueError, match="Lispect and Z3"):
        creation.plan(recipe())
    original = read_json(EXAMPLE)
    original.pop("shorts")
    assert "shorts_workflow" not in creation.plan(creation.Creation.model_validate(original))
