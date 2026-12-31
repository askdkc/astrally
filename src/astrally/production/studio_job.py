"""Immutable inputs and dispatch rules for the built-in Blender production adapters."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from astrally.docs.production import production_root
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json, sha256
from astrally.scripts.cel_law import tool_path, verify_program

from . import board, host_policy, retired


class Input(Record):
    path: Text
    sha256: Sha

    @classmethod
    def pin(cls, path):
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or linked production input: {path}")
        host_policy.enforce([path])
        return cls(path=str(path.resolve()), sha256=retired.check(sha256(path)))

    def check(self):
        retired.check(self.sha256)
        path = Path(self.path)
        if path.resolve() != path or not path.is_file() or sha256(path) != self.sha256:
            raise ValueError(f"Changed production input: {path.name}")
        return path


class Studio(Record):
    kind: Literal["blender", "character", "film"]
    scene: Input | None = None
    artwork: Input | None = None
    humanoit: Literal["portrait", "female-bob"] | None = None
    layered_mouth: Literal[True] | None = None
    automatic_design: Literal[True] | None = None
    audio: Input | None = None
    original: Input | None = None
    frames: int = Field(ge=1, le=1048574)
    fps: int = Field(ge=1, le=240)
    samples: int = Field(ge=1, le=4096)
    timeline: dict[Name, int]

    @property
    def drafting(self):
        return self.kind == "character" and self.artwork is None and self.humanoit is not None

    @property
    def scratch(self):
        return self.kind == "character" and not self.drafting and self.scene is None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.automatic_design and not self.layered_mouth:
            raise ValueError("Original designs require layered mouth measurements")
        if self.layered_mouth and not self.drafting:
            raise ValueError("Lip layers require a new character proposal")
        if self.kind == "film":
            if self.frames < 2 or not {1, self.frames} <= set(self.timeline.values()):
                raise ValueError("Film requires targets on the first and last frames")
            if len(set(self.timeline.values())) != len(self.timeline):
                raise ValueError("Duplicate film frame")
        elif self.original or self.audio or self.frames != 1:
            raise ValueError("Audio and frame ranges require film mode")
        if any(not 1 <= n <= self.frames for n in self.timeline.values()):
            raise ValueError("Target frame outside the pinned timeline")
        if self.kind == "character" and (not self.humanoit or (self.scene and not self.artwork)):
            raise ValueError("Character production needs --board and --humanoit")
        if (self.artwork or self.humanoit) and (
            self.kind == "blender"
            or (self.kind == "film" and not (self.artwork and self.humanoit and self.scene))
        ):
            raise ValueError("A film with a cast requires --scene, --board and --humanoit")
        return self

    def stages(self):
        checks = dict(editable=1000000, brief=1000000, geometry=1000000)
        if self.drafting:
            return {"master": dict(master_art=1000000)}
        if self.kind == "character":
            checks.update(topology=1000000, construction=1000000)
        if self.scratch:
            return {
                "sculpt": dict(**checks, character_fit=1000000, fabric=1000000, relighting=1000000),
                "rig": dict(rig=1000000, deformation=1000000, performance=1000000),
            }
        if self.kind == "character":
            return {
                "character": dict(**checks, rig=1000000, character_fit=1000000, performance=1000000)
            }
        if self.kind == "film":
            if self.original:
                checks["original_video"] = 950000
            if self.artwork:
                checks["rig"] = 1000000
            return {
                "keyframes": checks,
                "preview": dict(timeline=1000000, motion=1000000),
                "cut": dict(master=1000000),
            }
        return {"scene": checks}

    def check(self):
        for asset in (self.scene, self.artwork, self.audio, self.original):
            if asset:
                asset.check()
        if self.artwork:
            design = character_board(self.artwork.check()).board
            if self.kind == "character":
                if not design.construction:
                    raise ValueError("Missing character construction studies")
                if set(self.timeline) != {
                    v for s in design.cast.values() for v in s.model_dump().values()
                }:
                    raise ValueError("Character targets differ from reviewed cast")


def route(
    task,
    engine,
    *,
    scene=None,
    artwork=None,
    frames=None,
    fps=None,
    audio=None,
    humanoit=None,
    original=None,
):
    film = (
        frames
        or fps
        or audio
        or original
        or re.search(
            r"映画|動画|映像|短編|アニメーション|ムービー|\b(film|movie|animation|video|animated)\b",
            task,
            re.I,
        )
    )
    cast = (
        artwork
        or humanoit
        or re.search(
            r"3[dD]キャラ|キャラクター|人物モデル|顔モデル|リギング|\b(character|avatar|rigged|humanoid)\b",
            task,
            re.I,
        )
    )
    spatial = scene or re.search(
        r"立体|モデリング|ブレンダー|blender|3[dD]|\.blend\b|\b(glb|mesh)\b", task, re.I
    )
    if engine == "auto":
        engine = "film" if film else "character" if cast else "blender" if spatial else "still"
    if cast and engine in ("still", "blender"):
        raise ValueError("Character work requires the character or cast film gateway")
    if engine == "film" and cast and not (scene and artwork and humanoit):
        raise ValueError("Character films need a fitted --scene, --board and --humanoit")
    if engine == "still" and (scene or artwork or frames or fps or audio or humanoit):
        raise ValueError("Studio inputs cannot be used by the still adapter")
    if engine == "film" and (not frames or not fps):
        raise ValueError("Specify the director's exact film --frames and --fps")
    if engine != "film" and (frames or fps or audio or original):
        raise ValueError("Use --engine film for timed output")
    return engine


def character_board(lock):
    from .art import check_file

    state = board.checked(lock)
    design = state.board
    if not isinstance(design, board.TurnaroundBoard) or not design.cast:
        raise ValueError("Expected a reviewed v3 character board with a cast")
    board.require_character_art(design)
    for asset in design.character_art.values():
        check_file(asset.resolve(lock.parent))
    return state


def configure(
    kind, sources, names, *, scene, artwork, humanoit, audio, frames, fps, samples, original=None
):
    if kind == "still":
        return None
    if scene and scene.suffix.lower() != ".blend":
        raise ValueError("Supply a packed Blender scene")
    if kind == "character" and not artwork and not scene and humanoit:
        if names:
            raise ValueError("Character design uses fixed front and three-quarter pairs")
        if not sources:
            names.extend(["a_front", "a_three_quarter", "b_front", "b_three_quarter"])
    elif kind == "character":
        if not (artwork and humanoit):
            raise ValueError("Character production needs --board and --humanoit")
        if sources or names:
            raise ValueError("Character views come from the reviewed board")
        state = character_board(artwork.resolve())
        if not state.board.construction:
            raise ValueError("Character board requires construction studies for every actor")
        if (
            not scene
            and state.board.character_style not in ("photoreal", "non-humanoid")
            and (
                len(state.board.cast) != 1
                or not all(p.face_masks for p in state.board.construction.values())
            )
        ):
            raise ValueError("Scratch anime requires one lead and eight pinned face masks")
        if not scene and state.board.character_style not in ("photoreal", "non-humanoid"):
            if samples is not None and samples != 8:
                raise ValueError("Anime face replay requires --samples 8")
            samples = 8
        targets = {v for sheets in state.board.cast.values() for v in sheets.model_dump().values()}
        sources.update(
            {
                p.id: p.image.resolve(artwork.resolve().parent)
                for p in state.board.panels
                if p.id in targets
            }
        )
    if kind == "film" and not sources and not names:
        names.extend(["first", "last"])
    timeline = {}
    for name in list(sources) or names or ["main"]:
        frame = 1
        if kind == "film":
            if name == "last":
                frame = frames
            elif re.fullmatch(r"f[0-9]+", name):
                frame = int(name[1:])
            elif name != "first":
                raise ValueError("Use first, last or fNUMBER (one based) for film targets")
        timeline[name] = frame
    return Studio(
        kind=kind,
        scene=Input.pin(scene) if scene else None,
        artwork=Input.pin(artwork) if artwork else None,
        humanoit=humanoit,
        audio=Input.pin(audio) if audio else None,
        original=Input.pin(original) if original else None,
        frames=frames or 1,
        fps=fps or 24,
        samples=64 if samples is None else samples,
        timeline=timeline,
    )


def binary(name):
    path = Path("/Applications/Blender.app/Contents/MacOS/Blender")
    if name == "blender" and path.is_file():
        return path
    found = shutil.which(name, path=tool_path())
    if not found:
        raise ValueError(f"Missing production engine: {name}")
    return Path(found).resolve(strict=True)


def tools():
    return production_root() / ".agents/skills"


def sources(spec):
    from . import live_sessions, studio_adapter, studio_blender, studio_character, studio_movie

    paths = [
        Path(m.__file__) for m in (studio_adapter, studio_blender, studio_movie, studio_character)
    ]
    paths.extend([Path(__file__), Path(live_sessions.__file__), binary("blender")])
    if spec.kind == "character":
        from . import character_standard, studio_master

        character_standard.profiles()
        paths.extend(
            Path(__file__).with_name(n + ".py")
            for n in ("face_replay", "face_edges", "face_passes", "_face_blender", "face_parts")
        )
        paths.extend(
            tools() / "japanimation-workflow/references" / name
            for name in (
                "character-3d.md",
                "character-pack.md",
                "character-prompt.md",
                "character-modeling.md",
            )
        )
        paths.extend(
            [
                Path(character_standard.__file__),
                Path(studio_master.__file__),
                Path(__file__).with_name("_studio_performance.py"),
            ]
        )
        paths.extend(
            production_root() / "examples/fab-assets" / name for name in character_standard.CATALOG
        )
    if spec.automatic_design:
        paths.append(Path(__file__).with_name("portrait_layout.py"))
    if spec.layered_mouth:
        paths.append(Path(__file__).with_name("mouth_layer.py"))
    if spec.scratch:
        from . import studio_forge, volume

        paths.extend(
            [
                Path(studio_forge.__file__),
                Path(volume.__file__),
                Path(__file__).with_name("_studio_skin.py"),
            ]
        )
    for skill, module in [
        ("blender-asset-qa", "qa_check"),
        ("blender-character-rigging", "rig_check"),
    ]:
        for file in (module + ".py", "_bpyx.py"):
            paths.append(tools() / skill / "scripts" / file)
    if spec.kind == "film":
        paths.extend([binary("ffmpeg"), binary("ffprobe")])
    return fingerprint([sha256(p) for p in paths])


def approval(root, plan, baseline, go, *, rig=False):
    """Only an explicit operator action can pin the reviewed board for staging."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from .ai_team import signing_key

    pin = baseline["lock_sha256"]
    path = root / ("rig-go.json" if rig else "director-go.json")
    prefix = "astrally.rig-go/1 " if rig else "astrally.director-go/1 "
    if path.is_symlink():
        raise ValueError("Linked director decision")
    if go is not None:
        if go != pin:
            raise ValueError("Director GO differs from the reviewed quality board")
        if not path.exists():
            key = signing_key(plan.review_key)
            signature = key.sign((prefix + pin).encode())
            board.write_once(path, dict(board=pin, operator=os.getuid(), signature=signature.hex()))
    if not path.exists():
        if not rig and ((root / "pending").exists() or any(root.glob("r[0-9]*"))):
            raise ValueError("Missing director decision on an existing revision")
        return None
    record = read_json(path)
    if record["board"] != pin or record["operator"] != os.getuid():
        raise ValueError("Stale director decision")
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(plan.review_key))
    try:
        key.verify(bytes.fromhex(record["signature"]), (prefix + pin).encode())
    except InvalidSignature as exc:
        raise ValueError("Unverified director GO") from exc
    return sha256(path)


