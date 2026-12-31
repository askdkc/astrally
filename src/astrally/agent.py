"""Pass Astrally's production instructions to a caller-selected agent over stdin."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from astrally.docs import japanimation
from astrally.docs.production import agent_context, production_root
from astrally.docs.scene import scene_skills
from astrally.harness.intent import OPERATIONS, assess
from astrally.project_instructions import ensure_project


def dispatch(args: argparse.Namespace) -> int:
    try:
        if args.action == "context":
            from astrally.production.project_resources import registered_resources

            resources = registered_resources(Path.cwd())
            if args.resources_only:
                if resources is None:
                    raise ValueError("Run inside a registered astrally init project")
                print(json.dumps(resources, ensure_ascii=False, indent=2))
            else:
                print(json.dumps(agent_context(resources), ensure_ascii=False))
            return 0
        disposition = assess(
            args.task, operation=args.operation, target=args.target, prior_task=args.prior_task
        )
        if args.action == "preflight" or not disposition["dispatch"]:
            print(json.dumps(disposition, ensure_ascii=False))
            return 0 if disposition["dispatch"] else 3
        command = args.program
        if command[:1] == ["--"]:
            command = command[1:]
        if not command:
            raise ValueError("Supply an agent command after --")
        from astrally.production.gates import check, contract, project_root

        here = project_root(Path.cwd(), required=False)
        if here and args.production and args.production.resolve() != here:
            raise ValueError("Cannot switch production roots for an agent command")
        root = args.production or here
        if root:
            root = root.resolve(strict=True)
            plan, _ = contract(root)
            if plan.request != args.task:
                raise ValueError("Task differs from the original director request")
            check(root, 1)
            if plan.requires_cels:
                raise ValueError(
                    "Signed cel production cannot launch arbitrary agent programs. "
                    "Use the typed exposure sheet and production prepare gates."
                )
        ensure_project(root or Path.cwd())
        from astrally.production.supervision import route

        payload = {
            "workflows": route(args.task),
            "certified": False,
            "art_approved": False,
            "agent_context": agent_context(),
            "task": disposition["task"],
            "intent_guard": disposition,
            "scene_skills": scene_skills({"task": args.task}, args.genre),
        }
        if args.japanimation_character:
            folder = production_root() / japanimation.REFERENCES
            from astrally.production.character_standard import profiles

            payload["character_standard"] = profiles()
            payload["character_pack"] = japanimation.character_pack(folder)
            payload["character_sheet"] = japanimation.character_sheet(folder)
            payload["character_3d"] = japanimation.character_3d(folder)
            payload["character_prompt"] = japanimation.character_prompt(folder)
        # Only the user-supplied argv is executable. Task and skill text are UTF-8 data.
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode()
        return subprocess.run(command, input=data, check=False).returncode
    except (ValueError, OSError) as exc:
        print(f"astrally agent: {exc}", file=sys.stderr)
        return 2


def register(commands: argparse._SubParsersAction) -> None:
    from astrally.workflow_mcp import register as register_workflow

    agent = commands.add_parser("agent", help="Hand all production skills to an agent")
    actions = agent.add_subparsers(dest="action", required=True)
    from astrally.production.supervision import register as register_supervision

    register_workflow(actions)
    register_supervision(actions)
    context = actions.add_parser(
        "context", help="Print production instructions, SOUL, skills and prompts as JSON"
    )
    context.add_argument(
        "--resources-only",
        action="store_true",
        help="List local inputs in this initialized project",
    )
    context.set_defaults(func=dispatch)
    preflight = actions.add_parser(
        "preflight", help="Check a verbatim request without starting an agent"
    )
    run = actions.add_parser("run", help="Hand off to a trusted program without workflow isolation")
    for parser in (preflight, run):
        parser.add_argument(
            "--task", required=True, help="The director's verbatim request, not a rewrite"
        )
        parser.add_argument(
            "--target", help="Already verified cut/frame or candidate ID; never guess"
        )
        parser.add_argument("--operation", choices=OPERATIONS, default="auto")
        parser.add_argument(
            "--prior-task", help="Earlier verbatim line-art approval gate, while still pending"
        )
        parser.set_defaults(func=dispatch)
    run.add_argument(
        "--japanimation-character",
        action="store_true",
        help="Include the JAPANIMATION character pack, worksheet and full production prompt",
    )
    run.add_argument("--production", type=Path, help="Check task against the signed intent")
    run.add_argument("--genre", action="append", help="Override scene selection, repeatable")
    run.add_argument("program", nargs=argparse.REMAINDER, help="-- PROGRAM [ARG ...]")
