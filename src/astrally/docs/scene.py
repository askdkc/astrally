"""Select shot-specific craft notes without modifying locked production inputs."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from astrally.docs.astra import matches_cue
from astrally.docs.production import PROMPTS, production_root
from astrally.production.color_quality import recommendations

UNREAL_CUES = ("Unreal", "Unreal-Engine", "UE", "UE5", "アンリアルエンジン")
CANDID_CUES = (
    "candid",
    "AI-slop",
    "AI-realism",
    "UGC",
    "phone-footage",
    "handheld-video",
    "documentary-style",
    "AIっぽ",
    "AI臭",
    "AI感",
    "生成感",
    "作り物っぽ",
    "スマホ撮影",
    "スマホ動画",
    "ドキュメンタリー調",
    "生活感",
    "生活音",
    "2134231591895322866",
)
BACKGROUND_CUES = (
    "background",
    "backgrounds",
    "environment",
    "environments",
    "landscape",
    "walkthrough",
    "airfield",
    "airport",
    "city",
    "背景",
    "環境",
    "風景",
    "景観",
    "街並み",
    "飛行場",
    "空港",
    "ウォークスルー",
)

RIG_CUES = (
    "リグ",
    "リギング",
    "持ち替え",
    "握り",
    "重心移動",
    "接地",
    "着地",
    "conceptual-smooth-rigging",
    "joint collapse",
    "knee snap",
    "moving support",
    "関節の潰れ",
    "膝の跳ね",
    "動く足場",
    "足滑り",
    "支持足",
    "ウェイト塗り",
    "表情",
    "瞬き",
    "rig",
    "rigging",
    "skinning",
    "foot-plant",
    "hand-off",
    "IK",
    "FK",
    "foot sliding",
    "facial animation",
)


# Flag candidates independently of genre overrides. The artwork decides applicability.
VFX_CUES = {
    "pbr": "光 照明 影 発光 太陽 輝 きらきら キラキラ 反射 屈折 鏡面 宝石 ガラス "
    "light lights lighting sun glow emission sparkle specular reflection shadows",
    "volume": "雲 霧 煙 もや 霞 蒸気 木漏れ日 光芒 光の筋 ボリューム "
    "cloud clouds fog mist smoke steam shafts volumetric god-rays",
    "atmosphere": "空 雲 霧 霞 大気 朝焼け 夕焼け 夕暮れ 夕日 日没 太陽 "
    "sky cloud clouds fog haze atmosphere scattering sunrise sunset",
    "water": "水 海 波 湖 川 池 雨 飛沫 フレネル コースティクス "
    "water sea ocean waves lake river pool rain splash ripples fresnel caustics",
    "particles": "粒子 パーティクル 雪 花びら 火花 火の粉 飛沫 しぶき 雨 砂塵 "
    "particle particles spray splash snow rain sparks petals",
    "post": "撮影効果 ブルーム グロー グレア フレア 被写界深度 モーションブラー "
    "bloom glow glare flare hdr dof motion-blur",
}


def _vfx(direction: str) -> dict[str, list[str]]:
    matches = {
        key: [cue for cue in words.split() if matches_cue(cue, direction)]
        for key, words in VFX_CUES.items()
    }
    candidates = {key for key, hits in matches.items() if hits}
    if matches_cue("vfx", direction) or "特殊効果" in direction:
        candidates.update(VFX_CUES)
    if candidates:
        candidates.update(("pbr", "post"))
    return {
        "candidates": [key for key in VFX_CUES if key in candidates],
        "cues": list(dict.fromkeys(cue for hits in matches.values() for cue in hits)),
    }


@dataclass(frozen=True)
class Genre:
    title: str
    cues: tuple[str, ...]
    body: str


def _read_guide(path: Path) -> str:
    if path.resolve() != path:
        raise ValueError(f"Linked scene reference: {path}")
    return path.read_text(encoding="utf-8").strip()


def _reference(skill: str, name: str) -> str:
    return _read_guide(production_root() / ".agents" / "skills" / skill / "references" / name)


def catalog() -> dict[str, Genre]:
    source = _reference("astrally-cinematography", "scenes.md")
    entries = {}
    for block in source.split("\n## ")[1:]:
        heading, cues, body = block.split("\n", 2)
        key, _, title = heading.partition(" ")
        words = cues.split()
        if (
            not re.fullmatch("[a-z][a-z0-9-]*", key)
            or key in entries
            or not title
            or words[:1] != ["手掛かり"]
            or not body.strip()
        ):
            raise ValueError(f"Invalid scene entry: {heading}")
        entries[key] = Genre(title, tuple(words[1:]), body.strip())
    if "general" not in entries:
        raise ValueError("Missing general scene guidance")
    return entries


def _select(entries: dict[str, Genre], text: str) -> list[str]:
    # リアクション (reaction) contains アクション (action).
    action_text = text.replace("リアクション", "")
    return [
        key
        for key, entry in entries.items()
        if any(matches_cue(cue, action_text if key == "action" else text) for cue in entry.cues)
    ] or ["general"]


def scene_skills(shots: dict[str, str], genres: list[str] | None = None) -> dict:
    """Share the research and each selected application once across the cut."""
    entries = catalog()
    explicit = list(dict.fromkeys(genres or []))
    for key in explicit:
        if key not in entries:
            raise ValueError(f"Unknown genre: {key}. List genres with astrally docs scene.")
    selections = {}
    applications = {}
    rig_shots = []
    anyhair_shots = []
    unimate_shots = []
    tawawa_shots = []
    unreal_shots = []
    candid_shots = []
    vfx = {}
    for shot, direction in shots.items():
        text = unicodedata.normalize("NFKC", direction).casefold()
        vfx[shot] = _vfx(text)
        selected = explicit or _select(entries, text)
        if any(matches_cue(cue, text) for cue in CANDID_CUES):
            candid_shots.append(shot)
        if matches_cue("anyhair", text.replace("any-hair", "anyhair")):
            anyhair_shots.append(shot)
        unimate = matches_cue("unimate", text)
        if unimate:
            unimate_shots.append(shot)
        tawawa = text.replace("_", "-")
        if any(matches_cue(cue, tawawa) for cue in ("tawawa", "tawawa-engine", "タワワエンジン")):
            tawawa_shots.append(shot)
        if unimate or any(matches_cue(cue, text) for cue in RIG_CUES):
            rig_shots.append(shot)
        if any(matches_cue(cue, text) for cue in UNREAL_CUES) and any(
            matches_cue(cue, text) for cue in BACKGROUND_CUES
        ):
            unreal_shots.append(shot)
        selections[shot] = selected
        for key in selected:
            entry = entries[key]
            applications[key] = f"## {entry.title}\n\n{entry.body}"
    result = {
        "skill": "astrally-cinematography",
        "color_quality": recommendations(),
        "shots": selections,
        "essence": _reference("astrally-cinematography", "essence.md"),
        "applications": applications,
        "vfx": {
            "shots": vfx,
            "guide": _reference("astrally-cg-production", "vfx.md"),
        },
    }
    if rig_shots:
        result["rigging"] = {
            "skill": "astrally-rigging",
            "shots": rig_shots,
            "guide": _reference("astrally-rigging", "performance.md"),
        }
        result["rigging"]["smooth_rigging"] = _read_guide(
            production_root() / "docs" / PROMPTS["conceptual-smooth-rigging"]
        )
    if anyhair_shots:
        result["anyhair"] = {
            "skill": "blender-hair-grooming",
            "shots": anyhair_shots,
            "guide": _read_guide(production_root() / "docs" / PROMPTS["anyhair"]),
        }
    if unimate_shots:
        result["unimate"] = {
            "skill": "astrally-rigging",
            "shots": unimate_shots,
            "guide": _read_guide(production_root() / "docs" / PROMPTS["unimate"]),
        }
    if tawawa_shots:
        result["tawawa"] = {
            "skill": "astrally-3d-engine-routing",
            "shots": tawawa_shots,
            "guide": _read_guide(production_root() / "docs" / PROMPTS["tawawa"]),
        }
    if candid_shots:
        result["candid"] = {
            "skill": "astrally-cinematic-review",
            "shots": candid_shots,
            "guide": _read_guide(production_root() / "docs" / PROMPTS["candid"]),
        }
    if unreal_shots:
        guide = production_root() / "docs" / PROMPTS["unreal-background"]
        result["unreal_background"] = {
            "skill": "astrally-environment-production",
            "shots": unreal_shots,
            "guide": _read_guide(guide),
        }
    return result


def show(args: argparse.Namespace) -> int:
    try:
        if args.task or args.genre:
            result = scene_skills({"task": args.task}, args.genre)
            output = "\n\n".join([result["essence"], *result["applications"].values()])
            output += "\n\n色と光の推奨品質設定（OKLCH）　" + result["color_quality"]["cli"]
            candidates = result["vfx"]["shots"]["task"]["candidates"]
            output += "\n\nVFX候補　" + (" / ".join(candidates) or "絵から確認")
            output += "\n\n" + result["vfx"]["guide"]
            for section in ("rigging", "anyhair", "unimate", "tawawa", "unreal_background", "candid"):
                if section in result:
                    output += "\n\n" + result[section]["guide"]
                    if section == "rigging":
                        output += "\n\n" + result[section]["smooth_rigging"]
        else:
            result = {key: entry.title for key, entry in catalog().items()}
            output = "\n".join(f"{key} — {title}" for key, title in result.items())
        print(json.dumps(result, ensure_ascii=False) if args.json else output)
        return 0
    except (OSError, ValueError) as exc:
        error = json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc)
        print(error, file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("scene", help="List genres or read shot-specific cinematography")
    parser.add_argument("--task", default="", help="Select from a Japanese or English direction")
    parser.add_argument("--genre", action="append", help="Override automatic selection, repeatable")
    parser.set_defaults(func=show)