def prove(required, observed, failed):
    return verify_program(
        f"""
(defthm all-frames ((n i64)) (requires (= n {required}))
  (and (> n 0) (= n {observed}) (= {failed} 0)))
""",
        1,
        subject="reopened production coverage",
    )


def signed_inputs(project, plan):
    """A registered job cannot detach a signed production input from its earlier receipts."""
    from . import gates

    spec = plan.studio
    paths = [
        project,
        *(a.check() for a in (spec.scene, spec.artwork, spec.audio, spec.original) if a),
    ]
    roots = {root for p in paths if (root := gates.project_root(p, required=False))}
    if not roots:
        return None
    if len(roots) != 1:
        raise ValueError("Studio inputs span different signed productions")
    root = roots.pop()
    intent, _ = gates.contract(root)
    if intent.request != plan.task or bool(intent.cast) != bool(spec.artwork):
        raise ValueError("The brief or cast differs from the signed production")
    bindings = {}
    if spec.artwork:
        bindings[(5, "board")] = spec.artwork.sha256
    if spec.kind == "film":
        if not spec.scene or (intent.frames, intent.fps) != (spec.frames, spec.fps):
            raise ValueError("Signed films require the reviewed scene and exact edit clock")
        bindings[(10, "source")] = spec.scene.sha256
    stage = 11 if spec.kind == "film" else 5
    result = gates.require(root, stage, method="3d", bindings=bindings)
    return result["receipt_sha256"]
