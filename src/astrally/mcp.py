"""Project-scoped Astrally tools for an MCP client over stdio."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from astrally.docs import astra, japanimation
from astrally.docs.production import PROMPTS, agent_context, production_root, skill_paths

Seconds = Annotated[float, Field(ge=0, le=600)]
ShotIds = Annotated[list[str], Field(min_length=1, max_length=16)]
SampleTimes = Annotated[list[Seconds], Field(min_length=1, max_length=16)]
PlanId = Annotated[str, Field(min_length=1, max_length=64)]
CatalogQuery = Annotated[str, Field(min_length=1, max_length=256)]
FrameNumber = Annotated[int, Field(ge=0, lt=1_000_000)]


def compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def project_path(root: Path, name: str) -> Path:
    path = root / name
    if Path(name).is_absolute() or ".." in Path(name).parts or path.resolve() != path:
        raise ValueError("Use a relative, unlinked path under the project root")
    return path


def local(root: Path, name: str) -> Path:
    path = project_path(root, name)
    if not path.is_file():
        raise ValueError(f"Missing project file: {name}")
    return path


def context_page(cursor: str, size: int, *, content: str | None = None) -> dict:
    """Page the exact resource text without mixing revisions or splitting code points."""
    if content is None:
        content = compact(agent_context())
    digest = hashlib.sha256(content.encode()).hexdigest()
    start = 0
    if cursor:
        pin, _, offset = cursor.partition(":")
        if pin != digest or not offset.isdecimal() or not 0 < int(offset) < len(content):
            raise ValueError("Invalid cursor or changed briefing. Restart from the first page.")
        start = int(offset)
    end = min(len(content), start + size)
    return {
        "sha256": digest,
        "offset": start,
        "total_chars": len(content),
        "text": content[start:end],
        "next_cursor": f"{digest}:{end}" if end < len(content) else None,
    }


def guide_lookup(root: Path, name: str, query: str, offset: int = 0) -> str:
    paths = skill_paths(root)
    skills = tuple(paths.values())
    paths["event-review"] = root / "docs/EventReview.md"
    paths["gait"] = root / "docs/GaitReferences.md"
    paths["game-model-detail"] = root / "docs/GameModelDetail.md"
    paths["output-review"] = root / "docs/OutputReview.md"
    paths["face-to-face"] = root / "docs/FaceEdges.md"
    paths["anime-3d-shortcuts"] = root / "docs/Anime3DShortcuts.md"
    paths["anime-character-studio"] = root / "docs/AnimeCharacterStudio.md"
    paths["anime-director"] = root / "docs/AnimeDirector.md"
    paths["humanoit-character"] = root / "docs/HumanoitCharacterWorkflow.md"
    paths["shot-lighting"] = root / "docs/ShotLighting.md"
    paths["color-quality"] = root / "docs/ColorQuality.md"
    paths["3d-creation"] = root / "docs/3D-CREATION-WORKFLOW.md"
    paths["portrait-guard"] = root / "docs/ImageBoard.md"
    paths["img2threejs"] = root / "docs/Img2ThreeJS.md"
    paths["finishing"] = root / "docs/Finishing.md"
    paths["motion"] = root / "docs/Motion.md"
    paths["tooncrafter"] = root / "docs/ToonCrafter.md"
    paths["liteca"] = root / "docs/LiteCa.md"
    paths["music"] = root / "docs/Music.md"
    paths["face-creation"] = root / "docs/FaceCreation.md"
    paths["face-avatar"] = root / "docs/FaceAvatar.md"
    paths["vfx"] = paths["astrally-cg-production"].parent / "references/vfx.md"
    for guide in (
        "character-3d", "character-pack", "character-modeling", "character-prompt", "face-library"
    ):
        paths[guide] = root / japanimation.REFERENCES / f"{guide}.md"
    paths.update({key: root / "docs" / file for key, file in PROMPTS.items()})
    paths.update(
        instructions=root / "AGENTS.md", soul=root / "SOUL.md", usage=root / "ASTRALLY-AI-USAGE.md"
    )
    for folder in (
        root / "docs", root / "docs/research", *(path.parent / "references" for path in skills)
    ):
        if folder.resolve() != folder:
            continue
        for path in sorted(folder.glob("*.md")):
            if path.is_file() and not path.is_symlink():
                paths[path.relative_to(root).as_posix()] = path
    section = japanimation.SHEET_GUIDES.get(name)
    if section:
        paths = {name: paths["character-modeling"]}
    elif name:
        if name not in paths:
            raise ValueError("Unknown guide. Omit name to list guides.")
        paths = {name: paths[name]}
    elif not query:
        return compact([*paths, *japanimation.SHEET_GUIDES])

    def normalize(text: str) -> str:
        return unicodedata.normalize("NFKC", text).casefold()

    needle = normalize(query.strip())
    if query and not needle:
        raise ValueError("Provide a nonempty search phrase or omit query.")
    hits = []
    seen = set()
    for key, path in paths.items():
        if path in seen:
            continue  # Suppress duplicate hits from canonical paths and short aliases.
        seen.add(path)
        if path.resolve() != path:
            raise ValueError(f"Linked guide: {key}")
        content = (
            japanimation.character_sheet(path.parent, section)
            if section
            else path.read_text(encoding="utf-8")
        )
        if not needle:
            return content
        for number, line in enumerate(content.splitlines(), 1):
            index = normalize(line).find(needle)
            if index < 0:
                continue
            start = max(0, index - 80)
            hits.append({"name": key, "line": number, "excerpt": line[start : start + 280]})
            if not name:
                break  # One hit per guide when searching the whole catalog.
    hits.sort(key=lambda hit: needle not in normalize(hit["name"]))
    end = offset + 8
    return compact({
        "matches": hits[offset:end],
        "total": len(hits),
        "next_offset": end if end < len(hits) else None,
    })


def workflow_lookup(path: Path):
    """Bound the memo to this session. Never cache project files or validation results."""
    cards = {}

    @lru_cache(maxsize=64)
    def ranked(brief: str):
        return astra.search(cards, brief)

    revision = None

    def lookup(brief: str, ids: list[str] | None, full: bool):
        nonlocal cards, revision
        info = path.stat()
        stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if stamp != revision:
            cards = astra.read_cards(path)
            ranked.cache_clear()
            revision = stamp
        if ids:
            selected = astra.select(cards, ids)
        elif not brief:
            return {key: card["title"] for key, card in cards.items()}
        else:
            matches = ranked(brief)
            if not matches:
                return {
                    "matches": [],
                    "available": list(cards),
                    "next": (
                        "Search astrally_guide by the observable issue. For anime characters "
                        "read character-pack. Preserve the brief, approved revision and pending "
                        "decisions. Identify missing evidence, test a reversible change on a "
                        "copy when authorized and record the result and remaining uncertainty."
                    ),
                }
            selected = astra.select(cards, list(matches)[:2])
        if full:
            return selected
        return {
            key: {field: card[field] for field in ("title", "build", "check", "repair")}
            for key, card in selected.items()
        }

    return lookup


def check_file(path: Path) -> dict:
    from astrally.core.spec import Spec
    from astrally.creation import Creation, plan
    from astrally.harness.contracts import World
    from astrally.harness.runner import _art
    from astrally.movie.project import read_json
    from astrally.production import board

    if path.suffix.lower() in (".yml", ".yaml"):
        Spec.from_yaml(path)
        return {"kind": "character"}
    if path.suffix.lower() != ".json":
        raise ValueError("Expected a YAML character or JSON production document")
    data = read_json(path)
    if "ticks_per_second" in data and "shots" in data:
        summary = event_summary(path.parent, path.name)
        return dict(
            kind="event-plan",
            **{
                k: summary[k]
                for k in (
                    "plan_sha256",
                    "total_frames",
                    "events",
                    "planned",
                    "inspected",
                    "art_approved",
                )
            },
        )
    version = data.get("version")
    if version == "astrally.music/1":
        from astrally.music import Cue

        plan = Cue.model_validate(data).plan()
        request = plan.pop("request")
        return dict(kind="music", model=request["model"], duration_s=request["duration_s"], **plan)
    if version in ("astrally.character-master/1", "astrally.character-sheet/1"):
        from astrally.production import art

        return {"kind": version, **art.check_file(path)}
    if version == "astrally.creation/1":
        return {"kind": "routing", **plan(Creation.model_validate(data))}
    if version == "astrally.sdf/1":
        from astrally.procedural.sdf import Scene

        return {"kind": "sdf", **Scene.model_validate(data).plan()}
    if version == "astrally.world/2":
        from astrally.procedural.compiler import build

        return {"kind": "world", **build(path)}
    if version == "astrally.world/1":
        world = World.model_validate(data)
        pins = [
            world.original_video,
            *(m.mesh for m in world.models.values()),
            *(m.albedo for m in world.materials.values()),
        ]
        for asset in pins:
            if asset:
                asset.resolve(path.parent)
        return {
            "kind": "world",
            "fps": world.fps,
            "frames": world.timeline()[-1][1].end,
            "shots": len(world.shots),
            "original_video": world.original_video is not None,
            **_art(path, world, technical=True, approval=None),
        }
    if "digest" in data and "board" in data:
        lock = board.checked(path)
        design = lock.board
        digest = lock.digest
    elif version in ("astrally.image-board/2", "astrally.image-board/3"):
        schema = board.TurnaroundBoard if version.endswith("/3") else board.Board
        design = schema.model_validate(data)
        design.check(path.parent)
        digest = None
    else:
        raise ValueError("Expected a world, creation plan, character review, board or lock")
    return {
        "kind": design.version,
        "board_sha256": digest,
        "panels": len(design.panels),
        "shots": [p.id for p in design.panels if p.role == "shot"],
        "cast": list(design.cast) if isinstance(design, board.Board) else None,
        "art_approved": False,
    }


def check_files(root: Path, files: list[str]) -> dict:
    from yaml import YAMLError

    from astrally.core.errors import HamrError

    results = []
    for name in files:
        try:
            result = check_file(local(root, name))
        except ValidationError as exc:
            errors = exc.errors(include_input=False, include_url=False)
            result = {
                "error": [[".".join(map(str, e["loc"])), e["msg"][:240]] for e in errors[:5]],
                "error_count": len(errors),
            }
        except (OSError, ValueError, HamrError, YAMLError, TypeError, AttributeError) as exc:
            result = {"error": str(exc)[:600]}
        results.append({"file": name, **result})
    return {"valid": all("error" not in row for row in results), "results": results}


def fit_summary(root: Path, lock: str, source: str) -> dict:
    from astrally.production import board, fit

    pin = local(root, lock)
    revision = local(root, source)
    state = board.checked(pin)
    folder = revision.with_name(revision.name + ".fit")
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Expected an unlinked SOURCE.fit directory")
    if isinstance(state.board, board.Board):
        for sheets in state.board.cast.values():
            for key in sheets.model_dump().values():
                capture = folder / f"{key}.png"
                if capture.is_symlink() or not capture.is_file():
                    raise ValueError(f"Linked or missing capture: {key}")
    report = fit._report(state, pin.parent, revision, device="cpu")
    rows = report["panels"]
    quality = report.get("quality")
    return {
        **({"face_edges": report["face_edges"]} if "face_edges" in report else {}),
        "board_sha256": report["board_sha256"],
        "source_sha256": report["source_sha256"],
        "panels": len(rows),
        "passed": fit.passed(report),
        "initial_fit": report["initial_fit"],
        "exact": report["exact"],
        "different_pixels": {
            key: row["different_pixels"] for key, row in rows.items() if row["different_pixels"]
        },
        "weakest_bounds": rows[report["initial_fit"]["weakest"]]["bounds"],
        "quality": {k: quality[k] for k in ("passed", "failed", "unmeasured", "blockers")}
        if quality
        else None,
        "art_approved": False,
    }


def atlas_summary(root: Path, layout: str, views: int, holdout: list[int], out: str | None) -> dict:
    """Keep the full overlap matrix and image data out of the MCP response."""
    from astrally.direct.atlas import reconstruct

    plates = local(root, str(Path(layout) / "layout.json")).parent
    target = project_path(root, out) if out is not None else None
    report = reconstruct(plates, views, holdout, target)
    rows = report["frames"]
    measured = [row for row in rows if row["coverage"] is not None]
    reserved = set(report["holdout"])
    result = {
        key: report[key]
        for key in (
            "layout_sha256",
            "scene_sha256",
            "initial_selection",
            "selected",
            "holdout",
            "points",
            "surface_depth_frames",
            "visual_review",
        )
    }
    result.update(
        frames=len(rows),
        unmeasured=len(rows) - len(measured),
        lowest_coverage=min(measured, key=lambda row: row["coverage"], default=None),
        held_out_frames=[row for row in rows if row["frame"] in reserved],
        totals={
            key: sum(row[key] for row in rows)
            for key in (
                "observed",
                "consistent",
                "missing",
                "depth_conflict",
                "extra",
                "sky_pixels",
                "extended_pixels",
                "transparent_pixels",
            )
        },
        art_approved=False,
    )
    if target is not None:
        folder = target.relative_to(root)
        result.update(
            report=str(folder / "report.json"),
            cloud=str(folder / "world.ply"),
            cloud_sha256=report["cloud_sha256"],
            preview=str(folder / "preview"),
            projection=str(folder / "projection"),
            difference=str(folder / "difference"),
        )
    return result


def event_summary(
    root,
    plan,
    out=None,
    frames=None,
    compare=None,
    sources=None,
    stills=None,
    cut=None,
    offset=0,
    limit=16,
    scan_all=False,
):
    from astrally.direct import event_review

    path = local(root, plan)

    def directory(name):
        if name is None:
            return None
        folder = project_path(root, name)
        if not folder.is_dir():
            raise ValueError(f"Missing project directory: {name}")
        return folder

    args = argparse.Namespace(
        plan=path,
        out=project_path(root, out) if out is not None else None,
        frames=directory(frames),
        compare=directory(compare),
        sources=directory(sources),
        stills=directory(stills),
        scan_all=scan_all,
    )

    def validate(spec):
        for take in spec.takes.values():
            local(path.parent, take.report)
        if cut is not None and not any(s.id == cut for s in spec.shots):
            raise ValueError("Unknown cut")
        if args.sources:
            for key in {seg.source for shot in spec.shots for seg in shot.segments}:
                project_path(args.sources, key)

    report = event_review.review(args, validate=validate)
    events = report["events"]
    matches = [e for e in events if e["cut"] == cut] if cut is not None else events
    planned = report["planned"]
    result = dict(
        plan_sha256=report["plan_sha256"],
        fps=report["fps"],
        compare_fps=report["compare_fps"],
        total_frames=planned["total"],
        regular=report["regular"]["frames"],
        planned=planned["frames"],
        outside_plan=planned["total"] - planned["frames"],
        inspected=report["inspected"]["frames"] if report["inspected"] else 0,
        events=len(events),
        matched=len(matches),
        items=matches[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(matches) else None,
        clock_comparison=None,
        review="pending",
        independent_review="pending",
        director_approval="pending",
        art_approved=False,
    )
    if report["inspected"]:
        result.update(source_samples=report["source_samples"], luma_peak=report["luma"]["peak"])
    if report["clock_comparison"]:
        check = report["clock_comparison"]
        bad = check["mismatched"]
        result.update(
            compare_luma_peak=report["compare_luma"]["peak"],
            clock_comparison=dict(
                pairs=check["pairs"], mismatch_count=len(bad), mismatched=bad[:16], matched=not bad
            ),
        )
    if args.out:
        folder = args.out.relative_to(root)
        result.update(report=str(folder / "report.json"), viewer=str(folder / "index.html"))
    return result


def cut_summary(root, checks, out):
    from astrally.direct import cut_report

    path = local(root, checks)

    def validate(plan):
        if plan.alignment:
            raise ValueError("Use the CLI for strict Blender alignment")
        if plan.assets or plan.pan or plan.playback or plan.phases:
            raise ValueError("Use the CLI for asset registries, video, playback or phase checks")
        if plan.blocking:
            local(path.parent, plan.blocking.report)
        for masks in plan.occlusion.values():
            for name in (masks.protected, masks.foreground):
                project_path(path.parent, name)
        for key in plan.artwork:
            for name in (key.artwork, key.previous, key.current):
                if name:
                    local(path.parent, name)
            for part in key.parts.values():
                for name in (*part.masks.values(), *part.phase_masks.values()):
                    local(path.parent, name)

    args = argparse.Namespace(
        checks=path,
        out=project_path(root, out) if out is not None else None,
        take=None,
        reference=None,
        clip=None,
        baseline=None,
        roi=None,
    )
    report = cut_report.assess(args, validate=validate)
    result = {
        k: report[k]
        for k in ("cut", "checks_sha256", "frames", "fps", "review", "director_approval")
    }
    result.update(art_approved=False, artwork_frames=len(report.get("artwork", [])))
    if args.out:
        result["report"] = str(args.out.relative_to(root) / "report.json")

    def brief(rows):
        return dict(count=len(rows), first=rows[:8])

    if "blocking" in report:
        block = report["blocking"]
        tracks = {}
        for name, row in block["tracks"].items():
            tracks[name] = {k: v for k, v in row.items() if k != "samples"}
            for field in ("missing_views", "offscreen"):
                tracks[name][field] = brief(row[field])
        pairs = {
            name: dict(
                motion_m=p["motion_m"],
                below_motion_target=p["below_motion_target"],
                outside_reference=brief(p["outside_reference"]),
            )
            for name, p in block["pairs"].items()
        }
        result["blocking"] = dict(
            world_sha256=block["world_sha256"],
            tracks=tracks,
            pairs=pairs,
            depth_order_errors=brief(block["depth_order_errors"]),
            travel_order_matches=block["travel_order_matches"],
        )
    if "occlusion" in report:
        result["occlusion"] = {
            name: dict(kind=r["kind"], hits=brief(r["hits"]), absent=brief(r["absent"]))
            for name, r in report["occlusion"]["regions"].items()
        }
    return result


def finish_estimate(root, source, out, proxy, checkpoint):
    from astrally.finish.render import estimate

    target = project_path(root, out)
    cache = project_path(root, checkpoint) if checkpoint is not None else None
    result = estimate(local(root, source), target, proxy, cache)
    for volume in result["uncompressed_bytes"]:
        for entry in volume["paths"]:
            entry["path"] = str(Path(entry["path"]).relative_to(root))
    return result


def finish_render(root, source, out, proxy, checkpoint, device):
    from astrally.finish.render import run
    from astrally.finish.storage import Assets

    class ProjectAssets(Assets):
        def __init__(self, recipe, work, reuse):
            super().__init__(recipe, work, reuse)
            # A color configuration can reference files outside the recipe.
            groups = [self.sources.get("grade", [])]
            for clip in self.sources["clips"]:
                groups.extend([clip["nodes"], clip.get("proxy_nodes") or []])
            if any(n["op"] in ("ocio", "lut") for nodes in groups for n in nodes):
                raise ValueError("Use finish render CLI for external OCIO or LUT dependencies")

        def resolve_input(self, name):
            if name.startswith("guarded/"):
                return super().resolve_input(name)
            return local(self.recipe.parent, name)

    target = project_path(root, out)
    cache = project_path(root, checkpoint) if checkpoint is not None else None
    result = run(
        local(root, source),
        target,
        proxy=proxy,
        checkpoint=cache,
        backend=device,
        assets_type=ProjectAssets,
    )
    return dict(
        report=str(target.relative_to(root) / "report.json"),
        frames=result["frames"],
        fps=result["fps"],
        size=result["size"],
        device=result["device"],
        checkpoint_hits=result.get("checkpoint_hits", 0),
        unexpected_count=len(result["unexpected"]),
        unexpected=result["unexpected"][:16],
        review=result["review"],
        art_approved=False,
    )


def create_server(root: Path, *, allow_finish_render: bool = False, global_stdio: bool = False):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    from astrally.production.host_policy import enforce, gateway_required
    from astrally.production.project_resources import registered_resources
    from astrally.project_instructions import ensure_project

    root = root.resolve(strict=True)
    if not global_stdio and not gateway_required():
        enforce([root], server=True)
    if not root.is_dir():
        raise ValueError("Expected a project directory")
    if not global_stdio and not gateway_required():
        ensure_project(root)

    guidance = {
        "astrally_context",
        "astrally_plan",
        "astrally_japanimation",
        "astrally_intent_preflight",
        "astrally_guide",
        "astrally_quality_plan",
    }

    def limited():
        if global_stdio and root in {Path("/"), Path.home().resolve()}:
            return True
        try:
            enforce([root], server=True)
        except (OSError, ValueError, TypeError):
            if not global_stdio and not gateway_required():
                raise
            return True
        return False

    def allowed():
        if gateway_required():
            available = guidance | {"astrally_gateway"}
            if not limited():
                available |= {
                    "astrally_face_inventory",
                    "astrally_face_workflow",
                    "astrally_fit",
                    "astrally_reference_score",
                    "astrally_liteca_status",
                    "astrally_tooncrafter_status",
                    "astrally_tawawa_bake",
                }
            return available
        return guidance if limited() else None

    class ProjectServer(FastMCP):
        async def list_tools(self):
            tools = await super().list_tools()
            names = allowed()
            return tools if names is None else [t for t in tools if t.name in names]

        async def call_tool(self, name, arguments):
            # An operator can initialize the project while a session is still open.
            names = allowed()
            if names is not None and name not in names:
                raise ValueError("Host-supervised project requires its gateway for production")
            return await super().call_tool(name, arguments)

    server = ProjectServer(
        "astrally",
        instructions=(
            "Only astrally_gateway can resume a registered AI job. Use it with the project "
            "directory after operator setup via astrally produce. Do not change job registrations. "
            if gateway_required()
            else ""
        )
        + (
            "Read the full astrally://agent/context once at production start. If unavailable, "
            "page through astrally_context or run astrally agent context. Keep it out of blind "
            "review. Inventory cast and artwork first. Use project-relative paths. "
            "Check project_resources and ZIP entries before requesting missing artwork. "
            "Use astrally_quality_plan before each production step or repair. Select all "
            "applicable stages, review prerequisites and keep missing checks open. "
            "For anime characters read astrally_guide(name='character-pack') and request "
            "astrally_japanimation with plan=['model-sheet'] or ['character-modeling']. "
            "For img2threejs, 8方向から3D化 or a textured 360° character GLB, start with "
            "astrally_img2threejs({}) or read astrally_guide(name='img2threejs'). "
            "For chest or torso secondary motion, identify the relevant method from the brief "
            "with astrally_plan. If the character is confirmed adult and a motion reference "
            "fits the brief, use astrally_tawawa_bake without asking the director to name a "
            "solver. Use the result as reference and preserve the approved rig and job gates. "
            "Atlas, event and cut reviews save evidence only with out. "
            "For per-part timing, reusable motion curves and director controls, read "
            "astrally_guide(name='motion'). Preserve source pins and approval gates."
        ),
        log_level="WARNING",
    )
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    evidence = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    guides = production_root()
    lookup = workflow_lookup(guides / ".agents/skills/astra-workflows/references/workflows.md")

    @server.resource("astrally://agent/context", mime_type="application/json")
    def context() -> str:
        """Complete production handoff for the production agent. Exclude from blind review."""
        return compact(agent_context(registered_resources(root)))

    def register_reference(filename: str, mime_type: str, description: str) -> None:
        @server.resource(
            f"astrally://japanimation/{filename}",
            name=filename,
            mime_type=mime_type,
            description=description,
        )
        def reference() -> bytes:
            return local(guides, f"docs/assets/japanimation/{filename}").read_bytes()

    register_reference(
        "character-production-reference-pack.pdf", "application/pdf", "Eight-sheet specification"
    )
    register_reference("shino-turnaround.webp", "image/webp", "Shino body and head layout example")
    register_reference("shino-expression.webp", "image/webp", "Shino expression and color example")

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_context(
        cursor: Annotated[str, Field(max_length=96)] = "",
        size: Annotated[int, Field(ge=256, le=32000)] = 16000,
    ) -> str:
        """Fallback for clients without resources. Join text pages until next_cursor is null."""
        return compact(context_page(cursor, size, content=context()))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_plan(
        brief: Annotated[str, Field(max_length=4096)] = "",
        ids: Annotated[list[str], Field(max_length=2)] | None = None,
        full: bool = False,
        field_guide: Annotated[str, Field(max_length=256)] | None = None,
    ) -> str:
        """Search an English/Japanese brief, select 1–2 IDs or list with {}. Full adds sources.

        Use astrally_quality_plan for the verification checklist of each applicable stage.
        Use field_guide alone with an empty string for the offline index, or a task,
        group or repository name for review checks and unverified project references.
        """
        if field_guide is not None:
            from astrally.docs.field_guide import lookup as guide

            if brief or ids or full:
                raise ValueError("Use field_guide separately from brief, ids and full")
            return compact(guide(field_guide))
        return compact(lookup(brief, ids, full))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_japanimation(
        plan: Annotated[list[PlanId], Field(min_length=1, max_length=16)] | None = None,
        search: CatalogQuery | None = None,
        source: CatalogQuery | None = None,
        director_brief: dict[str, object] | None = None,
    ) -> str:
        """List anime cards with {} or choose search, source, plan or director_brief.

        For character making, use plan=["model-sheet"] for the eight-sheet reference pack,
        ["face-library"] for head diagnostics or ["character-modeling"] for a build.
        Use ["character-3d"] for Blender fitting and cleanup without the full build prompt.
        Pass character_3d with the pack, worksheet, shortcuts and any full character_prompt.
        Use astrally_guide names character-sheet-01 through character-sheet-08 for one section.
        For walk/run recreation use plan=["gait"] and astrally_gait_reference.
        For Kling prompt writing, pass an astrally.director-brief/1 object with video_prompt.
        Read the anime-director guide and pass director_brief on its own. Local drafting only.
        """
        if director_brief is not None:
            from astrally.production.director_packet import compile_packet

            if any(value is not None for value in (plan, search, source)):
                raise ValueError("Use director_brief separately from plan, search and source")
            return compact(compile_packet(director_brief))
        cards, documents = japanimation.lookup(
            guides / japanimation.REFERENCES, ids=plan, query=search, source=source
        )
        return compact({**cards, **documents})

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_intent_preflight(
        task: Annotated[str, Field(min_length=1, max_length=32000)],
        operation: Literal[
            "auto",
            "diagnose",
            "line-art",
            "color",
            "animation",
            "movement",
            "rig",
            "replace",
            "production",
        ] = "auto",
        target: Annotated[str, Field(max_length=200)] | None = None,
        prior_task: Annotated[str, Field(max_length=32000)] | None = None,
    ) -> str:
        """Check a verbatim director revision before creating or changing anything.

        Forward a clarification question to the director without generating.
        For inspect_only, explain the evidence without changing the work.
        Never infer a target or drop a pending line-art approval request.
        """
        from astrally.harness.intent import assess

        return compact(assess(task, operation=operation, target=target, prior_task=prior_task))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_color_quality(
        frame: Annotated[str, Field(min_length=1, max_length=256)] | None = None,
        swatches: Annotated[
            list[Annotated[str, Field(max_length=7)]], Field(min_length=1, max_length=64)
        ] | None = None,
    ) -> str:
        """Get recommendations, OKLCH for #RRGGBB swatches or counts for a project RGB(A)8 PNG.

        Read astrally_guide with name color-quality for the full CG and cel workflow.
        No edits or approval.
        """
        from astrally.production.color_quality import report

        return compact(report(local(root, frame) if frame is not None else None, swatches))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_lighting_plan(
        brief: Annotated[str, Field(min_length=1, max_length=256)] | None = None,
    ) -> str:
        """List lighting patterns or compile a project-relative brief. Never approves art."""
        from astrally.production.shot_lighting import compile_lighting, pattern_catalog

        if brief is None:
            return compact(pattern_catalog())
        path = local(root, brief)
        with path.open("rb") as stream:
            payload = stream.read(65537)
        if len(payload) > 65536:
            raise ValueError("Use a lighting brief no larger than 64 KiB")
        return compact(compile_lighting(json.loads(payload.decode("utf-8"))))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_guide(
        name: str = "",
        query: Annotated[str, Field(max_length=120)] = "",
        offset: Annotated[int, Field(ge=0)] = 0,
        cursor: Annotated[str, Field(max_length=96)] | None = None,
        size: Annotated[int, Field(ge=256, le=32000)] = 12000,
    ) -> str:
        """List guides, read a guide by name/path or search. Follow next_offset for more hits.

        For a long named guide use cursor="" to start paging. Read next_cursor until null.
        """
        if cursor is not None:
            if not name or query or offset:
                raise ValueError("Page a single named guide without query or offset")
            return compact(context_page(cursor, size, content=guide_lookup(guides, name, "")))
        return guide_lookup(guides, name, query, offset)

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_quality_plan(
        stages: Annotated[list[PlanId], Field(min_length=1, max_length=16)] | None = None,
    ) -> str:
        """List quality stages with {}, or select all applicable IDs for checks and techniques.

        Read before production and after scope changes. Reports available MCP tools, CLI
        entry points subject to host policy, and evidence to collect on the saved revision.
        """
        from astrally.docs.quality_plan import checklist

        visible = {tool.name for tool in await server.list_tools()}
        return compact(checklist(stages, visible, gateway=gateway_required(), protected=limited()))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_check(files: Annotated[list[str], Field(min_length=1, max_length=16)]) -> str:
        """Check character YAML, reviews, worlds, SDFs, boards, locks, music, creation or events."""
        return compact(check_files(root, files))

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_art_check(recipe: str) -> str:
        """Verify character artwork and proportions against a pinned create-3d Blender master.

        Read astrally_guide(name='portrait-guard'). Supply the project-relative parts JSON.
        """
        from astrally.creation import Creation
        from astrally.movie.project import read_json
        from astrally.production.portrait_guard import verify

        path = local(root, recipe)
        evidence = await asyncio.to_thread(
            verify, Creation.model_validate(read_json(path)), path.parent
        )
        if not evidence:
            raise ValueError("No character, face or hair in recipe")
        return compact(evidence)

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_hair(
        references: str, out: str, stations: str | None = None, mesh: str | None = None,
        baseline: str | None = None, points: int | None = None, smooth_mm: float | None = None,
        simplify_mm: float | None = None,
    ) -> str:
        """Reconstruct registered hair, revise stations or check an OBJ. See guide hair-views.

        Supply project-relative views.json and a fresh output directory. Nested masks, ink
        and video paths are relative to views.json. Inspect passed and every overlay.
        """
        from astrally.surface.hair_reconstruction import run

        refs = local(root, references)
        options = (stations, points, smooth_mm, simplify_mm)
        if mesh is not None and any(x is not None for x in options):
            raise ValueError("Mesh check cannot change reconstruction settings")
        if stations is not None and points is not None:
            raise ValueError("Choose stations or points")

        def resolve(name):
            if Path(name).is_absolute():
                raise ValueError("Use a relative hair input")
            return local(root, str(Path(references).parent / name))

        args = argparse.Namespace(
            references=refs, out=project_path(root, out),
            groom_op="check-hair" if mesh is not None else "reconstruct",
            mesh=local(root, mesh) if mesh is not None else None,
            stations=local(root, stations) if stations is not None else None,
            baseline=local(root, baseline) if baseline is not None else None,
            points=points, smooth_mm=smooth_mm, simplify_mm=simplify_mm,
        )
        result = await asyncio.to_thread(run, args, resolve)
        return compact({**result, "out": out})

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_output_check(
        image: str, spec: str, review: str | None = None, costume_reference: str | None = None
    ) -> str:
        """Inspect exact PNG/JPEG bytes and a visual report. Does not grant release.

        Pass project-relative paths. Read guide output-review.
        """
        from astrally.production.output_check import (
            MAX_BYTES,
            read_bounded,
            record_bytes,
            review_still,
        )

        proof = record_bytes(local(root, review)) if review is not None else None
        return compact(
            review_still(
                read_bounded(local(root, image), MAX_BYTES),
                record_bytes(local(root, spec)),
                proof,
                read_bounded(local(root, costume_reference), MAX_BYTES)
                if costume_reference is not None else None,
            )
        )

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_reference_score(
        ideal: str,
        candidates: Annotated[list[str], Field(min_length=1, max_length=10)],
        exact: bool = False,
    ) -> str:
        """Compare registered stills, OpenRaster sources or ordered PNG layer folders.

        Reports each revision with Lispect, per-region and per-layer checks, including
        black and white antialias deltas. Exact RGBA is automatic for layers. Inspect
        the latest round's passed field. Use reference-score --html for local visuals.
        """
        from astrally.production.reference_report import diagnose

        reference = project_path(root, ideal)
        revisions = [project_path(root, name) for name in candidates]
        enforce([reference, *revisions], server=True)
        report, _ = await asyncio.to_thread(diagnose, reference, revisions, exact=exact)
        return compact(report)

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_review_events(
        plan: str,
        out: str | None = None,
        frames: str | None = None,
        compare: str | None = None,
        sources: str | None = None,
        stills: str | None = None,
        cut: str | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=32)] = 16,
        scan_all: bool = False,
    ) -> str:
        """Plan retimed cel and edit windows. Omit out for an in-memory event page.

        Set a new out for the viewer and full report. Optional frames, compare, sources and
        stills are directories. scan_all audits all frames while retaining event-window media.
        cut and offset filter only the response. Read guide event-review.
        """
        return compact(
            await asyncio.to_thread(
                event_summary,
                root,
                plan,
                out,
                frames,
                compare,
                sources,
                stills,
                cut,
                offset,
                limit,
                scan_all,
            )
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_cut_report(checks: str, out: str | None = None) -> str:
        """Measure pinned world blocking and protected mask overlaps from cut checks JSON.

        Set a new out for full evidence or standalone artwork comparisons. Lists show first 8.
        """
        return compact(await asyncio.to_thread(cut_summary, root, checks, out))

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_finish_estimate(
        source: str, out: str, proxy: bool = False, checkpoint: str | None = None
    ) -> str:
        """Estimate EXR, PCM and optional checkpoint space by volume without writing files."""
        return compact(
            await asyncio.to_thread(finish_estimate, root, source, out, proxy, checkpoint)
        )

    if allow_finish_render:

        @server.tool(annotations=evidence, structured_output=False)
        async def astrally_finish_render(
            source: str,
            out: str,
            proxy: bool = False,
            checkpoint: str | None = None,
            device: Literal["cpu", "metal"] = "cpu",
        ) -> str:
            """Render a new finish take. Set checkpoint to retain and recover shot EXRs.

            Use a dedicated cache. Requires local finish extras. External color configurations
            require the CLI. Unexpected frames require review before delivery.
            """
            return compact(
                await asyncio.to_thread(finish_render, root, source, out, proxy, checkpoint, device)
            )

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_face_inventory() -> str:
        """Ping the client, inventory pinned character and hair assets and verify with Lispect."""
        from astrally.face.gate import preflight
        return compact(await preflight(server.get_context().session))

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_face_workflow(
        humanoit: Literal["portrait", "female-bob"] | None = None,
    ) -> str:
        """Plan the mandatory realistic 3D face checks or capture the Humanoit preflight."""
        from astrally.face.gate import preflight
        from astrally.face.workflow_policy import plan

        evidence = await preflight(server.get_context().session)
        if humanoit is None:
            return compact(plan())
        from astrally.face.fitting import prepare_humanoit
        from astrally.face.gate import prove

        fit, _ = await asyncio.to_thread(prepare_humanoit, humanoit)
        proof = await asyncio.to_thread(prove, True, evidence["inventory"], fitting=fit)
        return compact(dict(**evidence, humanoit=fit, profile=humanoit, fit_proof=proof))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_master_register(
        descriptor: str, scene: str, library: str, review: str, signatures: str
    ) -> str:
        """Reopen a Blender master and verify its signed workflow before registration."""
        from astrally.face.gate import preflight
        from astrally.master.cli import execute

        args = argparse.Namespace(
            operation="register",
            descriptor=local(root, descriptor),
            scene=local(root, scene),
            review=local(root, review),
            signatures=local(root, signatures),
            library=project_path(root, library),
        )
        await preflight(server.get_context().session)
        return compact(await asyncio.to_thread(execute, args))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_face_sample(
        sample: Literal["female-12"], out: str, audio: str | None = None
    ) -> str:
        """Copy a bundled Gaussian actor to a fresh project folder, optionally adding speech."""
        from astrally.face.gate import preflight
        from astrally.face.sample import restore

        gate = await preflight(server.get_context().session)
        result = await asyncio.to_thread(
            restore, project_path(root, out), gate, local(root, audio) if audio else None
        )
        return compact(dict(**result, viewer=str(Path(out) / "viewer.html")))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_face_actor(
        source: str,
        out: str,
        profile: Literal["portrait", "female-bob"],
        device: Literal["cpu", "metal"] = "metal",
        audio: str | None = None,
        credit: str = "",
    ) -> str:
        """Create a local speaking actor after MCP and Lispect preflight."""
        import os

        from astrally.face.gate import preflight

        gate = await preflight(server.get_context().session)
        directory = os.environ.get("ASTRALLY_ACTOR_MODELS")
        if not directory:
            raise ValueError("Set ASTRALLY_ACTOR_MODELS on the MCP server")
        from astrally.face.actor import build

        result = await asyncio.to_thread(
            build,
            local(root, source),
            Path(directory),
            project_path(root, out),
            local(root, audio) if audio else None,
            credit,
            profile=profile,
            device=device,
            gate=gate,
        )
        return compact(dict(**result, viewer=str(Path(out) / "viewer.html")))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_face_refine(
        actor: str, references: str, out: str,
        steps: Annotated[int, Field(ge=100,le=3000)]=330
    ) -> str:
        """Refit a pinned female-bob actor against the registered uniform views on Metal."""
        from astrally.face.gate import preflight
        gate=await preflight(server.get_context().session)
        from astrally.face.refinement import refine
        result=await asyncio.to_thread(refine,project_path(root,actor),
              project_path(root,references),project_path(root,out),gate,steps)
        return compact(dict(**result,viewer=str(Path(out)/'viewer.html')))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_symplect3d_garment(
        source: str,
        out: str,
        action: Literal["simulate", "audit", "verify", "verify-audit"] = "simulate"
    ) -> str:
        """Run garment QA or verify a cache. Art review remains separate."""
        from astrally.garment import run, verify

        process = verify if action.startswith("verify") else run
        return compact(await asyncio.to_thread(
            process, local(root, source), project_path(root, out), audit=action.endswith("audit")
        ))

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_liteca_status() -> str:
        """Report the local LiteCa runtime, devices and missing model weights."""
        from astrally.liteca import status

        return compact(await asyncio.to_thread(status))

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_liteca_h3_preflight(source: str, baseline: str | None = None) -> str:
        """Check project H3 shot recipes and a prior report with Lispect before inference."""
        from astrally.production.h3_preflight import preflight

        return compact(await asyncio.to_thread(
            preflight, local(root, source), baseline=local(root, baseline) if baseline else None,
        ))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_liteca_h3_motion_proxy(source: str, out: str) -> str:
        """Prepare and verify a silent low-detail motion reference for external H3 workflows."""
        from astrally.production.h3_preflight import motion_proxy

        report = await asyncio.to_thread(motion_proxy, local(root, source), project_path(root, out))
        return compact({**report, "out": out})

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_liteca(
        model: Literal["wan", "hunyuan_video", "minimax_h3", "flux", "qwen_image"],
        out: str, prompt: str | None = None, device: Literal["auto", "mps", "cuda", "cpu"] = "auto",
        steps: int = 50, seed: int | None = None, width: int | None = None,
        height: int | None = None, frames: int | None = None,
        rank: int | None = None, cache: bool = True,
        negative_prompt: str | None = None, shot: str | None = None,
    ) -> str:
        """Generate an offline silent MP4 or PNG preview. See astrally_guide(name="liteca")."""
        from astrally.liteca import generate

        report = await asyncio.to_thread(
            generate, project_path(root, out), model=model, prompt=prompt, device=device,
            steps=steps, seed=seed, width=width, height=height, frames=frames,
            rank=rank, cache=cache, negative_prompt=negative_prompt,
            shot=local(root, shot) if shot else None,
        )
        return compact({**report, "out": out})

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_tooncrafter_status() -> str:
        """Verify local ToonCrafter weights and report the available inference device."""
        from astrally.tooncrafter import status

        return compact(await asyncio.to_thread(status))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_tooncrafter(
        start: str, end: str, prompt: str, out: str, steps: int = 50, seed: int = 123, fps: int = 8
    ) -> str:
        """Interpolate two project images to a new 16-frame 512×320 MP4 for review.

        Uses the local ToonCrafter installation. See astrally_guide(name="tooncrafter").
        """
        from astrally.tooncrafter import interpolate

        report = await asyncio.to_thread(
            interpolate,
            local(root, start),
            local(root, end),
            project_path(root, out),
            prompt=prompt,
            steps=steps,
            seed=seed,
            fps=fps,
        )
        return compact({**report, "out": out})

    from astrally.motion.cli import PANE, THREE, execute

    async def motion_call(action: str, **kwargs: object) -> str:
        result = await asyncio.to_thread(execute, action, **kwargs)
        for key in ("out", "preview"):
            if isinstance(result.get(key), str):
                result[key] = str(Path(result[key]).relative_to(root))
        return compact(result)

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_gait_reference(
        clip: str, out: str, cycles: Annotated[int, Field(ge=1, le=32)] = 1
    ) -> str:
        """Stage a 60 fps world-travel BVH and estimated mechanics in a new folder.

        Choose F01, P10, G02, P05 or P06 with _walk or _run. See astrally_guide(name="gait").
        """
        from astrally.direct.gait_reference import stage

        result = await asyncio.to_thread(stage, project_path(root, out), clip, cycles)
        return compact({**result, "out": out})

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_tawawa_bake(
        out: str,
        adult: Literal[True],
        preset: Literal["standing", "walk"] = "walk",
        frames: Annotated[int, Field(ge=1, le=600)] = 60,
        binding: str | None = None,
    ) -> str:
        """Bake torso secondary motion for a confirmed adult into a new project directory.

        Use for chest or soft-tissue follow-through, sway and settling in a standing
        or walking reference. Choose it from the motion brief even if it omits the
        engine name. Returns a Lispect-verified 60 fps MDD and its reference mesh.
        An explicit target binding is available on standalone installations.
        """
        from astrally.tawawa import bake_reference

        target = project_path(root, out)
        if binding is not None and gateway_required():
            raise ValueError("Character mesh binding requires the registered production workflow")
        source = local(root, binding) if binding is not None else None
        enforce([target] if source is None else [target, source])
        result = await asyncio.to_thread(
            bake_reference, target, preset=preset, frames=frames, binding=source
        )
        files = {key: str(Path(out) / filename) for key, filename in (
            ("report", "reference.json"),
            ("cache", "motion.mdd"),
            ("checks", "checks.lisp"),
        )}
        if source is None:
            files["mesh"] = str(Path(out) / "torso.obj")
        return compact({
            "out": out, "frames": result["frames"], "fps": result["fps"],
            "lispect": result["lispect"], "files": files,
        })

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_natupy_rig(
        source: str,
        blend: str,
        out: str,
        adult: Literal[True],
        rig: str | None = None,
        left: str | None = None,
        right: str | None = None,
        start: int | None = None,
    ) -> str:
        """Bake NatuPy JSON onto free Blender controls in a new sibling .blend. See motion guide."""
        return await motion_call(
            "natupy-rig",
            source=local(root, source),
            blend=local(root, blend),
            out=project_path(root, out),
            adult=adult,
            rig=rig,
            left=left,
            right=right,
            start=start,
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_natupy(
        source: str,
        out: str,
        volume: float,
        adult: Literal[True],
        condition: Literal["none", "bra", "sports", "bikini"] = "none",
        softness: float = 1.0,
        damping: float = 1.0,
    ) -> str:
        """Bake adult thorax poses. Volume in mL per side. See the motion guide."""
        return await motion_call(
            "natupy",
            source=local(root, source),
            out=project_path(root, out),
            adult=adult,
            volume=volume,
            condition=condition,
            softness=softness,
            damping=damping,
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_analyze(
        source: str, parts: str | None = None, out: str | None = None
    ) -> str:
        """Probe video for seed dimensions and hash. With Muse parts, save tracks to new JSON."""
        if parts is not None and out is None:
            raise ValueError("Supply out for the full observation track")
        return await motion_call(
            "analyze",
            source=local(root, source),
            parts=local(root, parts) if parts is not None else None,
            out=project_path(root, out) if out is not None else None,
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_inspect(
        source: str, parts: str | None = None, plan: str | None = None, out: str | None = None
    ) -> str:
        """Check per-part cadence, holds, contact and acceleration on tracks or seeded video.

        Supply a timing plan for intentional holds. See astrally_guide(name="motion").
        """
        return await motion_call(
            "inspect",
            source=local(root, source),
            parts=local(root, parts) if parts is not None else None,
            plan=local(root, plan) if plan is not None else None,
            out=project_path(root, out) if out is not None else None,
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_extract(
        source: str,
        name: str,
        channel: str,
        library: str = "motion-library",
        parts: str | None = None,
        tags: list[str] | None = None,
        start: int = 0,
        end: int | None = None,
    ) -> str:
        """Save a reusable curve from a shot, observations or seeded video. End is exclusive."""
        return await motion_call(
            "extract",
            source=local(root, source),
            name=name,
            channel=channel,
            library=project_path(root, library),
            parts=local(root, parts) if parts is not None else None,
            tags=tags,
            start=start,
            end=end,
        )

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_motion_search(query: str = "", library: str = "motion-library") -> str:
        """Find timing curves by name, tag and channel with numeric previews."""
        return await motion_call("search", library=project_path(root, library), query=query)

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_motion_apply(
        entry: str,
        recipe: str,
        out: str,
        target: str = "yaw",
        amplitude: float | None = None,
        offset: float | None = None,
    ) -> str:
        """Fit a curve to a new sibling recipe. Set amplitude in target units for transfers."""
        return await motion_call(
            "apply",
            entry=local(root, entry),
            recipe=local(root, recipe),
            target=target,
            out=project_path(root, out),
            amplitude=amplitude,
            offset=offset,
        )

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_director_describe(recipe: str) -> str:
        """Read pinned editable controls from a mesh shot or Direct World."""
        return await motion_call("describe", path=local(root, recipe))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_director_preview(
        recipe: str, out: str, three: str = THREE, pane: str = PANE
    ) -> str:
        """Export an offline Three.js and Tweakpane director panel for an astrmesh/1 shot."""
        return await motion_call(
            "preview",
            path=local(root, recipe),
            out=project_path(root, out),
            three=project_path(root, three),
            pane=project_path(root, pane),
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_director_revise(recipe: str, patch: str | dict, out: str) -> str:
        """Apply a source-pinned controls JSON to a new sibling recipe. Approval stays pending."""
        return await motion_call(
            "revise",
            path=local(root, recipe),
            patch=local(root, patch) if isinstance(patch, str) else patch,
            out=project_path(root, out),
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_atlas(
        layout: str,
        views: Annotated[int, Field(ge=1, le=128)] = 4,
        holdout: Annotated[list[FrameNumber], Field(max_length=16)] | None = None,
        out: str | None = None,
    ) -> str:
        """Reconstruct a static background from a calibrated Cycles plate directory.

        Reserve absolute frame numbers with holdout. Omit out for in-memory diagnostics.
        Set out to a new project-relative directory to save PLY, previews, differences and report.
        """
        return compact(
            await asyncio.to_thread(atlas_summary, root, layout, views, holdout or [], out)
        )

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_contour(
        ref: str, model: list[str], out: str, height_mm: float | None = None,
        near: float | None = None, bands: int = 20,
    ) -> str:
        """輪郭補正 · Compare matching artwork and CG folders oldest first with Lispect.

        Use project-relative directories and a fresh out. Inspect compare.png before
        choosing one repair. Read astrally_guide(name='3d-creation'). Diagnostic only.
        """
        from astrally.production.rinkaku import compare, overview

        report = await asyncio.to_thread(
            compare, project_path(root, ref), [project_path(root, v) for v in model],
            project_path(root, out), height_mm=height_mm, near=near, bands=bands,
        )
        return compact(overview(report, Path(out)))

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_img2threejs(
        views: Annotated[list[str], Field(min_length=8, max_length=8)] | None = None,
        model: str | None = None,
        head: str | None = None,
        out: str | None = None,
    ) -> str:
        """8方向の画像から3D化 · img2threejs hybrid texturing and 360° Three.js review.

        Call {} for the workflow. Supply front-first PNG/JPEG paths at 0,45,...315°,
        a self-contained GLB from the artist or img2threejs, and optionally its head
        mesh node name (local +Z front) to check for open edges and repeated face UVs.
        Only out writes a new editable bake/viewer project. No downloads, external
        execution, automatic modeling or approval. Read astrally_guide(name='img2threejs').
        """
        from astrally.production.img2threejs import study

        report = await asyncio.to_thread(
            study,
            views=[local(root, name) for name in views] if views is not None else None,
            model=local(root, model) if model is not None else None,
            head=head,
            out=project_path(root, out) if out is not None else None,
        )
        if out:
            report["project"] = str(Path(out) / "index.html")
        return compact(report)

    @server.tool(annotations=evidence, structured_output=False)
    async def astrally_turntable(
        plan: str,
        out: str,
        resolution: Annotated[int, Field(ge=16, le=192)] | None = None,
        mesh: str | None = None,
        previous: str | None = None,
    ) -> str:
        """Inspect a pinned 360° turn. Set resolution for a seed or mesh for a full replay.

        Use a fresh project directory. Compare previous geometry under the same cameras.
        Detailed frame scores and lost passes stay on disk. No production approval.
        """
        from astrally.production.turntable import run

        report = await asyncio.to_thread(
            run,
            local(root, plan),
            project_path(root, out),
            resolution=resolution,
            mesh=local(root, mesh) if mesh is not None else None,
            previous=local(root, previous) if previous is not None else None,
        )
        return compact(
            {
                "report": str(Path(out) / "report.json"),
                "frames": report["count"],
                "clipped": len(report["clipped"]),
                "regressions": len(report.get("regressions", [])),
                "measurements_passed": report.get("measurements_passed"),
                "diagnostic_only": True,
                "art_approved": False,
            }
        )

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_world_query(
        directory: str,
        seconds: Seconds | SampleTimes = 0,
        camera: str | None = None,
        object_id: str | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 10,
    ) -> str:
        """Inspect a built World v2 at one time or up to 16 times. object_id isolates one object."""
        from astrally.procedural.compiler import load_query
        from astrally.procedural.observe import query

        path = local(root, str(Path(directory) / "manifest.json")).parent
        world = load_query(path)
        default = "main" if "main" in world["cameras"] else next(iter(world["cameras"]))
        view = camera or default
        if view not in world["cameras"]:
            raise ValueError(f"Unknown camera. Available: {', '.join(world['cameras'])}")

        def sample(t: float) -> dict:
            return query(path, world, t, view, limit=limit, object_id=object_id)

        if not isinstance(seconds, list):
            return compact(sample(seconds))
        if not object_id and limit * len(seconds) > 160:
            raise ValueError("Use limit × number of times ≤ 160 or select one object_id")
        if any(t > world["duration"] for t in seconds):
            raise ValueError(f"Times must be within 0–{world['duration']} seconds")
        materials = {}
        samples = []
        for t in seconds:
            frame = sample(t)
            for obj in frame["objects"]:
                materials[obj["id"]] = obj.pop("material")
            samples.append({k: v for k, v in frame.items() if k not in ("revision", "wind")})
        return compact(
            {
                "revision": world["revision"],
                "wind": world["environment"]["wind"],
                "materials": materials,
                "samples": samples,
            }
        )

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_shot(lock: str, shot: str | ShotIds) -> str:
        """Check one lock for a shot ID or up to 16 distinct IDs. Lists share panels and guides."""
        from astrally.production.board import shot_brief, shot_briefs

        pin = local(root, lock)
        return compact(shot_briefs(pin, shot) if isinstance(shot, list) else shot_brief(pin, shot))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_face_edges(manifest: str) -> str:
        """Replay the eight-view anime face gate, including every visible part at 95%."""
        from astrally.production.face_edges import evaluate

        return compact(evaluate(local(root, manifest)))

    @server.tool(annotations=readonly, structured_output=False)
    def astrally_fit(lock: str, source: str) -> str:
        """Recompute CPU fit across SOURCE.fit captures. No receipt or approval is written."""
        return compact(fit_summary(root, lock, source))

    if gateway_required():

        @server.tool(
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=False, openWorldHint=True
            ),
            structured_output=False,
        )
        async def astrally_gateway(project: str = ".") -> str:
            """Resume a registered job. New reference-score jobs run up to ten measured revisions."""
            from astrally.production.automatic import produce

            if root in {Path("/"), Path.home().resolve()} or not gateway_required():
                raise ValueError("Start the gateway from the project workspace")
            target = project_path(root, project)
            if not target.is_dir():
                raise ValueError("An operator must prepare this job with astrally produce")
            return compact(await asyncio.to_thread(produce, target))

    return server


def serve(args: argparse.Namespace) -> int:
    try:
        action = args.mcp_action or ("install" if args.global_scope else "serve")
        if action != "serve" and (args.root is not None or args.allow_finish_render):
            raise ValueError("Only project stdio accepts --root or --allow-finish-render")
        if action in {"install", "status", "uninstall"}:
            from astrally.mcp_install import manage

            print(json.dumps(manage(action)))
            return 0
        server = create_server(
            args.root or Path.cwd(),
            allow_finish_render=args.allow_finish_render,
            global_stdio=action == "global-stdio",
        )
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        print("Install Astrally's MCP extra: pip install -e '.[mcp]'", file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"astrally mcp: {exc}", file=sys.stderr)
        return 2
    server.run(transport="stdio")
    return 0


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("mcp", help="Serve Astra tools or register them with Codex")
    parser.add_argument(
        "mcp_action",
        nargs="?",
        choices=("install", "status", "uninstall", "global-stdio"),
        help="Manage the global Codex registration. Omit to serve project stdio.",
    )
    parser.add_argument(
        "--global",
        dest="global_scope",
        action="store_true",
        help="Register with Codex for this user (same as install)",
    )
    parser.add_argument(
        "--root", type=Path, help="Project directory (defaults to current directory)"
    )
    parser.add_argument(
        "--allow-finish-render",
        action="store_true",
        help="Expose local finish rendering and checkpoint writes for this session",
    )
    parser.set_defaults(func=serve)
