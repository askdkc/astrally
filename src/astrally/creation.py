"""Plan component ownership and stage an editable Blender revision in one job."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, model_validator

from astrally import creation_mcp
from astrally.blender_bridge.first_use import ask_before_blender
from astrally.blender_bridge.runner import run_blender_script
from astrally.direct import shorts_workflow
from astrally.docs import field_guide
from astrally.model import compile_model
from astrally.movie.project import Name, Record, Text, read_json, sha256
from astrally.production import model_guard, portrait_guard
from astrally.production.color_quality import recommendations
from astrally.surface import game_mesh as game_checks
from astrally.surface import game_ready

# The need for deformation or authored surfaces takes precedence over repetition.
REVIEWS = {
    "mechanical": "holes, edge radii and clearance",
    "architecture": "module scale, joints and alignment",
    "prop": "wall thickness, silhouette and grip",
    "accessory": "attachment, contact under motion and reflections",
    "vehicle": "curvature and highlight continuity",
    "character": "approved master, eight views, anatomy and deformation",
    "face": "profiles, expression extremes and lip sync",
    "hair": "roots, clumps, highlights and motion",
    "cloth": "silhouette, seams and penetration",
    "nature": "scale, distribution and parallax",
    "fx": "volume, temporal stability and occlusion",
    "rig": "bind pose, bends, contacts and playback",
    "shot": "lighting, camera, focus and cut continuity",
    "region": "identify the visible region and assign its actual component before modeling",
}
SOLIDS = {"mechanical", "architecture", "prop", "accessory"}
HUMANOIT_PARTS = {"character", "face", "hair", "cloth", "rig"}
DIALOGUE_PARTS = {"character", "face", "rig", "shot"}
Metres = Annotated[float, Field(allow_inf_nan=False)]
Position = Annotated[list[Metres], Field(min_length=3, max_length=3)]
Extent = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class Component(Record):
    kind: Text
    game_mesh: game_checks.GameMesh | None = None
    source: Text | None = None
    objects: list[Text] = Field(default_factory=list)
    authoring: Literal["humanoit", "humanoit-hands", "anyhair", "hair-views"] | None = None
    performance: Literal["dialogue-cues", "unimate"] | None = None
    positions_m: list[Position] = Field(default_factory=list)
    size_m: Annotated[list[Extent], Field(min_length=3, max_length=3)] | None = None
    tolerance_m: Extent = 0.0001

    @property
    def engine(self) -> str:
        if self.kind == "region":
            return "Unassigned"
        return "Sculta" if self.kind in SOLIDS and not self.objects else "Blender"

    @model_validator(mode="after")
    def route(self) -> Component:
        if self.kind not in REVIEWS:
            raise ValueError(f"Choose a component kind from {', '.join(REVIEWS)}")
        if self.game_mesh and (not self.objects or self.kind in {"rig", "shot", "fx", "region"}):
            raise ValueError("game_mesh requires named Blender mesh objects")
        if self.authoring == "humanoit" and self.kind not in HUMANOIT_PARTS:
            raise ValueError("Humanoit is a character authoring route")
        if self.authoring == "humanoit-hands" and self.kind not in {"character", "rig"}:
            raise ValueError("The Humanoit hand route requires a character or rig")
        if self.authoring == "hair-views" and self.kind != "hair":
            raise ValueError("hair-views requires a hair component")
        if self.authoring == "anyhair" and self.kind != "hair":
            raise ValueError("AnyHair requires a hair component")
        if self.performance == "unimate" and self.kind not in {"character", "rig"}:
            raise ValueError("UniMate motion requires a character or rig")
        if self.performance == "dialogue-cues" and self.kind not in DIALOGUE_PARTS:
            raise ValueError("Dialogue cues require character, face, rig or shot ownership")
        if self.kind == "region":
            if self.model_fields_set != {"kind"}:
                raise ValueError("Assign a component kind before binding geometry to a region")
        elif self.engine == "Blender":
            if (
                self.source
                or self.positions_m
                or self.size_m
                or "tolerance_m" in self.model_fields_set
            ):
                raise ValueError("Keep Blender components in the master and select their objects")
        elif self.source and Path(self.source).suffix.lower() != ".sculta":
            raise ValueError("Use .sculta for solids or name existing objects in the master")
        if len(set(map(tuple, self.positions_m))) != len(self.positions_m):
            raise ValueError("Duplicate placement of the same component")
        return self


class PixelLayer(Record):
    part: Name
    rgba: Text
    depth_m: Annotated[float, Field(gt=0, le=3.4e38, allow_inf_nan=False)] | None = None
    fields: Text | None = None
    field_id: Annotated[int, Field(gt=0, le=2**32 - 1)] | None = None
    visible_only: bool = False
    origin: Literal["seed", "residual", "estimated"] | None = None

    @model_validator(mode="after")
    def depth_source(self) -> PixelLayer:
        if sum((self.depth_m is not None, self.fields is not None, self.visible_only)) != 1:
            raise ValueError("Supply exactly one of depth_m, fields or visible_only for each layer")
        if self.field_id is not None and not self.fields:
            raise ValueError("field_id requires a geometry pass")
        if self.origin is not None and not self.visible_only:
            raise ValueError("Region provenance requires visible_only")
        return self


Point = Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=2, max_length=2)]


class PixelSource(Record):
    image: Text
    edge: int | None = Field(default=None, ge=0, le=255)
    min_area: int = Field(default=16, ge=1, le=8847360)
    max_parts: int = Field(default=24, ge=2, le=255)
    seeds: dict[Name, Annotated[list[Point], Field(min_length=1)]] = Field(default_factory=dict)


class Creation(Record):
    version: Literal["astrally.creation/1"]
    master: Text | None = None
    game_export: game_ready.Export | None = None
    character_art: portrait_guard.Artwork | None = None
    parts: dict[Name, Component] = Field(min_length=1)
    shorts: shorts_workflow.Shorts | None = None
    pixel_layers: list[PixelLayer] = Field(default_factory=list, max_length=255)
    pixel_source: PixelSource | None = None

    @model_validator(mode="after")
    def pixel_owners(self) -> Creation:
        owners = {layer.part for layer in self.pixel_layers}
        if self.pixel_source:
            if self.pixel_layers:
                raise ValueError("Keep the flat source and separated layers in distinct revisions")
            owners.update(self.pixel_source.seeds)
        if len({layer.visible_only for layer in self.pixel_layers}) > 1:
            raise ValueError("Do not mix visible-only regions and measured depths")
        if len({p.part for p in self.pixel_layers if p.origin == "residual"}) > 1:
            raise ValueError("Only one residual group per image")
        for name in owners:
            if name not in self.parts or self.parts[name].kind in {"rig", "shot"}:
                raise ValueError(f"Expected a drawable part for pixel layer: {name}")
        return self

    @model_validator(mode="after")
    def game_owners(self) -> Creation:
        owners = {}
        for name, part in self.parts.items():
            if part.kind in {"rig", "shot"}:
                continue
            for obj in part.objects:
                previous = owners.get(obj)
                if previous and (part.game_mesh or self.parts[previous].game_mesh):
                    raise ValueError(f"{obj}: game mesh needs one owner, found {previous}, {name}")
                owners[obj] = name
        return self


def _part_plan(part: Component) -> dict:
    row = {
        "kind": part.kind,
        "geometry": part.engine,
        "review": REVIEWS[part.kind],
        "placements": len(part.positions_m) or 1,
    }
    if part.kind in {"character", "rig"}:
        row["rig_review"] = {
            "guide": "astrally docs prompts conceptual-smooth-rigging",
            "tool": "astrally rig-motion-check TRACE.json -o NEW_REPORT.json",
            "checks": (
                "Check bind, extreme poses and joint cross-sections on a copy",
                "After rig approval, sample evaluated contacts and rotations through the action",
                "Reopen and inspect both sides at peak frames and in continuous playback",
            ),
            "status": "pending",
        }
    if part.game_mesh:
        row["game_mesh"] = game_checks.plan(part)
    if part.kind == "face":
        from astrally.face.workflow_policy import head_plan

        row["before_texture"] = head_plan()
        row["portrait_match"] = {
            "command": "astrally face-workflow match LOCK SCENE.blend NEW_DIR --pin SHA256",
            "status": "pending",
            "requires": "Lispect, 5 views, 57 part checks, 24 orbit captures. "
            "Require 95% overlap, RGB and local SSIM for each part.",
        }
        row["face_benchmark"] = {
            "guide": "docs/FaceCreation.md",
            "reference": "examples/face-benchmark",
            "tool": "tools/benchmark_face.py STAGE.json SCENE.blend NEW_DIR --centre-m X Y Z",
            "status": "pending",
            "scope": "Two-view diagnostic. Keep the actor's own signed face policy and references.",
        }
    if part.authoring == "hair-views":
        row["handoff"] = {
            "authoring": "hair-views",
            "mcp": "astrally_hair",
            "editable_source": "Registered per-lock masks, views.json and stations.json",
            "tool": "astrally surface groom reconstruct views.json fit --simplify-mm 0.35",
            "revise": "astrally surface groom reconstruct views.json r2 --stations edit.json",
            "transfer": "Blender copy of hair.obj or groom generate with --guides fit/guides.json",
            "guide": "astrally docs prompts hair-views",
            "checks": (
                "Inspect millimetre errors and overlays for every lock including held-out views",
                "Recheck edited OBJ with check-hair --baseline fit/report.json",
                "Check eight directions, scalp contact, separation, materials and movement",
            ),
            "status": "review_required",
        }
    elif part.authoring == "anyhair":
        row["handoff"] = {
            "authoring": "AnyHair",
            "editable_source": "Approved polygon hair shell in the Blender master",
            "tool": "astrally anyhair HAIR.glb -o NEW_DIR --target groom --plan",
            "transfer": "Alembic groom and scalp OBJ, or beta GLB cards into a Blender copy",
            "guide": "astrally docs prompts anyhair",
            "checks": (
                "source selection, scale, axes and scalp UVs",
                "manifest hashes and reopened eight-view silhouette",
                "roots, clump separation, penetration and highlights through a turn",
            ),
            "status": "review_required",
        }
    elif part.authoring:
        hands = part.authoring == "humanoit-hands"
        row["handoff"] = {
            "authoring": "Humanoit",
            "editable_source": ".humanoit",
            "transfer": "Self-contained skinned GLB with neutral Animation rig for reusable clips",
            "tool": "astrally humanoit"
            if hands
            else "Blender glTF import into an unapproved review copy",
            "retain": ("one editable Blender master", "source/export versions", "asset terms"),
            "checks": ("finger bends", "other-hand isolation", "wrist/cuff contact")
            if hands
            else (
                "approved turnarounds and scale",
                "bind pose and deformation",
                "actual export preserves materials / skin / clips as needed",
                "hair roots and garment attachments",
                "collisions and held-out angles",
            ),
            "status": "review_required",
            "guide": "docs/HumanoitCharacterWorkflow.md",
        }
    if part.performance == "unimate":
        row["performance"] = {
            "source": "UniMate",
            "guide": "astrally docs prompts unimate",
            "requires": "Approved artwork, model, fit and rig. Check asset and model terms first.",
            "released_weights": "CC BY-NC 4.0",
            "input": "Export one skinned armature from a copy of the Blender master",
            "steps": (
                "Run rig_preprocess with --annotate rule and review labels and facing",
                "Build from the reviewed annotation and check the canonical pose",
                "Sample into a new directory and run astrally unimate-check",
                "Drive the canonical mesh and retarget the selected action on a Blender copy",
            ),
            "checks": (
                "joint order and canonical frame",
                "scale, axes, timing and root motion",
                "protected poses, contacts, sliding and deformation through playback",
            ),
            "status": "review_required",
        }
    elif part.performance == "dialogue-cues":
        row["performance"] = {
            "source": "annotated dialogue and performance reference, not a video render backend",
            "separate_channels": (
                "sound",
                "visemes",
                "emotion",
                "gaze",
                "blink",
                "head_and_body",
                "front_hair",
                "side_hair",
                "hair_tips",
                "earrings",
                "garment",
            ),
            "checks": (
                "sound-aligned closure and holds",
                "same-character expression poses",
                "delayed secondary motion and contacts",
                "approved plates at matched poses",
            ),
            "allowed_surface_motion": ("authored 3D rig", "authored alternate cels"),
            "prohibited": "do not warp the whole picture to make it speak or turn",
            "status": "review_required",
        }
    return row


def inference_plan() -> dict:
    return {
        "tool": "astrally create-3d INPUT --infer NEW_DIR [--examples FILE] [--lights FILE]",
        "outputs": [
            "part meanings",
            "relative depth",
            "estimated backing and support masks",
            "reflection ownership",
            "contact shadow removal",
            "multi-light shadow correction",
            "repeated pattern reconstruction",
        ],
        "review": "Compare other views. Keep measured passes and approvals separate.",
    }


def split_plan(source: PixelSource) -> dict:
    return {
        "backend": "Lispect",
        "tool": "astrally create-3d INPUT --separate NEW_DIR",
        "guide": "3d-creation",
        "source": source.model_dump(),
        "inference": inference_plan(),
        "review": "Check visible masks, thin edges and named seeds. Depth is unknown.",
    }


def plan(recipe: Creation) -> dict:
    report = {
        **portrait_guard.plan(recipe.parts),
        "finish": "Blender",
        "field_guide": field_guide.plan(part.kind for part in recipe.parts.values()),
        "contour_review": {
            "workflow": "contour",
            "tool": "astrally board contour --ref ref --model renders/v1 renders/v2 --out review",
            "mcp": "astrally_contour",
            "review": "Inspect compare.png. Recheck every view and board fit after one repair.",
        },
        "model_guard": model_guard.plan(recipe.parts),
        "color_quality": recommendations(),
        "parts": {name: _part_plan(part) for name, part in recipe.parts.items()},
    }
    if recipe.game_export:
        report["game_export"] = game_ready.plan(recipe)
    elif len(recipe.parts) == 1 and recipe.master:
        part = next(iter(recipe.parts.values()))
        if part.kind in game_ready.STATIC and len(part.objects) == 1:
            report["game_export_option"] = {
                "tool": "astrally create-3d parts.json --game-ready NEW_DIR",
                "methods": (
                    ["keep", "lod", "quads"] if part.kind in game_ready.REDUCIBLE else ["keep"]
                ),
                "requires": "Set game_export.method and game_export.max_triangles",
            }
    if recipe.shorts:
        report["shorts_workflow"] = shorts_workflow.plan(recipe.shorts, recipe.parts)
    if recipe.shorts or any(part.kind == "shot" for part in recipe.parts.values()):
        report["blender_review"] = {
            "guide": "3d-creation",
            "workflow": "blender-loop",
            "preview": "astrally blender --blend shot.blend --preview look-r01",
            "review": (
                "For self-contained Blender shots, Codex inspects each PNG and rechecks "
                "matched frames after rebuilding. Preserve required checks and timed playback. "
                "Obtain independent still acceptance before a full-quality sequence."
            ),
        }
    if recipe.pixel_source:
        report["pixel_plan"] = split_plan(recipe.pixel_source)
    if recipe.pixel_layers:
        report["pixel_plan"] = {
            "backend": "Lispect",
            "tool": "astrally create-3d PARTS.json --pixels NEW_DIR --focus PART --probe X Y",
            "guide": "3d-creation",
            "layers": [layer.model_dump(exclude_defaults=True) for layer in recipe.pixel_layers],
            "review": "Check visible coverage and part identity. No hidden surfaces or depth."
            if recipe.pixel_layers[0].visible_only
            else "Check the composite, isolated part, revealed layers and motion on the rig",
        }
        if any(p.origin == "estimated" for p in recipe.pixel_layers):
            report["pixel_plan"]["review"] = "Estimated backing. Verify against independent views."
            report["pixel_plan"]["estimated"] = True
        elif recipe.pixel_layers[0].visible_only:
            report["pixel_plan"]["inference"] = inference_plan()
    surfaces = [
        name for name, part in recipe.parts.items() if part.kind not in {"rig", "shot", "fx"}
    ]
    if surfaces:
        report["surface_plan"] = {
            "parts": surfaces,
            "geometry": (
                "At closest framing, preserve silhouette, contact and deformation with a "
                "simple base mesh. Use subdivision where curvature needs it."
            ),
            "relief": (
                "Model visible relief or use true displacement. Reserve normal and bump "
                "maps for fine shading."
            ),
            "material": (
                "Keep base color free of cast shadows and reflections. Tune roughness, "
                "metallic and subsurface scattering to the approved material."
            ),
            "lighting": (
                "Compare neutral geometry and materials at fixed camera, time and exposure. "
                "Relight from left, right and rear. Check indirect light and shot playback "
                "at delivery resolution."
            ),
        }
    return report


def local(root: Path, name: str, suffix: str) -> Path:
    path = (root / name).resolve(strict=True)
    if (
        Path(name).is_absolute()
        or not path.is_relative_to(root.resolve())
        or not path.is_file()
        or path.suffix.lower() != suffix
    ):
        raise ValueError(f"Expected a local {suffix} file: {name}")
    return path


def check_solids(report: dict) -> None:
    parts = report["parts"]
    if not parts or report["boolean_approximate"] is not False:
        raise ValueError("Expected verified Sculta solids and exact booleans")
    for name, row in parts.items():
        if (
            row.get("watertight") is not True
            or row.get("consistent_winding") is not True
            or any(
                row.get(key) != 0
                for key in (
                    "non_manifold_edges",
                    "non_manifold_verts",
                    "boundary_edges",
                    "degenerate_faces",
                    "nan_verts",
                )
            )
            or row.get("signed_volume", 0) <= 0
        ):
            raise ValueError(f"Invalid Sculta solid: {name}")


def stage(recipe: Creation, root: Path, work: Path, timeout: int) -> tuple[dict, dict]:
    master = local(root, recipe.master, ".blend") if recipe.master else None
    job = {"master": str(master) if master else None, "parts": {}}
    stats = {}
    paths = {}
    for name, part in recipe.parts.items():
        if part.kind == "region":
            raise ValueError(f"{name}: assign a geometry owner before staging a region")
        if part.engine == "Blender":
            if not master or not part.objects:
                raise ValueError(f"{name}: select existing objects in a .blend master")
        else:
            if not part.source or not part.size_m:
                raise ValueError(f"{name}: supply source and expected XYZ size_m")
            paths[name] = local(root, part.source, ".sculta")
            patch = paths[name].with_suffix(".pbr.json")
            if patch.is_symlink():
                raise ValueError(f"{name}: use a local material patch")
            if paths[name].with_suffix(".transfer.glb").exists():
                raise ValueError(f"{name}: keep rig transfers in the Blender master")

    compiled = {}
    for name, part in recipe.parts.items():
        row = job["parts"][name] = part.model_dump()
        if name not in paths:
            continue
        source = paths[name]
        if source not in compiled:
            glb = work / f"{name}.glb"
            info = compile_model(source, glb, timeout=timeout)
            if info.get("transfer") or info["skins"] or info["animations"]:
                raise ValueError("Only static solids can be instanced")
            check_solids(info)
            compiled[source] = str(glb)
            stats[part.source] = {k: info[k] for k in ("sha256", "parts", "warnings")}
        row["glb"] = compiled[source]
    return job, stats


def assemble(
    recipe: Creation,
    root: Path,
    output: Path,
    blender: str | None,
    timeout: int,
    *,
    require_mcp: bool = False,
) -> dict:
    return _assemble_checked(
        recipe, root, output, blender, timeout, require_mcp=require_mcp,
        check_art=lambda: portrait_guard.verify(recipe, root),
    )


def _assemble_checked(recipe, root, output, blender, timeout, *, require_mcp, check_art):
    """Share stage mechanics with the separate pinned head-fit diagnostic."""
    from astrally.production.gates import guard_work

    guard_work(root, output, stage=5, method="3d")
    start = time.perf_counter()
    if output.suffix.lower() != ".blend" or output.exists() or output.is_symlink():
        raise ValueError("Choose a fresh .blend output path")
    if timeout <= 0:
        raise ValueError("Expected a positive timeout")
    artwork = check_art()
    ask_before_blender()
    use_bridge = creation_mcp.enabled(require_mcp)
    mcp = {}
    if use_bridge or any(p.kind in HUMANOIT_PARTS for p in recipe.parts.values()):
        mcp["astrally"] = asyncio.run(creation_mcp.check_recipe(recipe, plan(recipe)))
    output.parent.mkdir(parents=True, exist_ok=True)
    # Save beside the destination so relative library paths survive publication.
    draft = output.absolute().with_name(f".astrally-{uuid4().hex}.blend")
    with TemporaryDirectory() as folder:
        work = Path(folder)
        job, stats = stage(recipe, root, work, timeout)
        request = work / "job.json"
        audit = work / "audit.json"
        request.write_text(json.dumps(job))
        try:
            result = run_blender_script(
                Path(__file__).parent / "scripts/creation.py",
                [str(request), str(draft), str(audit)],
                blender_args=["--factory-startup", "--disable-autoexec"],
                blender_path=blender,
                timeout=timeout,
            )
            if not result.success or not audit.is_file():
                raise ValueError(
                    f"Blender staging failed: {(result.stdout + result.stderr)[-2400:]}"
                )
            saved = read_json(audit)
            digest = sha256(draft)
            if use_bridge:
                mcp["blender"] = asyncio.run(
                    creation_mcp.check_draft(draft, saved, blender, timeout)
                )
                if sha256(draft) != digest:
                    raise ValueError("Draft changed during Blender MCP inspection")
            proof = model_guard.verify(recipe.parts, saved, digest)
            game = game_checks.verify(recipe.parts, saved, digest)
            if sha256(draft) != digest:
                raise ValueError("Draft changed during geometry verification")
            saved.pop("scene_objects")
            if check_art() != artwork:
                raise ValueError("Character art changed during staging")
            os.link(draft, output)
        finally:
            draft.unlink(missing_ok=True)
    return dict(
        **artwork,
        output_path=str(output),
        sha256=digest,
        solids=stats,
        reopened=saved,
        model_guard={**model_guard.plan(recipe.parts), **proof},
        **game,
        mcp=mcp,
        elapsed_s=time.perf_counter() - start,
        visual_review="pending",
    )


def command(args: argparse.Namespace) -> int:
    try:
        if args.require_mcp and (
            not (args.plan or args.out or args.game_ready) or args.recipe.suffix.lower() != ".json"
        ):
            raise ValueError(
                "--require-mcp requires a JSON recipe and --plan, --out or --game-ready"
            )
        root = args.recipe.resolve().parent
        recipe = None
        settings = {
            k: getattr(args, k)
            for k in ("edge", "min_area", "max_parts")
            if getattr(args, k) is not None
        }
        if args.recipe.suffix.lower() in {".png", ".jpg", ".jpeg"}:
            if not (args.plan or args.separate or args.infer):
                raise ValueError("Use --separate, --infer or --plan for an image")
            source = PixelSource(image=args.recipe.resolve().name, **settings)
            parts = {}
            report = {"pixel_plan": split_plan(source)}
        else:
            if settings:
                raise ValueError("Set edge, min_area and max_parts in the recipe's pixel_source")
            recipe = Creation.model_validate(read_json(args.recipe))
            source, parts = recipe.pixel_source, recipe.parts
            report = plan(recipe)
            if args.art_check:
                evidence = portrait_guard.verify(recipe, root)
                if not evidence:
                    raise ValueError("No character, face or hair in recipe")
                report.update(evidence)
            if args.plan and creation_mcp.enabled(args.require_mcp):
                report["mcp"] = {"astrally": asyncio.run(creation_mcp.check_recipe(recipe, report))}
        if (args.examples or args.lights) and not args.infer:
            raise ValueError("--examples and --lights require --infer")
        if args.infer:
            from astrally.direct.scene_infer import infer

            if args.reference is not None:
                raise ValueError("--reference requires --pixels")
            report["inference"] = infer(
                source,
                parts,
                recipe,
                root,
                args.infer,
                examples=args.examples,
                lights=args.lights,
                focus=args.focus,
                probes=args.probe,
            )
        elif args.pixels:
            from astrally.direct.pixel_stack import review

            report["pixels"] = review(
                recipe,
                root,
                args.pixels,
                focus=args.focus,
                probes=args.probe,
                reference=args.reference,
            )
        elif args.focus or args.probe or args.reference:
            raise ValueError("Use --pixels or --infer for part inspection")
        if args.separate:
            from astrally.direct.part_split import separate

            if not source:
                raise ValueError("--separate requires pixel_source or a flat PNG or JPEG")
            report["separation"] = separate(source, parts, root, args.separate)
        if args.game_ready:
            report["game_export"] = game_ready.build(
                recipe, root, args.game_ready, args.blender_path, args.timeout, args.require_mcp
            )
            report["output_path"] = str(args.game_ready / "asset.glb")
        if args.out:
            report.update(
                assemble(
                    recipe,
                    root,
                    args.out,
                    args.blender_path,
                    args.timeout,
                    require_mcp=args.require_mcp,
                )
            )
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            json.dumps(dict(success=False, error=str(exc))) if args.json else str(exc),
            file=sys.stderr,
        )
        return 2
    matched = report.get("pixels", {}).get("comparison", {}).get("exact", True)
    if args.json:
        print(json.dumps(dict(success=matched, **report)))
    elif not args.quiet:
        print(report.get("output_path") or json.dumps(report, indent=2))
    return 0 if matched else 1


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "create-3d", help="Route parts, stage a Blender scene or inspect layered pixel passes"
    )
    parser.add_argument("recipe", type=Path, help="astrally.creation/1 JSON or flat PNG/JPEG")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--plan", action="store_true", help="List engines and checks without building"
    )
    mode.add_argument(
        "--art-check", action="store_true", help="Verify reviewed artwork before staging"
    )
    mode.add_argument(
        "--game-ready", type=Path, metavar="DIR", help="CurioMesh and glTF-Transform game export"
    )
    mode.add_argument("-o", "--out", type=Path, help="New .blend staging revision")
    mode.add_argument("--pixels", type=Path, metavar="DIR", help="New Lispect pixel review")
    mode.add_argument("--separate", type=Path, metavar="DIR", help="Split visible image regions")
    mode.add_argument(
        "--infer",
        type=Path,
        metavar="DIR",
        help="Estimate semantics, hidden backing and relative depth",
    )
    parser.add_argument("--examples", type=Path, help="Named example layers for --infer")
    parser.add_argument(
        "--lights", type=Path, help="RGB light powers and shadow passes for --infer"
    )
    parser.add_argument("--edge", type=int, help="Flat image neighbour tolerance (0–255)")
    parser.add_argument("--min-area", type=int, help="Merge small islands across weak edges")
    parser.add_argument("--max-parts", type=int, help="Layer limit including residual (2–255)")
    parser.add_argument("--focus", help="Inspect this part or estimate what is behind it")
    parser.add_argument(
        "--probe",
        type=int,
        nargs=2,
        action="append",
        default=[],
        metavar=("X", "Y"),
        help="Inspect all hits at this pixel, top left origin",
    )
    parser.add_argument("--reference", help="Compare with a recipe-relative RGBA8 PNG")
    parser.add_argument("--blender-path")
    parser.add_argument(
        "--require-mcp",
        action="store_true",
        help="Require Astrally MCP for a JSON plan and Rust Blender MCP for staging",
    )
    parser.add_argument("--timeout", type=int, default=600)
    parser.set_defaults(func=command)
