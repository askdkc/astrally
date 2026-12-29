"""Publish a new editable reduction and its decoded, checked game GLB together."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field

from astrally import creation_mcp
from astrally.blender_bridge.first_use import ask_before_blender
from astrally.blender_bridge.runner import run_blender_script
from astrally.movie.project import Record, read_json, sha256
from astrally.production import model_guard
from astrally.production.gates import guard_work
from astrally.scripts.cel_law import verify_program
from astrally.surface import game_mesh

REDUCIBLE = {"prop", "nature"}
STATIC = REDUCIBLE | {"mechanical", "vehicle", "accessory"}
SCRIPTS = Path(__file__).parents[1] / "scripts"


class Export(Record):
    method: Literal["lod", "quads", "keep"]
    smooth: bool = False
    max_triangles: int = Field(ge=4, le=2**31 - 1)


def plan(recipe):
    settings = recipe.game_export
    if len(recipe.parts) != 1 or not recipe.master:
        raise ValueError("game_export needs one part in a Blender master")
    part = next(iter(recipe.parts.values()))
    if len(part.objects) != 1 or part.kind not in STATIC:
        raise ValueError("game_export needs one named static prop, natural or mechanical mesh")
    if settings.method != "keep" and part.kind not in REDUCIBLE:
        raise ValueError("Use keep to preserve mechanical, vehicle and accessory geometry")
    if settings.smooth and settings.method == "keep":
        raise ValueError("keep preserves the source shading")
    return dict(
        **settings.model_dump(),
        object=part.objects[0],
        reduction="CurioMesh 1.1.0" if settings.method != "keep" else "none",
        compression="glTF-Transform / EXT_meshopt_compression",
        tool="astrally create-3d parts.json --game-ready NEW_DIR",
        verification="Lispect",
        status="pending",
    )


def prove(settings, saved, decoded, raw_bytes, packed_bytes):
    before, after = saved["before"], saved["after"]
    expected = {"lod": "NATIVE", "quads": "TRIAD_Q_LITE", "keep": "keep"}[settings.method]
    if saved["engine"] != expected:
        raise ValueError("Unexpected reducer")
    n = after["triangles"]
    original = before["triangles"]
    got = decoded["triangles"]
    values = [
        original,
        n,
        got,
        after["quads"],
        after["defects"],
        raw_bytes,
        packed_bytes,
        saved["geometry"]["triangles"],
        after["flat_faces"],
    ]
    if any(type(x) is not int or not 0 <= x < 2**63 for x in values):
        raise ValueError("Invalid game export measurements")
    checks = model_guard.claims({"mesh": saved["geometry"]}, 1)
    relation = "=" if settings.method == "keep" else "<"
    checks.extend(
        [
            f"({relation} n {original})",
            f"(<= n {settings.max_triangles})",
            f"(= n {got})",
            f"(= n {saved['geometry']['triangles']})",
            f"(= {after['defects']} 0)",
            f"(> {packed_bytes} 0)",
            f"(< {packed_bytes} {raw_bytes})",
        ]
    )
    if after["uv"] and any("TEXCOORD_0" not in p["attrs"] for p in decoded["primitives"]):
        raise ValueError("Missing exported UV coordinates")
    for uv in after["layouts"]:
        if type(uv["valid_uv"]) is not int or not 0 <= uv["valid_uv"] < 2**32:
            raise ValueError("Invalid UV evidence")
        checks.append(f"(= {uv['valid_uv']} n)")
    if settings.smooth:
        checks.append(f"(= {after['flat_faces']} 0)")
    if settings.method == "quads":
        if after["quads"] >= 2**32:
            raise ValueError("Invalid quad count")
        checks.append(f"(= n (* 2 {after['quads']}))")
    source = f"""(defthm game-export ((n i64))
  (requires (= n {n}))
  (and {" ".join(checks)}))
