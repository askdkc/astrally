"""Restricted stdio capability for a single host-authorized CG revision."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import sys
from pathlib import Path
from typing import Annotated

from PIL import Image
from pydantic import Field

from astrally import creation_mcp
from astrally.docs.production import agent_context
from astrally.mcp import compact, context_page
from astrally.movie.project import fingerprint
from astrally.production.host_policy import enforce
from astrally.production.transitions import POLICY_SHA256, next_tool
from astrally.production.workflow import Job


def create_server(job: Job):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ImageContent, ToolAnnotations

    class WorkflowServer(FastMCP):
        async def call_tool(self, name, arguments):
            enforce([job.root], server=True)
            # FastMCP normally discards extra fields. Reject attempted overrides explicitly.
            tool = next((t for t in await self.list_tools() if t.name == name), None)
            if not tool or set(arguments or {}) - tool.inputSchema["properties"].keys():
                raise ValueError("Unknown workflow tool or argument")
            return await super().call_tool(name, arguments)

    server = WorkflowServer(
        "astrally",
        instructions=(
            "One host-selected CG job. Call astrally_workflow_status for the next step. "
            "Read astrally://agent/context or every astrally_context page in order. "
            "The locked artwork is already local. Retrieve every panel by ID with "
            "astrally_workflow_artwork before planning. Execution creates a review candidate only."
        ),
        log_level="WARNING",
    )
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    write = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    # A stdio server has one client. Serialize transitions including cancellation and retries.
    lock = asyncio.Lock()
    next_cursor = ""
    panels = {p.id: p for p in job.state.board.panels}
    pending = set(panels)
    evidence = dict(
        workflow_sha256=POLICY_SHA256,
        intent=job.intent,
        operation=job.operation,
        inputs=job.pins,
        out=str(job.out.relative_to(job.root)),
        shot=job.shot,
        require_mcp=job.require_mcp,
        panels={},
    )
    sources = {}
    step = next_tool(None, job.cast, pending)

    def advance(done):
        nonlocal step
        step = "blocked"
        step = next_tool(done, job.cast, pending)

    def expect(name):
        if step != name:
            raise ValueError(f"Workflow blocked. Current step: {step}")

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_workflow_status() -> str:
        """Report the required next call. Status cannot grant or advance approval."""
        return compact(
            dict(
                next=step,
                resuming=job.resuming,
                workflow_sha256=POLICY_SHA256,
                operation=job.operation,
                task=job.intent["task"],
                cursor=next_cursor if step == "astrally_context" else None,
                pending_panels=sorted(pending) if step == "astrally_workflow_artwork" else [],
                artwork_source={
                    panel: str((job.lock.parent / p.image.file).relative_to(job.root))
                    for panel, p in panels.items()
                },
                art_approved=False,
                certified=False,
            )
        )

    @server.resource("astrally://agent/context", mime_type="application/json")
    async def context() -> str:
        """Full handoff. Keep this material out of blind review."""
        async with lock:
            text = compact(agent_context())
            if step == "astrally_context":
                evidence["context_sha256"] = hashlib.sha256(text.encode()).hexdigest()
                advance("astrally_context")
            return text

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_context(
        cursor: str = "", size: Annotated[int, Field(ge=256, le=32000)] = 16000
    ) -> str:
        """Read the next context page. Pass next_cursor as cursor until null."""
        nonlocal next_cursor
        async with lock:
            expect("astrally_context")
            if cursor != next_cursor:
                raise ValueError("Read the context pages in sequence")
            page = context_page(cursor, size)
            next_cursor = page["next_cursor"]
            if next_cursor is None:
                evidence["context_sha256"] = page["sha256"]
                advance("astrally_context")
            return compact(page)

    if job.cast:

        @server.tool(annotations=readonly, structured_output=False)
        async def astrally_face_inventory() -> str:
            """Verify live MCP, template inventory, Humanoit and Lispect for this cast."""
            from astrally.face.fitting import prepare_humanoit
            from astrally.face.gate import preflight, prove

            async with lock:
                expect("astrally_face_inventory")
                gate = await preflight(server.get_context().session)
                fit, _ = await asyncio.to_thread(prepare_humanoit, job.profile)
                proof = await asyncio.to_thread(prove, True, gate["inventory"], fitting=fit)
                evidence["character"] = dict(
                    **gate, profile=job.profile, humanoit=fit, fit_proof=proof
                )
                advance("astrally_face_inventory")
                return compact(evidence["character"])

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_workflow_inventory() -> str:
        """Check the board, GO, library and applicable signed stages. List every panel."""
        async with lock:
            expect("astrally_workflow_inventory")
            data = await asyncio.to_thread(job.inventory)
            evidence.update(
                inventory_sha256=fingerprint(data),
                board_sha256=data["board_sha256"],
                production_receipt=data["production_receipt"],
            )
            advance("astrally_workflow_inventory")
            return compact(data)

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_workflow_artwork(panel: str):
        """Retrieve a locked panel by ID for visual inspection."""
        async with lock:
            expect("astrally_workflow_artwork")
            if panel not in panels:
                raise ValueError("Unknown board panel")
            asset = panels[panel].image
            path = asset.resolve(job.lock.parent)
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != asset.sha256:
                raise ValueError("Panel changed during inspection")
            with Image.open(path) as image:
                item = ImageContent(
                    type="image",
                    mimeType=Image.MIME[image.format],
                    data=base64.b64encode(raw).decode("ascii"),
                )
            evidence["panels"][panel] = asset.sha256
            pending.discard(panel)
            advance("astrally_workflow_artwork")
            return item

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_plan() -> str:
        """Plan from the original brief. Only author the listed missing Sculta sources."""
        async with lock:
            expect("astrally_plan")
            plan = await asyncio.to_thread(job.plan)
            if job.require_mcp:
                plan["mcp"] = await creation_mcp.check_recipe(job.parts, plan["routing"])
            evidence["plan"] = plan
            advance("astrally_plan")
            return compact(plan)

    @server.tool(annotations=readonly, structured_output=False)
    async def astrally_workflow_prepare(
        sculta: dict[str, Annotated[str, Field(max_length=1_000_000)]] | None = None,
    ) -> str:
        """Bind fixed checks and any new filename-to-Sculta text to a single candidate."""
        from astrally.production.dispatch_guard import prove_dispatch

        async with lock:
            expect("astrally_workflow_prepare")
            prepared = await asyncio.to_thread(job.prepare, sculta or {})
            sources.update(sculta or {})
            evidence["prepared"] = prepared
            evidence["dispatch_proof"] = await asyncio.to_thread(
                prove_dispatch, job, evidence, sources
            )
            advance("astrally_workflow_prepare")
            return compact(dict(candidate_sha256=fingerprint(evidence), checks=prepared))

    @server.tool(annotations=write, structured_output=False)
    async def astrally_workflow_execute(candidate_sha256: str) -> str:
        """Execute the exact prepared candidate once. Review and certification remain pending."""
        nonlocal step
        async with lock:
            expect("astrally_workflow_execute")
            if fingerprint(evidence) != candidate_sha256:
                raise ValueError("Candidate differs from prepared inputs")
            step = "blocked"
            if context_page("", 256)["sha256"] != evidence["context_sha256"]:
                raise ValueError("Production guidance changed. Restart the workflow")
            if (
                next_tool("astrally_workflow_prepare", job.cast, pending)
                != "astrally_workflow_execute"
            ):
                raise ValueError("Missing execution capability")
            try:
                result = await asyncio.to_thread(job.execute, evidence, sources)
            except (TimeoutError, InterruptedError):
                # A new session repeats live preflight and binds the same prepared job.
                step = "resume_required"
                raise
            advance("astrally_workflow_execute")
            return compact(result)

    return server


def serve(args: argparse.Namespace) -> int:
    try:
        server = create_server(Job(args))
    except (ValueError, OSError, ImportError, KeyError, TypeError) as exc:
        print(f"astrally agent workflow: {exc}", file=sys.stderr)
        return 2
    server.run(transport="stdio")
    return 0


def register(actions: argparse._SubParsersAction) -> None:
    parser = actions.add_parser("workflow", help="Serve one guarded CG job over MCP stdio")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--task", required=True, help="Verbatim director request")
    parser.add_argument("--target")
    parser.add_argument("--prior-task")
    parser.add_argument("--board", required=True, help="Project-relative v3 board lock")
    parser.add_argument("--go", required=True, help="Host-supplied board GO file")
    parser.add_argument("--cameras", help="Existing approved character camera setup")
    parser.add_argument(
        "--require-production", action="store_true", help="Fail if signed production is absent"
    )
    parser.add_argument("--out", required=True, help="Fresh project-relative revision directory")
    parser.add_argument("--humanoit", choices=("portrait", "female-bob"))
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--parts", help="Pinned create-3d recipe for Blender assembly")
    operation.add_argument("--reconstruct", action="store_true", help="Fit the reviewed cast")
    operation.add_argument("--render", help="Reviewed board render recipe")
    parser.add_argument("--shot", help="Board shot ID for --render")
    parser.add_argument("--reviewed-sha256", help="Independently reviewed --render recipe digest")
    parser.add_argument(
        "--require-mcp", action="store_true", help="Require Blender MCP for --parts"
    )
    parser.set_defaults(func=serve)
