import asyncio
import json
import shutil
import subprocess
import sys

import pytest

from astrally import lispect
from astrally.docs.production import production_root
from astrally.production.anime_director import FORMATS, PROGRAM
from astrally.production.director_packet import compile_packet
from astrally.scripts.cel_law import tool_path


@pytest.fixture
def brief():
    path = production_root() / "docs/AnimeDirector.md"
    _, _, sample = path.read_text(encoding="utf-8").partition("```json\n")
    return json.loads(sample.partition("```\n")[0])


@pytest.fixture
def compiler():
    path = tool_path()
    if not lispect.native_policy(PROGRAM) and (
        not shutil.which("z3", path=path) or not lispect.compiler(trusted_path=path)
    ):
        pytest.skip("Lispect and Z3 required")


@pytest.mark.parametrize("number, mode", tuple(enumerate(FORMATS, 1)))
def test_seven_formats(brief, compiler, number, mode):
    brief["video_prompt"]["format"] = number
    result = compile_packet(brief)
    video = result["video_prompt"]
    assert result["human_final_approval"] == "pending"
    assert {handoff["scope"] for handoff in result["handoffs"]} == {"read_only"}
    assert (video["status"], video["format"], video["duration_seconds"]) == (
        "ready_for_review", mode, "4",
    )
    assert video["sound_policy"] == "natural" and video["cuts"] == 1
    body = video["prompt"]
    if mode == "json":
        assert body["shots"][1]["interval"] == ["3/2", "4"]
        assert body["audio"]["drives_action"] is True
        body = json.dumps(body, ensure_ascii=False)
    assert "赤い傘を持つ子の視線" in body and "看板は同じ位置に残る" in body
    if mode == "timed":
        assert body.count("\n【") == 8 and body.count("CUT ") == 1
        assert "CUT 01｜00–04s" in body
    if mode == "minimal":
        assert "\n" not in body
    if mode == "audio-driven":
        assert body.index("発車ベル") < body.index("子の視線")


def test_explicit_cuts_recommendation_and_cli_mcp_parity(tmp_path, brief, compiler):
    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    brief["beats"][1]["direction"]["cut_before"] = True
    brief["video_prompt"].pop("locked_frame")
    brief["video_prompt"].pop("format")
    plan = compile_packet(brief)["video_prompt"]
    assert plan["status"] == "choose_format" and "prompt" not in plan
    assert [choice["format"] for choice in plan["formats"]] == list(FORMATS)
    assert plan["recommendation"]["format"] == "timed"
    brief["video_prompt"]["format"] = "auto"
    path = tmp_path / "brief.json"
    path.write_text(json.dumps(brief), encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "astrally.cli", "--json", "docs", "japanimation",
         "--director-brief", str(path)],
        capture_output=True, text=True, timeout=40, check=True,
    )
    packet = json.loads(run.stdout)
    assert "CUT 02｜01.5–04s" in packet["video_prompt"]["prompt"]
    server = create_server(tmp_path)
    result = asyncio.run(server.call_tool("astrally_japanimation", {"director_brief": brief}))
    assert json.loads(result[0].text) == packet


def test_pair_grid_and_draft_first_frame(brief, compiler):
    spec = brief["video_prompt"]
    first = {"ref": "start@r1", "state": '傘に「駅」と "STATION" の反射'}
    last = {"ref": "end@r1", "state": "車両が画面右を出ていく"}
    spec["input"] = {"mode": "pair", "first": first, "last": last, "grid": ["傘", "看板"]}
    pair = compile_packet(brief)["video_prompt"]
    assert pair["input"]["last"]["ref"] == "end@r1"
    assert "1 傘／2 看板" in pair["prompt"] and "0秒で" in pair["prompt"]
    assert first["state"] in pair["prompt"] and last["state"] in pair["prompt"]
    spec["input"] = {"mode": "planned-first", "first": {"state": first["state"]}}
    spec["first_frame_tool"] = "midjourney-v9"
    draft = compile_packet(brief)["video_prompt"]
    still = draft["first_frame_prompt"]
    assert still["status"] == "draft" and still["text"].endswith("--ar 16:9 --raw --v 9")
    assert first["state"] in still["text"] and first["state"] in draft["prompt"]


@pytest.mark.parametrize("change, error", [
    ("gap", "gap, overlap"),
    ("early-ending", "full shot"),
    ("short", "3–45 seconds"),
    ("cut", "cannot contain a cut"),
    ("silent", "Silent direction conflicts"),
    ("missing-sound", "requires a timed sound cue"),
])
def test_lispect_stops_conflicting_briefs(brief, compiler, change, error):
    if change == "gap":
        brief["beats"][1]["interval"][0] = "12"
    elif change == "early-ending":
        brief["beats"][1]["interval"][1] = "13"
    elif change == "short":
        brief["interval"][1] = brief["beats"][1]["interval"][1] = "12"
    elif change == "cut":
        brief["beats"][1]["direction"]["cut_before"] = True
    elif change == "silent":
        brief["video_prompt"]["sound_policy"] = "silent"
    elif change == "missing-sound":
        brief["beats"][0]["direction"].pop("sound")
    with pytest.raises(ValueError, match=f"Lispect rejected the director prompt: .*{error}"):
        compile_packet(brief)


def test_missing_compiler_fails_only_when_video_prompt_requested(brief, monkeypatch):
    from astrally.production import anime_director

    monkeypatch.setattr(anime_director.lispect, "native_policy", lambda *args: None)
    monkeypatch.setattr(anime_director.lispect.shutil, "which", lambda *args, **kwargs: None)
    with pytest.raises(ValueError, match="Lispect and Z3"):
        compile_packet(brief)
    del brief["video_prompt"]
    assert "video_prompt" not in compile_packet(brief)


def test_native_director_policy_needs_no_external_tools(brief, monkeypatch, tmp_path):
    from astrally.production import anime_director

    if not lispect.native_policy(anime_director.PROGRAM):
        pytest.skip("requires bundled native Lispect artifacts")
    expected = compile_packet(brief)["video_prompt"]
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(anime_director, "tool_path", lambda: str(tmp_path))
    assert compile_packet(brief)["video_prompt"] == expected
