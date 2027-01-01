"""Adapt a JAPANIMATION directing brief to the local Lispect prompt compiler."""

import json
import math
import re
import shutil
import subprocess
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

from astrally.scripts.cel_law import tool_path

PROGRAM = Path(__file__).with_name("anime_director.lisp")
FORMATS = ("timed", "story", "minimal", "causal", "audio-driven", "one-take", "json")
TITLES = (
    "九段のカット割り", "物語の流れ", "一段の短文", "物性と因果",
    "音で進む芝居", "ワンカット", "構造化JSON",
)
REASONS = (
    "実際の切り替えを時刻で管理する。",
    "画面に起きる変化を出来事の順に追う。",
    "必要な動きと画面情報を一段にまとめる。",
    "接点と材料の変化を次の動作につなぐ。",
    "音の入りと観客に見える反応を同じ時刻で追う。",
    "観客の視点を連続したカメラ経路に保つ。",
    "素材、時刻、画面の変化を構造化して渡す。",
)
DESIGN_FIELDS = ("style", "cast", "space", "lighting", "motion", "effects")
BEAT_FIELDS = ("camera", "key_pose", "effects", "sound", "continuity")
SOUND = ("natural", "silent", "music")


def _object(value, name, keys):
    if not isinstance(value, dict):
        raise ValueError(f"Expected {name} object")
    unknown = value.keys() - keys
    if unknown:
        raise ValueError(f"Unknown {name} field: {', '.join(sorted(unknown))}")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"Expected non-empty {name} text")
    return " ".join(value.split())


def _flag(spec, name):
    value = spec.get(name, False)
    if type(value) is not bool:
        raise ValueError(f"Expected boolean {name}")
    return value


def _format(value, name, *, allow_auto=False):
    if value is None:
        return 0
    if allow_auto and value == "auto":
        return -1
    if allow_auto and type(value) is int and 1 <= value <= len(FORMATS):
        return value
    if value == "bomb":
        value = "minimal"
    if value not in FORMATS:
        raise ValueError(f"Unknown {name}: choose {', '.join(FORMATS)}")
    return FORMATS.index(value) + 1


def _frame(value, name, *, draft=False):
    keys = {"state"} if draft else {"ref", "state"}
    frame = _object(value, name, keys)
    return {key: _text(frame.get(key), f"{name}.{key}") for key in sorted(keys)}


def _inputs(raw):
    spec = _object(raw, "input", {"mode", "first", "last", "grid"})
    mode = spec.get("mode", "text")
    if mode not in ("text", "first", "pair", "planned-first"):
        raise ValueError("Expected input.mode text, first, pair or planned-first")
    needs_first, needs_last = mode != "text", mode == "pair"
    if needs_first != ("first" in spec) or needs_last != ("last" in spec):
        raise ValueError(f"First/last frame fields conflict with input.mode {mode}")
    result = {"mode": mode}
    if needs_first:
        result["first"] = _frame(spec["first"], "input.first", draft=mode == "planned-first")
    if needs_last:
        result["last"] = _frame(spec["last"], "input.last")
    if "grid" in spec:
        panels = spec["grid"]
        if mode not in ("first", "pair") or not isinstance(panels, list) or len(panels) < 2:
            raise ValueError("A reference grid needs a supplied first frame and two or more panels")
        result["grid"] = [_text(panel, "reference panel") for panel in panels]
    return result


def _frame_direction(inputs):
    mode = inputs["mode"]
    if mode == "text":
        return ""
    first = inputs["first"]["state"]
    if mode == "planned-first":
        return f"冒頭の画面　{first}。"
    if "grid" in inputs:
        panels = "／".join(f"{i} {panel}" for i, panel in enumerate(inputs["grid"], 1))
        opening = f"参照パネルの役割　{panels}。0秒で全画面の本編に切り替える。冒頭　{first}。"
    else:
        opening = f"指定の冒頭フレームを引き継ぐ。冒頭　{first}。"
    if mode == "pair":
        opening += f"指定の最終フレームへ到達する。終状態　{inputs['last']['state']}。"
    return opening


