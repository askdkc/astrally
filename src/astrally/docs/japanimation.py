"""Read the JAPANIMATION skill's linked Markdown cards from a checkout or a wheel."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

from astrally.docs.astra import matches_cue

REFERENCES = Path(".agents/skills/japanimation-workflow/references")
CHARACTER_PLANS = {"character-3d", "character-modeling", "model-sheet", "face-library"}
SHEET_GUIDES = {f"character-sheet-{i:02}": f"{i:02}" for i in range(1, 9)}
FIELDS = {
    "scenes": ("検索", "作画", "撮影", "再検査", "技法"),
    "techniques": ("検索", "使う時", "手順", "検査と修正", "出典"),
    "sources": ("該当箇所", "記録"),
    "shot-prompts": ("必要資料", "生成指示", "目視検査"),
}
LINKS = {"技法": "techniques", "出典": "sources"}
Card = dict[str, str]
Catalog = dict[str, Card]


def read_cards(folder: Path, kind: str) -> Catalog:
    """Each level-three heading is a stable link target and a selectable ID."""
    path = folder / f"{kind}.md"
    cards: Catalog = {}
    group = ""
    for block in re.split(r"(?=^#{2,3} )", path.read_text(encoding="utf-8"), flags=re.M):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith("# "):
            continue
        if lines[0].startswith("## "):
            group = lines[0][3:]
            continue
        key = lines[0].removeprefix("### ")
        if not group or key in cards or not re.fullmatch("[a-z][a-z0-9-]*", key):
            raise ValueError(f"{path}: invalid or repeated ID {key}")
        if len(lines) != len(FIELDS[kind]) + 2 or not re.fullmatch(r"\*\*.+\*\*", lines[1]):
            raise ValueError(f"{path}#{key}: incomplete card")
        card = {"group": group, "title": lines[1][2:-2]}
        if kind == "sources":
            source = re.fullmatch(r"\[(.+)\]\((https?://\S+)\)", card["title"])
            if not source:
                raise ValueError(f"{path}#{key}: missing source link")
            card["title"], card["url"] = source.groups()
        for name, line in zip(FIELDS[kind], lines[2:], strict=True):
            label, _, value = line.partition("　")
            if label != f"- {name}" or not value.strip():
                raise ValueError(f"{path}#{key}: missing {name}")
            if name in LINKS:
                ids = re.findall(r"\[([a-z0-9-]+)\]", value)
                if value != " ".join(f"[{i}]({LINKS[name]}.md#{i})" for i in ids):
                    raise ValueError(f"{path}#{key}: invalid {name} links")
                value = " ".join(ids)
            card[name] = value
        cards[key] = card
    if not cards:
        raise ValueError(f"{path}: no cards")
    return cards


def related(cards: Catalog, field: str, targets: Catalog) -> Catalog:
    keys = dict.fromkeys(key for card in cards.values() for key in card[field].split())
    missing = keys.keys() - targets.keys()
    if missing:
        raise ValueError(f"{field}の参照先がありません　{', '.join(sorted(missing))}")
    return {key: targets[key] for key in keys}


def plan(folder: Path, ids: list[str]) -> dict[str, Catalog]:
    scenes, techniques, sources = (
        read_cards(folder, kind) for kind in ("scenes", "techniques", "sources")
    )
    unknown = set(ids) - scenes.keys() - techniques.keys()
    if unknown:
        raise ValueError(f"不明な場面・技法　{', '.join(sorted(unknown))}")
    selected = {key: scenes[key] for key in ids if key in scenes}
    methods = related(selected, "技法", techniques)
    methods.update({key: techniques[key] for key in ids if key in techniques})
    return {"scenes": selected, "techniques": methods, "sources": related(methods, "出典", sources)}


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def source_matches(folder: Path, query: str) -> Catalog:
    """Search titles and locators, keeping short IDs and Latin words unambiguous."""
    term = normalize(query.strip())
    if not term:
        raise ValueError("出典の検索語が空です")
    words = set(re.findall("[a-z0-9-]+", term))
    hits = {}
    pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])" if term.isascii() else re.escape(term)
    for key, card in read_cards(folder, "sources").items():
        title = normalize(card["title"] + " " + card["該当箇所"])
        works = re.findall("『([^』]+)』", title)
        names = [work.partition("~")[0].strip() for work in works]
        in_query = any(
            len(name) >= 3 and (name in words if name.isascii() else name in term) for name in names
        )
        if key in words or re.search(pattern, title) or in_query:
            hits[key] = card
    return hits


def from_source(folder: Path, query: str) -> dict[str, Catalog]:
    """Reverse direct references only. A matching scene is a candidate, not evidence."""
    sources = source_matches(folder, query)
    if not sources:
        raise ValueError(f"該当する出典がありません　{query}")
    techniques = read_cards(folder, "techniques")
    scenes = read_cards(folder, "scenes")
    methods = {
        key: card for key, card in techniques.items() if sources.keys() & set(card["出典"].split())
    }
    candidates = {}
    for key, card in scenes.items():
        matches = [m for m in card["技法"].split() if m in methods]
        if matches:
            candidates[key] = {"title": card["title"], "match": " ".join(matches)}
    return {"sources": sources, "techniques": methods, "scenes": candidates}


def search(folder: Path, query: str | None) -> dict[str, Catalog]:
    """Suggest candidates only. Match Japanese cues in context and Latin IDs as words."""
    if query is not None and not query.strip():
        raise ValueError("検索語が空です")
    text = normalize(query or "")
    words = set(re.findall("[a-z0-9-]+", text))
    results: dict[str, Catalog] = {}
    for kind in ("scenes", "techniques"):
        hits: Catalog = {}
        for key, card in read_cards(folder, kind).items():
            cues = [key, card["title"], *card["検索"].split()]
            found = []
            for cue in cues:
                term = normalize(cue)
                if term.isascii():
                    matched = term in words or ("-" in term and matches_cue(term, text))
                elif term[0].isdigit():
                    matched = re.search(r"(?<![0-9])" + re.escape(term), text) is not None
                else:
                    matched = term in text
                if matched:
                    found.append(cue)
            if not text or found:
                hits[key] = {"group": card["group"], "title": card["title"]}
                if found:
                    hits[key]["match"] = " ".join(dict.fromkeys(found))
        results[kind] = hits
    if len(text.strip()) >= 2 and (sources := source_matches(folder, text)):
        results["sources"] = sources
    return results


def render(result: dict[str, Catalog]) -> str:
    output = []
    for kind, cards in result.items():
        if not cards:
            continue
        heading = {"scenes": "場面", "techniques": "技法", "sources": "出典"}[kind]
        output.append(f"## {heading}\n")
        for key, card in cards.items():
            title = card["title"]
            if "url" in card:
                title = f"[{title}]({card['url']})"
            if FIELDS[kind][0] not in card:
                match = f"（{card['match']}）" if "match" in card else ""
                output.append(f"- {key}　{title}{match}")
                continue
            output.append(f"### {key}　{title}\n")
            output.extend(f"- {name}　{card[name]}" for name in FIELDS[kind] if name != "検索")
            output.append("")
        output.append("")
    return "\n".join(output).strip() or "該当なし。別の検索語か一覧から選んでください。"


def character_sheet(folder: Path, number: str | None = None) -> str:
    """Serve the full form or one numbered section from the same reviewed source."""
    path = folder / "character-modeling.md"
    if path.resolve() != path.absolute():
        raise ValueError(f"Linked character worksheet: {path}")
    _, _, body = path.read_text(encoding="utf-8").partition("```markdown\n")
    sheet, closing, _ = body.partition("\n```")
    sections = list(re.finditer(r"^## Sheet (\d{2})\s.*?(?=^## |\Z)", sheet, re.M | re.S))
    if not closing or [s[1] for s in sections] != list(SHEET_GUIDES.values()):
        raise ValueError("キャラクター設定指示書の全８シートを確認してください")
    if number is None:
        return sheet.strip()
    return {s[1]: s[0].strip() for s in sections}[number]


def character_pack(folder: Path) -> str:
    return _character_guide(folder, "character-pack.md")


def character_3d(folder: Path) -> str:
    return _character_guide(folder, "character-3d.md")


def _character_guide(folder: Path, filename: str) -> str:
    path = folder / filename
    if path.resolve() != path.absolute():
        raise ValueError(f"Linked character guide: {path}")
    guide = path.read_text(encoding="utf-8")
    if not guide.strip():
        raise ValueError(f"Empty character guide: {path}")
    return guide


def plan_template(folder: Path, ids: list[str]) -> str:
    """Put the character worksheet before any accompanying cut sheet."""
    forms = []
    if CHARACTER_PLANS.intersection(ids):
        forms.append(character_sheet(folder))
    if set(ids) - CHARACTER_PLANS:
        cut = (folder / "cut.md").read_text(encoding="utf-8")
        forms.append(cut.partition("\n## ")[0].strip())
    return "\n\n".join(forms)


def character_prompt(folder: Path) -> str:
    """Read the complete task for the character artist without Markdown conversion."""
    path = folder / "character-prompt.md"
    if path.is_symlink():
        raise ValueError(f"Linked character prompt: {path}")
    prompt = path.read_text(encoding="utf-8")
    if not prompt.strip():
        raise ValueError("キャラクター生成の作業指示が空です")
    return prompt


def shot_prompts(folder: Path, ids: list[str]) -> Catalog:
    """Select only the requested templates, preserving their scene order."""
    cards = read_cards(folder, "shot-prompts")
    return {i: cards[i] for i in dict.fromkeys(ids) if i in cards}


def render_shot_prompts(cards: Catalog) -> str:
    rows = []
    for key, card in cards.items():
        rows.extend([
            f"### {key}　{card['title']}",
            f"- 必要資料　{card['必要資料']}",
            f"- 生成指示　{card['生成指示']}",
            f"- 目視検査　{card['目視検査']}",
            "",
        ])
    return "\n".join(rows).rstrip()


def lookup(
    folder: Path,
    *,
    ids: list[str] | None = None,
    query: str | None = None,
    source: str | None = None,
) -> tuple[dict[str, Catalog], dict[str, str | Catalog]]:
    """Return cards and the documents to hand to the production agent."""
    if sum(value is not None for value in (ids, query, source)) > 1:
        raise ValueError("Choose only one of plan, search or source")
    if source is not None:
        return from_source(folder, source), {}
    if ids is not None:
        cards = plan(folder, ids)
        documents: dict[str, str | Catalog] = {"template": plan_template(folder, ids)}
        if CHARACTER_PLANS.intersection(ids):
            from astrally.docs.production import anime_3d_shortcuts

            from astrally.production import character_standard

            documents["character_standard"] = character_standard.profiles()
            documents["construction_schema"] = character_standard.Construction.model_json_schema()
            documents["character_pack"] = character_pack(folder)
            documents["anime_3d_shortcuts"] = anime_3d_shortcuts()
        if "character-3d" in cards["techniques"]:
            documents["character_3d"] = character_3d(folder)
        selected_prompts = shot_prompts(folder, list(cards["scenes"]))
        if selected_prompts:
            documents["shot_prompts"] = selected_prompts
        if "character-modeling" in cards["scenes"]:
            documents["character_prompt"] = character_prompt(folder)
        return cards, documents
    return search(folder, query), {}


def show(args: argparse.Namespace) -> int:
    from astrally.docs.production import production_root

    try:
        if getattr(args, "muse_track", None) is not None:
            from astrally.production.muse_tracking import track
            video_path, seeds_path = args.muse_track
            seeds = json.loads(seeds_path.read_text(encoding="utf-8"))
            print(json.dumps(track(video_path, seeds), ensure_ascii=False))
            return 0
        if getattr(args, "muse_motion", None) is not None:
            from astrally.production.muse_motion import review
            spec_path, observations_path = args.muse_motion
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            observations = json.loads(observations_path.read_text(encoding="utf-8"))
            print(json.dumps(review(spec, observations), ensure_ascii=False, indent=2))
            return 0
        if getattr(args, "director_brief", None) is not None:
            from astrally.production.director_packet import compile_packet

            packet = compile_packet(json.loads(args.director_brief.read_text(encoding="utf-8")))
            print(json.dumps(packet, ensure_ascii=False, indent=2))
            return 0
        cards, documents = lookup(
            production_root() / REFERENCES, ids=args.plan, query=args.search, source=args.source
        )
        if args.json:
            print(json.dumps({**cards, **documents}, ensure_ascii=False))
        else:
            if "anime_3d_shortcuts" in documents:
                print(documents["anime_3d_shortcuts"], end="\n")
            if "template" in documents:
                print(documents["template"], end="\n\n")
            if "character_pack" in documents:
                print(documents["character_pack"], end="\n\n")
            if "character_standard" in documents:
                print(documents["character_standard"]["instructions"])
            if "character_3d" in documents:
                print(documents["character_3d"], end="\n")
            print(render(cards))
            found_prompts = documents.get("shot_prompts")
            if isinstance(found_prompts, dict):
                print("\n## 動画生成プロンプトと目視検査\n")
                print(render_shot_prompts(found_prompts))
            if "character_prompt" in documents:
                print("\n## キャラクター生成AIへの作業指示（全文）\n")
                print(documents["character_prompt"])
        return 0
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        error = json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc)
        print(error, file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("japanimation", help="Browse anime scenes and techniques")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--muse-track", type=Path, nargs=2, metavar=("VIDEO", "SEEDS_JSON"),
                      help="Track seeded landmarks on actual local video PTS")
    mode.add_argument("--muse-motion", type=Path, nargs=2,
                      metavar=("SPEC_JSON", "OBSERVATIONS_JSON"),
                      help="Audit guide-bound Muse motion and prepare scoped repair briefs")
    mode.add_argument("--director-brief", type=Path, metavar="BRIEF_JSON",
                      help="Compile directing handoffs and an optional Lispect anime video prompt")
    mode.add_argument("--search", help="Find scene cues in a Japanese cut description or ID")
    mode.add_argument("--source", help="Trace a source ID, title or topic to methods and scenes")
    mode.add_argument("--plan", nargs="+", metavar="ID", help="Combine scene and technique IDs")
    parser.set_defaults(func=show)
