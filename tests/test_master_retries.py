"""Signed synthetic proposals exercise replay and visual vetoes without a production job."""

import json
from types import SimpleNamespace

import pytest
from PIL import Image
from test_character_supervision import complete_session

from astrally.production import ai_team, host_policy, resource_review
from astrally.production import studio_master as studio


@pytest.fixture
def trials(tmp_path, monkeypatch):
    root = tmp_path / "history"
    root.mkdir()
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "account/registry.json")
    key = ai_team.signing_key().public_key().public_bytes_raw().hex()
    plan = SimpleNamespace(
        task="synthetic",
        references={},
        views={},
        review_key=key,
        studio=SimpleNamespace(humanoit="portrait"),
    )
    state = SimpleNamespace(
        count=0,
        reject=1,
        omit=False,
        repeat=False,
        veto=None,
        drift=False,
        studio=plan.studio,
        missing_mark=False,
    )

    async def connect(directory, profile):
        return {"fixture": True}

    def ask(role, prompt, data, guides, schema, *, illustration=None):
        sources = [p for _, p in guides]
        if role == "designer":
            layered = getattr(plan.studio, "layered_mouth", False)
            work = illustration.parents[2] if layered else illustration.parent
            assert all(p.parent == work for p in sources)
            index = state.count % 8 if state.repeat else state.count
            image = Image.new("RGB", (192, 256), (119, 12 + index, 36))
            image.putpixel((3, 3), (255, 255, 255))
            if layered and not state.missing_mark:
                assert illustration.name == "base.png" and "#00ffff" in prompt
                y = 110 if illustration.parent.name in studio.DETAILS else 36
                width = 36 if y == 110 else 14
                for x in range(96 - width // 2, 96 + width // 2):
                    image.putpixel((x, y), (0, 255, 255))
            image.save(illustration)
            state.count += 1
            answer = {"description": "synthetic"}
        else:
            assert {p.stem for p in sources if p.name != "contact-review.png"} == set(
                studio.PAIRS + studio.DETAILS
            )
            if getattr(plan.studio, "layered_mouth", False):
                assert len(sources) == 16 and all(p.is_file() for p in sources)
            if state.omit:
                sources[-1] = sources[0]
            if role == "art_director":
                marks = dict(
                    top_y=5,
                    chin_y=133,
                    neck_base_y=151,
                    face_x=[52, 148],
                    shoulder_x=[20, 175],
                    mouth=[[73, 110], [100, 110], [121, 110]],
                )
                pair = dict(front=marks, three_quarter=marks, oblique="front_left")
                answer = dict(
                    selected="reject" if state.count <= 8 * state.reject else "a",
                    a="fixture A",
                    b="fixture B",
                    portrait=json.dumps(pair),
                    **dict.fromkeys(studio.CRITERIA, "synthetic"),
                )
                if state.drift:
                    marks["mouth"][0][1] = 115
                answer["detail_portrait"] = json.dumps(pair)
            else:
                assert role == "reviewer"
                answer = dict(
                    a="pass",
                    b="pass",
                    observations="fixture",
                    neutral_mouth={
                        k: "revise" if k == state.veto else "pass" for k in data["views"]
                    },
                )
        complete_session(role, answer, sources)
        return answer

    monkeypatch.setattr(studio.studio_character, "_connect", connect)
    monkeypatch.setattr(ai_team, "ask", ask)
    monkeypatch.setattr(studio.character_standard, "profiles", lambda: {})
    monkeypatch.setattr(studio.character_standard, "handoff", lambda: {})

    def run(budget):
        return studio.prepare(
            root,
            tmp_path,
            plan,
            {"test": 1},
            resource_review.inputs(tmp_path),
            lambda: None,
            budget=budget,
        )

    return root, run, state


@pytest.mark.parametrize("resume", [True, False])
def test_fresh_design_with_independent_portraits(trials, resume):
    root, run, state = trials
    if resume:
        result = run(1)
        assert result["next"] == "fresh_master" and result["status"] == "pending"
        assert not (root / "master").exists()
    result = run(1 if resume else 2)
    assert result["status"] == "awaiting_sheet" and result["art_approved"] is False
    assert result["verification"]["detail"]["lispect"]["status"] == "proved"
    assert run(3) == result and state.count == 16
    (root / "rejected-master-000/work/a_front.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Unbound"):
        run(1)


def test_review_cannot_repeat_one_of_eight_images(trials):
    root, run, state = trials
    state.omit = True
    with pytest.raises(ValueError, match="Lispect rejected"):
        run(2)
    assert not (root / "master").exists()


def test_design_cannot_recycle_rejected_art(trials):
    root, run, state = trials
    state.repeat = True
    with pytest.raises(ValueError, match="Repeated visible artwork"):
        run(2)


def test_portrait_veto_and_retry_limit(trials):
    root, run, state = trials
    state.reject = 0
    state.veto = "a_three_quarter_portrait"
    with pytest.raises(ValueError, match="Independent redesign"):
        run(7)
    assert state.count == 32 and not (root / "master").exists()
    with pytest.raises(ValueError, match="Independent redesign"):
        run(7)
    assert state.count == 32


def test_failed_detail_proof_blocks_additional_generation(trials):
    root, run, state = trials
    state.reject = 0
    state.drift = True
    with pytest.raises(ValueError, match="Lispect or portrait measurement"):
        run(2)
    assert state.count == 8 and not (root / "master").exists()
    assert (root / "rejected-master-000/work/portrait-rejection.json").is_file()


def test_layered_session_replay_and_missing_mark(trials):
    root, run, state = trials
    state.studio.layered_mouth = True
    state.missing_mark = True
    assert run(1)["status"] == "pending"
    assert state.count == 1 and not (root / "master").exists()
    assert (root / "rejected-master-000/work/underdrawing-rejection.json").is_file()
    state.missing_mark = False
    state.reject = 0
    result = run(1)
    assert result["status"] == "awaiting_sheet" and run(1) == result
    work = root / "master/work"
    assert len(list(work.glob("layers/*/painting.ora"))) == 8
    assert json.loads((work / "mouth-proof.json").read_text())["status"] == "proved"
    (work / "layers/a_front/contact.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Unbound"):
        run(1)
