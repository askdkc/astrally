"""Create one pinned AI production in a fresh directory, or resume its exact registration."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter

from astrally.harness.intent import assess
from astrally.movie.project import Name, read_json, sha256
from astrally.scripts.cel_law import verify_program

from . import (
    ai_team,
    blender_gateway,
    gateway,
    host_policy,
    initialization,
    project_resources,
    reference_score,
    registered_layers,
    studio_adapter,
    studio_job,
    supervision,
    transitions,
)
from .board import write_once

DEFAULT_REVISIONS = reference_score.ROUNDS


def _new(
    project,
    task,
    sources,
    names,
    blender=None,
    guides=(),
    studio=None,
    white_background=False,
    earring_vertices=None,
    *,
    one_shot=False,
    layer_stack=False,
):
    bundle = {}
    if blender:
        bundle, panels = blender_gateway.inputs(blender, guides)
        if any(k not in panels or sha256(v) != sha256(panels[k]) for k, v in sources.items()):
            raise ValueError("Explicit artwork differs from registered panel")
        sources = {**panels, **sources}
    elif guides:
        raise ValueError("Lash guides require a Blender registration")
    if not task or not task.strip():
        raise ValueError("Supply --task for a new production")
    intent = assess(task, operation="production")
    if not intent["dispatch"] or intent["review_required"]:
        raise ValueError("Director preflight blocked production")
    if project.exists() or project.is_symlink() or not project.parent.is_dir():
        raise ValueError("Choose a new project directory under an existing parent")
    if names and sources:
        raise ValueError("Use --view only for a generated board")
    names = list(sources) or names or ["main"]
    if len(set(names)) != len(names):
        raise ValueError("Repeated gateway view")
    views = {}
    pins = {}
    for index, name in enumerate(names):
        TypeAdapter(Name).validate_python(name)
        if sources:
            src = sources[name]
            host_policy.enforce([src])
            if src.is_symlink() or not src.is_file():
                raise ValueError("Missing or linked reference")
            src = src.resolve(strict=True)
            key = f"art/{name}{src.suffix.lower()}"
            pins[key] = sha256(src)
        else:
            key = f"art/{name}.png"
        views[name] = dict(
            reference=key,
            minimum=980000 if bundle else 950000,
            regional_minimum=reference_score.MINIMUM,
            layer_index=index if layer_stack else None,
        )
    if layer_stack:
        if studio or bundle or not 2 <= len(names) <= registered_layers.MAX_LAYERS:
            raise ValueError("Layer stacks require 2–64 ordered stills")
        if sources:
            registered_layers.composite(sources.values())
    if sources:
        seen = set()
        for source in sources.values():
            gateway.validate_artwork(source.resolve().parent, [source.name], seen=seen)
    verify_program(gateway.LAW, 1, subject="quality board")
    ai_team.preflight()
    key = ai_team.signing_key()
    public = key.public_key().public_bytes_raw().hex()
    worker = blender_gateway.Worker if bundle else ai_team.Worker
    workers = {k: worker(k, task, public) for k in ai_team.ROLES}
    if studio:
        workers = {k: studio_adapter.Worker(k, task, public, studio) for k in ai_team.ROLES}
    plan = supervision.Plan(
        version=gateway.VERSION,
        task=task,
        producer="Astrally maker",
        profile="general",
        review_key=public,
        references=pins,
        views=views,
        programs=ai_team.program_pins(workers),
        blender={n: sha256(p) for n, p in bundle.items()} or None,
        studio=studio,
        white_background=white_background or None,
        earring_vertices=earring_vertices,
        slide_track=blender_gateway.exposure_plan(sources) if bundle and "髪留め" in task else None,
        stages=studio.stages()
        if studio
        else blender_gateway.thresholds(earring_vertices)
        if bundle
        else {"artwork": dict(editable=1000000, brief=1000000)},
    )
    supervision.policy(plan)
    project.mkdir(mode=0o700)
    if sources:
        (project / "art").mkdir()
        for name, source in sources.items():
            shutil.copyfile(source, project / views[name]["reference"])
    for name, file in bundle.items():
        dest = project / "portrait" / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(file, dest)
    if bundle:
        blender_gateway.check_inputs(project, plan)
    path = project / "job.json"
    write_once(path, plan.model_dump(exclude_none=True))
    if one_shot:
        from .one_shot import seal_request

        seal_request(project, plan)
        return
    initialization.initialize(project, path, sha256(path), project / "history")


def produce(
    project,
    *,
    task=None,
    sources=None,
    views=None,
    budget=None,
    layered_mouth=False,
    layer_stack=False,
    prepare_only=False,
    blender=None,
    guides=(),
    edits=None,
    white_background=False,
    earring_vertices=None,
    engine="auto",
    scene=None,
    artwork=None,
    humanoit=None,
    frames=None,
    fps=None,
    audio=None,
    original=None,
    samples=None,
    go=None,
    rig_go=None,
    one_shot=False,
    through_art=False,
):
    if through_art and not one_shot:
        raise ValueError("--through-art requires --one-shot")
    if one_shot:
        if (
            sources
            or views
            or layer_stack
            or prepare_only
            or blender
            or guides
            or edits
            or white_background
            or earring_vertices
            or engine not in ("auto", "character")
            or scene
            or artwork
            or audio
            or frames
            or fps
            or original
            or go
            or rig_go
            or samples
            or humanoit not in (None, "portrait")
        ):
            raise ValueError(
                "One-shot accepts only a fresh original character brief or its sealed directory"
            )
        if not project.exists():
            engine, humanoit, layered_mouth = "character", "portrait", True
    if earring_vertices is not None and not blender:
        raise ValueError("Pin earrings at registration")
    if white_background and not blender:
        raise ValueError("Choose white background at portrait registration")
    if budget is not None and (type(budget) is not int or budget < 1):
        raise ValueError("Expected a positive trial budget")
    if project.is_symlink():
        raise ValueError("Linked AI project")
    project = project.resolve()
    if not project.exists():
        host_policy.enforce([Path.cwd(), project])
        inputs = dict(
            scene=scene,
            artwork=artwork,
            humanoit=humanoit,
            frames=frames,
            fps=fps,
            audio=audio,
            original=original,
        )
        if (
            rig_go is not None
            or go is not None
            or (blender and (engine != "auto" or any(v is not None for v in inputs.values())))
        ):
            raise ValueError("Cannot combine new studio inputs with portrait registration or GO")
        sources = dict(sources or {})
        views = list(views or [])
        kind = "still" if blender else studio_job.route(task or "", engine, **inputs)
        if layer_stack and (kind != "still" or blender):
            raise ValueError("Layer stacks require the still engine")
        if layered_mouth and (kind != "character" or artwork or scene or sources or views):
            raise ValueError("Layered mouths require new original character drawings")
        if kind == "still" and samples is not None:
            raise ValueError("Samples require a Blender adapter")
        if kind == "character" and artwork:
            from .studio_master import assemble

            intent = assess(task or "", operation="production")
            if not intent["dispatch"] or intent["review_required"]:
                raise ValueError("Director preflight blocked board assembly")
            inputs["artwork"] = assemble(artwork, task)
        studio = studio_job.configure(kind, sources, views, **inputs, samples=samples)
        if layered_mouth:
            studio = studio.model_copy(
                update={"layered_mouth": True, "automatic_design": True if one_shot else None}
            )
        if studio and studio.original and not sources:
            from .studio_movie import originals

            with TemporaryDirectory() as tmp:
                for name, image in originals(studio, studio.timeline):
                    path = Path(tmp).resolve() / (name + ".png")
                    image.save(path)
                    sources[name] = path
                _new(project, task, sources, [], studio=studio)
        else:
            _new(
                project,
                task,
                sources,
                views,
                blender,
                guides,
                studio,
                white_background,
                earring_vertices,
                one_shot=one_shot,
                layer_stack=layer_stack,
            )
    elif (
        task is not None
        or layered_mouth
        or layer_stack
        or sources
        or views
        or blender
        or guides
        or engine != "auto"
        or any(
            v is not None for v in (scene, artwork, humanoit, frames, fps, audio, samples, original)
        )
    ):
        raise ValueError("Resume with the project alone. Use a new path for changed inputs")
    if one_shot:
        from .one_shot import execute

        return execute(project, budget or DEFAULT_REVISIONS, through_art=through_art)
    registration = project_resources.registration(project)
    if not registration or registration[0] != project or not registration[1]:
        raise ValueError("Expected an initialized AI gateway project")
    job = registration[1]
    path = Path(job.plan)
    host_policy.enforce(
        [Path.cwd(), project, path, Path(job.out)],
        job=(path, job.pin, Path(job.out), transitions.POLICY_SHA256),
    )
    if sha256(path) != job.pin:
        raise ValueError("Changed AI production plan")
    plan = supervision.Plan.model_validate(read_json(path))
    if not plan.views:
        raise ValueError("Legacy plans cannot be run as AI gateway jobs")
    ai_team.signing_key(plan.review_key)
    if rig_go is not None and (go or prepare_only or not plan.studio or not plan.studio.scratch):
        raise ValueError("Rig GO requires a separate pending sculpt")
    if go is not None and (
        prepare_only or not plan.studio or plan.studio.kind == "blender" or plan.studio.drafting
    ):
        raise ValueError("Only a pending character or film board accepts GO")
    if prepare_only:
        return dict(
            status="plan_pinned",
            project=str(project),
            plan=str(path),
            pin=job.pin,
            history=job.out,
            certified=False,
            art_approved=False,
        )
    if edits and not plan.blender:
        raise ValueError("Edits require registered portrait")
    if plan.blender:
        budget = 1
    elif budget is None and any(view.regional_minimum for view in plan.views.values()):
        budget = DEFAULT_REVISIONS
    elif budget is None:
        # One character cycle includes the baseline, three repairs and three alternatives.
        budget = 7 if plan.studio and plan.studio.kind == "character" else 1
    result = supervision.run(
        path,
        job.pin,
        Path(job.out),
        None,
        budget,
        require_gateway=True,
        **({"rig_go": rig_go} if rig_go else {}),
        **({"director_go": go} if go is not None else {}),
        **({"portrait_edits": edits} if edits is not None else {}),
    )
    if plan.studio:
        result["engine"] = plan.studio.kind
        result["required_stages"] = list(plan.stages)
        if plan.studio.kind == "character" and plan.studio.artwork:
            result["character_board"] = str(plan.studio.artwork.check())
        if result["status"] == "awaiting_go":
            result["director_go_sha256"] = result["quality_board"]["lock_sha256"]
    result["project"] = str(project)
    result["board"] = str(
        Path(job.out) / ("master/work" if plan.studio and plan.studio.drafting else "board/work")
    )
    if result["accepted_base"]:
        result["artifact"] = str(Path(job.out) / result["accepted_base"] / "work")
    return result


def load_pose(path):
    from ._portrait_edit import validate

    def unique(pairs):
        item = dict(pairs)
        if len(item) != len(pairs):
            raise ValueError("Repeated pose edit key")
        return item

    edits = json.loads(path.read_bytes(), object_pairs_hook=unique)
    validate(edits)
    return edits


def command(args):
    try:
        sources = {}
        for pair in args.reference:
            name, sep, path = pair.partition("=")
            if not sep or not path or name in sources:
                raise ValueError("Use --reference VIEW=FILE once per view")
            sources[name] = Path(path)
        result = produce(
            args.project,
            task=args.task,
            sources=sources,
            views=args.view,
            budget=args.budget,
            layered_mouth=args.layered_mouth,
            layer_stack=args.layer_stack,
            one_shot=args.one_shot,
            through_art=args.through_art,
            prepare_only=args.prepare_only,
            engine=args.engine,
            scene=args.scene,
            artwork=args.board,
            humanoit=args.humanoit,
            frames=args.frames,
            fps=args.fps,
            audio=args.audio,
            original=args.original_video,
            samples=args.samples,
            go=args.go,
            rig_go=args.rig_go,
            blender=args.blender_registration,
            white_background=args.white_background,
            earring_vertices=args.earring_vertices,
            guides=args.lash_guide,
            edits=load_pose(args.blender_edits) if args.blender_edits else None,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["status"] in {"candidate", "plan_pinned", "design_reviewed"} else 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(
            json.dumps(dict(status="blocked", certified=False, error=str(exc)), ensure_ascii=False),
            file=sys.stderr,
        )
        return 2


def register(commands):
    parser = commands.add_parser("produce", help="Start or resume the four-role AI quality gateway")
    parser.add_argument("project", type=Path, help="New output directory or existing AI job")
    parser.add_argument("--task", help="Director's verbatim brief, only for new jobs")
    parser.add_argument(
        "--reference",
        action="append",
        default=[],
        metavar="VIEW=FILE",
        help="Pin a supplied image or existing artboard panel",
    )
    parser.add_argument(
        "--engine", choices=["auto", "still", "blender", "character", "film"], default="auto"
    )
    parser.add_argument("--scene", type=Path, help="Packed editable Blender master")
    parser.add_argument(
        "--board",
        type=Path,
        help="Reviewed v3 lock or character-board-input/1 for automatic assembly",
    )
    parser.add_argument("--humanoit", choices=["portrait", "female-bob"])
    parser.add_argument(
        "--one-shot",
        action="store_true",
        help="Run the signed original-character pipeline without terminal prompts",
    )
    parser.add_argument(
        "--through-art",
        action="store_true",
        help="Stop the one-shot pipeline at the independently reviewed artwork",
    )
    parser.add_argument(
        "--layered-mouth",
        action="store_true",
        help="Draw neutral lip layers on fresh original character artwork at registration",
    )
    parser.add_argument(
        "--layer-stack",
        action="store_true",
        help="Treat --reference or --view entries as RGBA layers, bottom first",
    )
    parser.add_argument("--frames", type=int)
    parser.add_argument("--fps", type=int)
    parser.add_argument("--original-video", type=Path, help="Pin and compare every original frame")
    parser.add_argument("--audio", type=Path, help="Approved full-length PCM WAV")
    parser.add_argument("--samples", type=int, help="Cycles samples per pixel (default 64)")
    parser.add_argument("--rig-go", help="Approve the measured sculpt and joint limits")
    parser.add_argument("--go", help="Director confirmation of a pending quality board SHA-256")
    parser.add_argument("--earring-vertices", type=int, nargs=2, metavar=("LEFT", "RIGHT"))
    parser.add_argument("--blender-registration", type=Path)
    parser.add_argument(
        "--white-background",
        action="store_true",
        help="Compare an opaque white composite and retain the transparent portrait",
    )
    parser.add_argument("--lash-guide", type=Path, action="append", default=[])
    parser.add_argument("--blender-edits", type=Path)
    parser.add_argument("--view", action="append", help="Required AI sample view, default main")
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Register the task for the gateway MCP without starting AI sessions",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=DEFAULT_REVISIONS,
        help="Maximum new measured revisions (default %(default)s)",
    )
    parser.set_defaults(func=command)