def _time_label(t):
    denominator = t.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator != 1:
        return str(t)
    with localcontext() as context:
        context.prec = 40
        decimal_time = Decimal(t.numerator) / Decimal(t.denominator)
    whole, dot, fraction = format(decimal_time, "f").partition(".")
    return whole.zfill(2) + dot + fraction


def _beats(shot, source):
    origin = Fraction(shot["interval"][0])
    beats = []
    for beat, raw in zip(shot["beats"], source, strict=True):
        direction = _object(
            raw.get("direction", {}), "beat direction", {*BEAT_FIELDS, "cut_before"}
        )
        start, end = (Fraction(t) - origin for t in beat["interval"])
        beats.append({
            "interval": [start, end],
            "cut_before": _flag(direction, "cut_before"),
            "intent": _text(beat["intent"], "beat intent"),
            "action_chain": _text(beat["observable"], "observable action"),
            **{key: _text(direction[key], key) for key in BEAT_FIELDS if key in direction},
        })
    if beats[0]["cut_before"]:
        raise ValueError("The first beat already opens the first cut")
    return beats


def _run(columns):
    path = tool_path()
    compiler = shutil.which("lispect", path=path)
    if not compiler or not shutil.which("z3", path=path):
        raise ValueError("Lispect and Z3 are required for the JAPANIMATION prompt compiler")
    argv = [str(value) for value in columns]
    if sum(len(value.encode("utf-8")) + 1 for value in argv) > 96_000:
        raise ValueError("Director prompt input exceeds the local compiler argument limit")
    try:
        result = subprocess.run(
            [compiler, "run", "--safe", str(PROGRAM), *argv],
            env={"PATH": path}, capture_output=True, encoding="utf-8", timeout=30, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Lispect prompt compiler timed out") from exc
    if result.returncode:
        raise ValueError(f"Lispect rejected the director prompt: {result.stderr.strip()[:500]}")
    if result.stdout.startswith("error\n"):
        raise ValueError(f"Lispect rejected the director prompt: {result.stdout[6:].strip()}")
    try:
        chosen, suggested, cuts, continuous, body = result.stdout.split("\n", 4)
        chosen, suggested, cuts, continuous = map(int, (chosen, suggested, cuts, continuous))
    except ValueError as exc:
        raise ValueError("Incomplete Lispect director prompt output") from exc
    if not (0 <= chosen <= len(FORMATS) and 1 <= suggested <= len(FORMATS)
            and cuts > 0 and continuous in (0, 1) and bool(body.strip()) == (0 < chosen < 7)):
        raise ValueError("Invalid Lispect director prompt output")
    return chosen, suggested, cuts, bool(continuous), body.strip()


def _estimated_tokens(text):
    # Lightweight UTF-8 estimate for CJK and Latin text. Provider tokenizers can differ.
    parts = re.findall(r"[A-Za-z0-9_]+|[^\s]", text)
    tenths = 0
    for part in parts:
        if not part.isascii():
            tenths += 10
        elif part.isalnum() or "_" in part:
            tenths += 10 + 3 * len(part)
        else:
            tenths += 5
    return (tenths + 9) // 10


def compile_prompt(shot, source_beats, options):
    """Compile written direction, without loading reference images or calling a generator."""
    spec = _object(options, "video_prompt", {
        *DESIGN_FIELDS, "format", "emphasis", "input", "aspect_ratio", "continuous", "locked_frame",
        "sound_driven", "sound_policy", "first_frame_tool",
    })
    requested = _format(spec.get("format"), "format", allow_auto=True)
    focus = _format(spec.get("emphasis"), "emphasis")
    aspect = spec.get("aspect_ratio", "16:9")
    if not isinstance(aspect, str) or not re.fullmatch(r"[1-9][0-9]{0,3}:[1-9][0-9]{0,3}", aspect):
        raise ValueError("Expected aspect_ratio as positive WIDTH:HEIGHT")
    sound = spec.get("sound_policy", "natural")
    if sound not in SOUND:
        raise ValueError("Unknown sound_policy: choose natural, silent or music")
    inputs = _inputs(spec.get("input", {}))
    first_tool = spec.get("first_frame_tool", "description")
    if first_tool not in ("description", "midjourney-v9") or (
        "first_frame_tool" in spec and inputs["mode"] != "planned-first"
    ):
        raise ValueError("first_frame_tool supports description or midjourney-v9 for planned-first")
    locked = _flag(spec, "locked_frame")
    sound_led = _flag(spec, "sound_driven")
    design = {key: _text(spec[key], key) if key in spec else "" for key in DESIGN_FIELDS}
    protected = [_text(value, "protected feature") for value in shot["protect"]]
    continuity = f"維持する特徴　{'／'.join(protected)}。"
    beats = _beats(shot, source_beats)
    duration = Fraction(shot["interval"][1]) - Fraction(shot["interval"][0])
    rate = math.lcm(duration.denominator, *(t.denominator for b in beats for t in b["interval"]))
    if rate > 1_000_000_000 or duration * rate >= 2**63:
        raise ValueError("Prompt timings exceed the exact clock range")
    if len(beats) > 128:
        raise ValueError("Use up to 128 beats per director prompt")
    frame_direction = _frame_direction(inputs)
    columns = [requested, focus, int(_flag(spec, "continuous")), int(locked), int(sound_led),
               SOUND.index(sound), rate, int(duration * rate), len(beats),
               *design.values(), continuity, frame_direction]
    serialized_beats = []
    for beat in beats:
        start, end = beat["interval"]
        columns.extend([int(start * rate), int(end * rate), _time_label(start), _time_label(end),
                        int(beat["cut_before"]), beat["intent"], beat["action_chain"],
                        *(beat.get(key, "") for key in BEAT_FIELDS)])
        serialized_beats.append({
            **beat, "time": f"{_time_label(start)}–{_time_label(end)}s",
            "interval": [str(start), str(end)],
        })

    chosen, suggested, cuts, continuous, body = _run(columns)
    result = {
        "version": "astrally.anime-video-prompt/1",
        "engine": "Lispect",
        "status": "ready_for_review" if chosen else "choose_format",
        "target": "kling-4.5-preview-cn",
        "duration_seconds": str(duration),
        "aspect_ratio": aspect,
        "input": inputs,
        "recommendation": {"format": FORMATS[suggested - 1], "reason": REASONS[suggested - 1]},
    }
    if not chosen:
        result["formats"] = [
            dict(id=i, format=mode, title=title)
            for i, (mode, title) in enumerate(zip(FORMATS, TITLES, strict=True), 1)
        ]
        return result

    mode = FORMATS[chosen - 1]
    required = DESIGN_FIELDS if mode == "timed" else DESIGN_FIELDS[:3]
    missing = [key for key in required if not design[key]]
    if missing:
        raise ValueError(f"Missing prompt direction: {', '.join(missing)}")
    if mode == "json":
        body = dict(
            meta=dict(
                input_mode="text" if inputs["mode"] == "planned-first" else inputs["mode"],
                duration_seconds=str(duration), aspect_ratio=aspect,
                style=design["style"], opening=frame_direction, continuous=continuous,
                locked_frame=locked,
            ),
            characters=design["cast"],
            world=dict(
                layout=design["space"], lighting=design["lighting"], effects=design["effects"],
            ),
            motion=design["motion"],
            shots=serialized_beats,
            audio=dict(policy=sound, drives_action=sound_led),
            constraints=protected,
        )
    prompt_text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    tokens = _estimated_tokens(prompt_text)
    if tokens > 16_000:
        raise ValueError("Director prompt exceeds the local estimate of 16,000 tokens")
    result.update(format=mode, prompt=body, cuts=cuts, continuous=continuous,
                  estimated_tokens=tokens, sound_policy=sound)
    if inputs["mode"] == "planned-first":
        first = inputs["first"]["state"]
        text = f"{design['style']}。{design['cast']}。{design['space']}。{first}"
        if first_tool == "midjourney-v9":
            text += f" --ar {aspect} --raw --v 9"
        result["first_frame_prompt"] = dict(tool=first_tool, status="draft", text=text)
    return result
