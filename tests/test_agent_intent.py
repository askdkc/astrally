"""Actual dialogue failures must not reach a drawing/generation process."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

QUESTION = "how the fuck those 4 fingers connect to the hand? Can you clearly explain without breaking any physical universe rules?"
CORRECTION = "相手の右手を左手で掴んでいるこの状態でどうやって左手の指がここに見えるんだ？"
LINE = "まずは線画を出して確認取れ"
ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    from astrally.production.host_policy import gateway_required

    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    if gateway_required() and args[0] == "run":
        blocked = subprocess.run(
            [sys.executable, "-m", "astrally.cli", "agent", *args],
            cwd=ROOT, env=env, text=True, capture_output=True, timeout=20,
        )
        assert blocked.returncode == 2 and "Lispect gateway" in blocked.stderr
        args = ("preflight", *args[1:args.index("--")])
    return subprocess.run([sys.executable, "-m", "astrally.cli", "agent", *args],
                          cwd=ROOT, env=env, text=True, capture_output=True, timeout=20)


@pytest.mark.parametrize("raw", [QUESTION, CORRECTION, "Why are all four tips visible?", "指はどこから出ているのか"])
def test_questions_never_start_the_handoff_process(tmp_path, raw):
    marker = tmp_path / "ran"
    script = "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()"
    r = cli("run", "--task", raw, "--", sys.executable, "-c", script, str(marker))
    assert not marker.exists(), "a question reached the creative process as an instruction"
    assert r.returncode == 3
    assert json.loads(r.stdout)["status"] == "inspect_only"


def test_clarification_never_starts_the_handoff_process(tmp_path):
    marker = tmp_path / "ran"
    r = cli("run", "--task", "ここを直して",
            "--", sys.executable, "-c", f"open({str(marker)!r},'w').close()")
    assert not marker.exists(), "it changed an ungrounded target"
    assert r.returncode == 3
    response = json.loads(r.stdout)
    assert response["status"] == "clarification_required"
    assert response["question"]


def test_line_only_preserves_exact_words_and_review_gate():
    raw = " まずは線画を出して確認取れ。 "
    r = cli("run", "--task", raw, "--target", "A05 f813", "--",
            sys.executable, "-c", "import sys; print(sys.stdin.read())")
    assert r.returncode == 0, r.stderr
    result = json.loads(r.stdout)
    assert result["task"] == raw
    guard = result.get("intent_guard", result)
    assert guard["task"] == raw
    assert guard["operation"] == "line-art"
    assert guard["review_required"] is True


def test_pending_review_cannot_dispatch_followup_color(tmp_path):
    marker = tmp_path / "ran"
    r = cli("run", "--task", "この線画を彩色して", "--prior-task", LINE, "--operation", "color",
            "--target", "A05 f813 / ink-01", "--", sys.executable, "-c",
            f"open({str(marker)!r},'w').close()")
    assert not marker.exists()
    assert r.returncode == 3
    assert json.loads(r.stdout)["reason"] == "line_art_approval_pending"


@pytest.mark.parametrize(("task", "kwargs", "expected"), [
    (QUESTION, {}, "inspect_only"),
    (QUESTION, {"operation": "line-art", "target": "A05"}, "clarification_required"),
    ("why did the nose move while she turns?", {}, "inspect_only"),
    ("Explain why the sleeve intersects the hand.", {}, "inspect_only"),
    ("指がここからどうつながるか説明して", {}, "inspect_only"),
    ("Where are the fingers coming from? Then redraw.", {}, "clarification_required"),
    ("ここを修正して", {"target": "C06 / frame 1040"}, "ready"),
    ("Can you fix this sleeve?", {"target": "A05"}, "ready"),
    ("背景の照明を直してくれる？", {}, "ready"),
    ("この手は直して、指が見える", {"target": "A05"}, "clarification_required"),
    ("直して", {}, "clarification_required"),
    ("このまま進めて", {}, "clarification_required"),
    ("これでOK。", {"operation": "replace"}, "inspect_only"),
    ("Create a storyboard showing why the protagonist leaves", {}, "ready"),
    ("Create a line drawing only.", {"operation": "animation"}, "clarification_required"),
    ("Create a line drawing only.", {}, "ready"),
    ("Render the revised hand model", {"operation": "color", "prior_task": LINE}, "clarification_required"),
    ("線画だけ出して", {"operation": "replace"}, "clarification_required"),
    ("このカットの色を調整して", {"target": "A05", "operation": "color"}, "ready"),
    ("Show four fingers clearly", {"operation": "line-art"}, "ready"),
    ("How should those four fingers appear?", {"operation": "replace"}, "clarification_required"),
    ("Do the work", {"prior_task": LINE}, "clarification_required"),
    ("Create an eight-view layout and grade the background", {}, "ready"),
    ("Create a Japanese hand-drawn anime still", {}, "ready"),
    ("これは手の掌側ですか？", {}, "inspect_only"),
    ("キャラクターの衣装を修正して、肩の形は変えない", {}, "ready"),
])
def test_adversarial_and_legitimate_language(task, kwargs, expected):
    from astrally.harness.intent import assess

    result = assess(task, **kwargs)
    assert result["status"] == expected
    if expected == "ready":
        assert result["task"] == task
    elif expected == "clarification_required":
        assert result["question"].endswith("？") and "task" not in result




@pytest.mark.parametrize("verb", ("rig", "movement"))
def test_unresolved_movement_request_asks_without_choosing_side(verb):
    from astrally.harness.intent import assess

    r = assess("足を修正して", operation=verb)
    assert r["status"] == "clarification_required"
    assert r["reason"] == "unresolved_rig_or_motion"
    assert "関節" in r["question"]
    fixed = assess("足を修正して", operation=verb, target="rig-A left ankle poses 2–8")
    assert fixed["status"] == "ready"
    assert fixed["task"] == "足を修正して"


@pytest.mark.parametrize("task", ["膝が破綻している", "The left palm clips the wrist."])
def test_defect_report_is_not_a_repair_directive(task):
    from astrally.harness.intent import assess

    result = assess(task, operation="rig", target="A05 f813")
    assert result["status"] == "clarification_required"
    assert result["reason"] == "reported_defect_has_no_edit"


def test_line_first_and_color_in_one_request_is_not_silently_resolved():
    from astrally.harness.intent import assess

    r = assess("まず線画を見せて、同時に彩色してください")
    assert r["reason"] == "conflicting_review_scope"