"""
    proof = verify_program(
        source,
        1,
        subject=(
            f"game export triangles {original}->{n}/{settings.max_triangles}, decoded {got}, "
            f"defects {after['defects']}, bytes {raw_bytes}->{packed_bytes}"
        ),
    )
    return source, proof


def pack(tools, work, timeout):
    proc = subprocess.run(
        ["node", str(SCRIPTS / "game_pack.mjs"), str(tools), str(work)],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode:
        raise ValueError(f"glTF-Transform failed: {proc.stderr[-1600:]}")
    return json.loads(proc.stdout)


def build(recipe, root, out, blender, timeout, require_mcp=False):
    from astrally.creation import local
    from astrally.creation import plan as creation_plan

    if not recipe.game_export or timeout <= 0:
        raise ValueError("Use game_export and a positive timeout")
    config = plan(recipe)
    master = local(root, recipe.master, ".blend")
    out = out.absolute()
    guard_work(root, master, out, stage=5, method="3d")
    if out.exists() or out.is_symlink():
        raise ValueError("Choose a fresh game-ready directory")
    tools = Path(os.getenv("ASTRALLY_GAME_TOOLS", Path(sys.prefix) / "astrally-tools")).resolve()
    if not shutil.which("node") or not (tools / "node_modules/@gltf-transform/core").is_dir():
        raise ValueError("Install Node and glTF-Transform under ASTRALLY_GAME_TOOLS")
    if config["method"] != "keep" and not (tools / "curiomesh/__init__.py").is_file():
        raise ValueError("Extract CurioMesh 1.1.0 under ASTRALLY_GAME_TOOLS/curiomesh")
    ask_before_blender()
    use_bridge = creation_mcp.enabled(require_mcp)
    mcp = {}
    if use_bridge:
        mcp["astrally"] = asyncio.run(creation_mcp.check_recipe(recipe, creation_plan(recipe)))
    original = sha256(master)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".astrally-game-") as folder:
        work = Path(folder)
        job = dict(
            **config, master=str(master), tools=str(tools), parts=recipe.model_dump()["parts"]
        )
        (work / "job.json").write_text(json.dumps(job))
        run = run_blender_script(
            SCRIPTS / "game_ready.py",
            [str(work)],
            blender_args=["--factory-startup", "--disable-autoexec"],
            blender_path=blender,
            timeout=timeout,
        )
        if not run.success or not (work / "measured.json").is_file():
            raise ValueError(f"CurioMesh/Blender failed: {(run.stdout + run.stderr)[-2000:]}")
        saved = read_json(work / "measured.json")
        draft = work / "asset.blend"
        digest = sha256(draft)
        if use_bridge:
            mcp["blender"] = asyncio.run(creation_mcp.check_draft(draft, saved, blender, timeout))
        saved.pop("scene_objects")
        geometry = model_guard.verify(recipe.parts, saved, digest)
        game = game_mesh.verify(recipe.parts, saved, digest)
        packed = pack(tools, work, timeout)
        sizes = [(work / name).stat().st_size for name in ("raw.glb", "asset.glb")]
        source, proof = prove(recipe.game_export, saved, packed["decoded"], *sizes)
        (work / "checks.lisp").write_text(source)
        files = ["asset.blend", "raw.glb", "asset.glb", "checks.lisp"]
        hashes = {name: sha256(work / name) for name in files}
        if any(hashes[key] != packed["sha256"][key] for key in ("raw.glb", "asset.glb")):
            raise ValueError("GLB changed after decoding")
        if hashes["asset.blend"] != digest or sha256(master) != original:
            raise ValueError("Source or saved mesh changed during verification")
        report = dict(
            **config,
            source_sha256=original,
            files=hashes,
            raw_bytes=sizes[0],
            packed_bytes=sizes[1],
            reopened=saved,
            transform=packed,
            lispect=proof,
            model_guard=geometry,
            **game,
            mcp=mcp,
            visual_review="pending",
        )
        report["status"] = "technical_checks_passed"
        (work / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        )
        (work / "job.json").unlink()
        (work / "measured.json").unlink()
        work.rename(out)
    return report
