"""One host-selected CG job. The model cannot choose the operation, gates or destination."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from astrally import creation, creation_mcp
from astrally.direct.shot import Recipe
from astrally.harness.intent import assess
from astrally.harness.runner import Go
from astrally.mcp import local, project_path
from astrally.movie.project import fingerprint, read_json, sha256
from astrally.project_instructions import USAGE, ensure_project

from . import board, gates, model_guard
from .fit import require_fit


class Job:
    """Pin host inputs before exposing the stdio server, then recheck at each boundary."""

    def __init__(self, args: argparse.Namespace):
        self.intent = assess(
            args.task, operation="production", target=args.target, prior_task=args.prior_task
        )
        if not self.intent["dispatch"] or self.intent["review_required"]:
            raise ValueError(f"Director preflight blocked CG: {self.intent['reason']}")
        from .host_policy import enforce, require_gateway

        require_gateway()

        self.root = args.root.resolve(strict=True)
        enforce([self.root], server=True)
        self.lock = local(self.root, args.board)
        self.go = local(self.root, args.go)
        self.cameras = local(self.root, args.cameras) if args.cameras else None
        self.out = project_path(self.root, args.out)
        self.resuming = self.out.is_dir() and (self.out / "request.json").is_file()
        if (
            (self.out.exists() and not self.resuming)
            or self.out.is_symlink()
            or (self.resuming and (self.out / "workflow.json").exists())
        ):
            raise ValueError("Choose a fresh workflow output directory")
        self.shot = args.shot
        self.profile = args.humanoit
        self.operation = "render" if args.render else "reconstruct" if args.reconstruct else "parts"
        self.recipe = local(self.root, args.render or args.parts) if not args.reconstruct else None
        if args.render:
            if not self.shot or not args.reviewed_sha256:
                raise ValueError("Render requires --shot and the exact --reviewed-sha256")
        elif self.shot or args.reviewed_sha256:
            raise ValueError("--shot and --reviewed-sha256 are only for --render")
        if args.require_mcp and not args.parts:
            raise ValueError("--require-mcp is a create-3d assembly option")
        self.require_mcp = bool(args.parts and creation_mcp.enabled(args.require_mcp))
        self.production = gates.project_root(self.root, required=args.require_production)
        for root in {self.root, self.production} - {None}:
            if self.out.relative_to(root).parts[0] in {"assets", "characters", "prototypes"}:
                raise ValueError("Keep workflow output outside inventoried input directories")
        self.pins = self._inputs()
        if (
            args.render
            and self.pins[str(self.recipe.relative_to(self.root))] != args.reviewed_sha256
        ):
            raise ValueError("Changed reviewed recipe")
        self.state = self._artwork()
        self.cast = self.state.board.cast
        if self.cameras and not self.cast:
            raise ValueError("Character cameras require a cast")
        if self.cast and not self.profile:
            raise ValueError("Select the host's Humanoit preflight profile with --humanoit")
        if self.operation == "reconstruct" and not self.cast:
            raise ValueError("Automatic character reconstruction requires a cast")
        self.missing: set[str] = set()
        self.absent: set[Path] = set()
        self.parts = None
        if self.operation == "parts":
            self.parts = self._parts()
        self.recheck()
        ensure_project(self.root)
        for name in ("AGENTS.md", USAGE):
            self.pins[name] = sha256(local(self.root, name))

        if self.resuming:
            prior = read_json(local(self.out, "request.json"))
            if prior.get("inputs") != self.pins or prior.get("intent") != self.intent:
                raise ValueError("Changed workflow inputs on resume")

    def _inputs(self):
        paths = [self.lock, self.go]
        if self.recipe:
            paths.append(self.recipe)
        if self.cameras:
            paths.append(self.cameras)
        return {str(p.relative_to(self.root)): sha256(p) for p in paths}

    def _artwork(self):
        state = board.checked(self.lock)
        design = state.board
        if not isinstance(design, board.TurnaroundBoard):
            raise ValueError("Workflow requires a version 3 board with an explicit cast")
        if design.request != self.intent["task"].strip():
            raise ValueError("Board request differs from the director task")
        board.require_character_art(design)
        if design.cast and design.character_style != "non-humanoid":
            from .portrait_guard import board_evidence

            board_evidence(state, self.lock.parent, design.cast)
        go = Go.model_validate(read_json(self.go))
        if go.board_sha256 != state.digest or go.user.casefold() == "astra":
            raise ValueError("Expected user GO for this exact locked board")
        return state

    def _parts(self):
        spec = creation.Creation.model_validate(read_json(self.recipe))
        if spec.pixel_layers or spec.pixel_source or spec.shorts:
            raise ValueError("Use a dedicated assembly recipe without pixel or shot workflows")
        if spec.master:
            master = local(self.recipe.parent, spec.master)
            spec.master = str(master.relative_to(self.root))
            self.pins[spec.master] = sha256(master)
        if spec.character_art:
            pin = spec.character_art.board
            if pin.resolve(self.recipe.parent).resolve() != self.lock.resolve():
                raise ValueError("Character art must use the workflow board")
            pin.file = str(self.lock.relative_to(self.root))
            for review in spec.character_art.candidate_reviews.values():
                path = review.resolve(self.recipe.parent)
                review.file = str(path.relative_to(self.root))
                self.pins[review.file] = review.sha256
        creation.portrait_guard.verify(spec, self.root)
        if not model_guard.plan(spec.parts)["required_parts"]:
            raise ValueError("Assembly requires at least one volume subject to model_guard")
        for name, part in spec.parts.items():
            if part.kind in creation.HUMANOIT_PARTS and not self.cast:
                raise ValueError(f"{name}: character work requires a reviewed cast")
            if part.engine == "Blender" and spec.master and part.objects:
                continue
            if part.engine != "Sculta" or not part.size_m or not part.source:
                raise ValueError(f"{name}: incomplete component assignment or missing size_m")
            path = project_path(self.recipe.parent, part.source)
            if path.name != part.source:
                raise ValueError("Use simple .sculta filenames in workflow assemblies")
            for suffix in (".pbr.json", ".transfer.glb"):
                companion = path.with_suffix(suffix)
                self.absent.add(companion)
            if path.exists():
                if not path.is_file():
                    raise ValueError(f"Expected a Sculta file: {path}")
                part.source = str(path.relative_to(self.root))
                self.pins[part.source] = sha256(path)
            else:
                self.missing.add(part.source)
                self.absent.add(path)
                part.source = str((self.out / "sources" / part.source).relative_to(self.root))
        return spec

    def recheck(self):
        if any(path.exists() or path.is_symlink() for path in self.absent):
            raise ValueError("Unexpected Sculta source or implicit companion file")
        for name, digest in self.pins.items():
            if sha256(local(self.root, name)) != digest:
                raise ValueError(f"Workflow input changed: {name}")
        paths = [self.root, self.out, *(self.root / name for name in self.pins)]
        if any(
            path.resolve() != path or gates.project_root(path, required=False) != self.production
            for path in paths
        ):
            raise ValueError("Workflow path or production root changed")
        if self._artwork().digest != self.state.digest:
            raise ValueError("Changed board")
        if self.operation == "render":
            recipe = Recipe.model_validate(read_json(self.recipe))
            recipe.inputs(self.recipe.parent)
            board.check_recipe(recipe, self.recipe.parent, self.lock, self.shot)
            return require_fit(self.state, self.lock.parent, self.recipe)
        return {}

    def approval(self):
        if self.production is None:
            return None
        plan, pin = gates.contract(self.production)
        if plan.request != self.intent["task"]:
            raise ValueError("Task differs from the signed director request")
        director = gates.authorities(self.production, plan, pin).roles["director"]
        if Go.model_validate(read_json(self.go)).user != director.name:
            raise ValueError("Board GO must name the production director")
        render = self.operation == "render"
        record = gates.require(
            self.root, 11 if render else 5, method="3d", bindings={(5, "board"): sha256(self.lock)}
        )
        if self.cast and record["files"][5].get("cameras") != (
            sha256(self.cameras) if self.cameras else None
        ):
            raise ValueError("Use the camera setup approved at stage 05")
        if render:
            pins = record["files"][10]
            if pins.get("render_recipe", pins["recipe"]) != sha256(self.recipe):
                raise ValueError("Unapproved production render recipe")
        return record["receipt_sha256"]

    def inventory(self):
        from .gate_evidence import discover

        fit = self.recheck()
        return dict(
            task=self.intent["task"],
            operation=self.operation,
            board_sha256=self.state.digest,
            cast=list(self.cast),
            panels=[p.model_dump() for p in self.state.board.panels],
            resources=discover(self.root),
            fit=fit,
            inputs=self.pins,
            production_receipt=self.approval(),
        )

    def plan(self):
        from .supervision import route

        return dict(**self._operation_plan(), workflows=route(self.intent["task"]))

    def _operation_plan(self):
        self.recheck()
        if self.parts:
            return dict(
                recipe=self.parts.model_dump(exclude_unset=True),
                routing=creation.plan(self.parts),
                author_sculta=sorted(self.missing),
            )
        if self.operation == "render":
            return dict(shot=self.shot, reviewed_recipe=read_json(self.recipe))
        return dict(subjects=list(self.cast), directions=list(board.TURNAROUND))

    def prepare(self, sources: dict[str, str]):
        self.recheck()
        if sources.keys() != self.missing or any(not text.strip() for text in sources.values()):
            raise ValueError(
                f"Supply exactly these nonempty Sculta sources: {sorted(self.missing)}"
            )
        evidence = dict(
            sources={k: hashlib.sha256(v.encode()).hexdigest() for k, v in sources.items()}
        )
        if self.cast:
            from .preflight import preflight

            with TemporaryDirectory() as folder:
                path = Path(folder) / "review"
                report = preflight(self.lock, self.cameras, path)
                if report["conflicts"] or report["unmeasured"]:
                    raise ValueError("Resolve conflicting or unmeasured opposing views first")
                evidence["preflight"] = report
                if not self.cameras:
                    evidence["cameras"] = read_json(path / "registration/cameras.json")
        return evidence

    def _assemble(self, sources):
        folder = self.out / "sources"
        folder.mkdir()
        for name in self.missing:
            with (folder / name).open("x", encoding="utf-8") as stream:
                stream.write(sources[name])
        target = self.out / "stage.blend"
        result = creation.assemble(
            self.parts, self.root, target, None, 600, require_mcp=self.require_mcp
        )
        guard = result["model_guard"]
        if guard["status"] != "proved" or guard["source_sha256"] != sha256(target):
            raise ValueError("Missing or stale reopened geometry proof")
        return result

    def execute(self, evidence, sources):
        from .dispatch_guard import prove_dispatch
        from .host_policy import enforce, require_gateway
        from .transitions import POLICY_SHA256

        require_gateway()

        enforce([self.root], server=True)
        if evidence["workflow_sha256"] != POLICY_SHA256:
            raise ValueError("Changed workflow policy")

        if prove_dispatch(self, evidence, sources) != evidence["dispatch_proof"]:
            raise ValueError("Changed Lispect dispatch proof")
        if fingerprint(self.inventory()) != evidence["inventory_sha256"]:
            raise ValueError("Inventory or signed approvals changed. Restart the workflow")
        from astrally.harness.runner import locked

        self.out.parent.mkdir(parents=True, exist_ok=True)
        journal = self.out.parent / f".{self.out.name}.workflow"
        if journal.is_symlink():
            raise ValueError("Linked workflow journal")
        with locked(journal):
            if self.resuming:
                prior = read_json(local(self.out, "request.json"))
                if (self.out / "workflow.json").exists() or fingerprint(prior) != fingerprint(
                    evidence
                ):
                    raise ValueError("Changed or already consumed workflow request")
                if self.operation != "reconstruct":
                    # Preserve partial files. Never let a new attempt consume them as input.
                    self.out.rename(
                        self.out.with_name(f"{self.out.name}.interrupted-{uuid4().hex}")
                    )
            if not self.resuming or self.operation != "reconstruct":
                self.out.mkdir(exist_ok=False)
                board.write_once(self.out / "request.json", evidence)
            return self._run(evidence, sources)

    def _run(self, evidence, sources):
        if self.parts:
            result = self._assemble(sources)
        elif self.operation == "reconstruct":
            from .reconstruct import reconstruct

            cameras = self.cameras
            if not cameras:
                cameras = self.out / "cameras.json"
                if not self.resuming or not cameras.exists():
                    board.write_once(cameras, evidence["prepared"]["cameras"])
                if cameras.is_symlink():
                    raise ValueError("Linked reconstruction cameras")
            if sha256(cameras) != evidence["prepared"]["preflight"]["source_sha256"]:
                raise ValueError("Cameras differ from opposing view preflight")
            result = reconstruct(self.lock, cameras, self.out / "geometry")
        else:
            take = self.out / "take"
            result = board.render(self.lock, self.shot, self.recipe, take)
            board.verify(self.lock, self.shot, take)
        if fingerprint(self.inventory()) != evidence["inventory_sha256"]:
            raise ValueError("Workflow inputs or approvals changed during execution")
        if fingerprint(read_json(self.out / "request.json")) != fingerprint(evidence):
            raise ValueError("Workflow request changed during execution")
        for name, digest in evidence["prepared"]["sources"].items():
            if sha256(local(self.out / "sources", name)) != digest:
                raise ValueError(f"Changed authored source: {name}")
        from .visual import request

        challenge = request(
            self.operation,
            self.state.digest,
            fingerprint(result),
            {"request": sha256(self.out / "request.json")},
            ["artistic_quality", "whole", "reference_fidelity", "naturalness"]
            + (["identity", "anatomy"] if self.cast else []),
        )
        record = dict(
            version="astrally.agent-workflow/1",
            review_request=challenge,
            request_sha256=sha256(self.out / "request.json"),
            result=result,
            visual_review="pending",
            art_approved=False,
            certified=False,
        )
        board.write_once(self.out / "workflow.json", record)
        return dict(
            review_id=challenge["review_id"],
            report=str(self.out.relative_to(self.root) / "workflow.json"),
            sha256=sha256(self.out / "workflow.json"),
            visual_review="pending",
            art_approved=False,
            certified=False,
        )
