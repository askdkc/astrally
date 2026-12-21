"""MCP handshake, repository inventory and Lispect checks for face actors."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from astrally.movie.project import read_json, sha256

DATA = Path(__file__).with_name("data")
GEOMETRY = {
    "bob": "853df88c29a4bc92c9960489154cd5ffe89df65cc8e5ef8684181e211c199d5a",
    "female": "fa63da0a0c2252adf74259cb3c037a5c5d7e8cf7bc460d99c89f345b15a0d3b5",
}
MESHES = {
    "bob": ("hair/data/Hair-Fur/CC0/Mint-Hair.blend", "Bob Haircut", 15296, 18676),
    "female": ("master/data/gym-fitness-ladies/master.blend", "Anatomy", 4636, 9195),
}


def inventory():
    import numpy as np

    from astrally.master.cli import BUNDLED

    from .templates.cli import IDS, read_asset

    heads = {}
    for key in IDS:
        asset, _ = read_asset(key)
        heads[key] = dict(
            name=asset["design"]["name"],
            status=asset["status"],
            styles=[entry["source"] for entry in asset["hair"]["looks"].values()],
        )
    masters = {}
    for key, folder in BUNDLED.items():
        desc = read_json(folder / "asset.json")
        if sha256(folder / "master.blend") != desc["source_sha256"]:
            raise ValueError(f"Changed master {key}")
        masters[key] = dict(rig=desc["rig"], objects=desc["body"])
    templates = {}
    for key, (source, obj, nv, nt) in MESHES.items():
        digest = sha256(DATA.parents[1] / source)
        path = DATA / f"{key}.npz"
        with np.load(path, allow_pickle=False) as mesh:
            xyz, tri = mesh["xyz"], mesh["tri"]
            actual = hashlib.sha256(
                xyz.astype("<f4").tobytes() + tri.astype("<i4").tobytes()
            ).hexdigest()
            if (
                actual != GEOMETRY[key]
                or str(mesh["sha256"]) != digest
                or xyz.shape != (nv, 3)
                or tri.shape != (nt, 3)
                or not np.isfinite(xyz).all()
                or tri.min() < 0
                or tri.max() >= nv
            ):
                raise ValueError(f"Invalid derived geometry for {key}")
        templates[key] = dict(
            source=source,
            object=obj,
            source_sha256=digest,
            mesh_sha256=sha256(path),
            vertices=nv,
            triangles=nt,
        )
    from .sample import DIGEST, SAMPLE

    return dict(
        heads=heads,
        masters=masters,
        templates=templates,
        samples={SAMPLE: dict(sha256=DIGEST, status="candidate", profile="female-bob")},
    )


def prove(connected, assets, components=None, *, fitting=None, comparisons=None):
    """Only integers from measured facts enter the proof."""
    counts = [
        int(bool(connected)),
        len(assets["heads"]),
        len(assets["masters"]),
        len(assets["templates"]),
    ]
    conditions = [
        f"(= {counts[0]} 1)",
        f"(>= {counts[1]} 10)",
        f"(>= {counts[2]} 2)",
        f"(= {counts[3]} 2)",
    ]
    if fitting is not None:
        conditions.extend(
            [
                f"(= {fitting['vertices']} 4636)",
                f"(= {len(fitting['radii'])} 72)",
                f"(> {min(fitting['active'])} 0)",
                f"(> {fitting['placement']['fit']['scale']} 0)",
            ]
        )
    if components is not None:
        required = list(MESHES)
        if comparisons is not None:
            required.extend(["locks", "shirt", "vest", "collar_l", "collar_r"])
            for name in ("front", "left", "right", "left34", "right34", "back34"):
                old, new = comparisons[name]
                if not all(type(x) is int and 0 <= x <= 1000000 for x in (old, new)):
                    raise ValueError("Invalid reference measurement")
                conditions.append(f"(< {new} {old})")
        for key in required:
            facts = components.get(key, {})
            for field in ("points", "opaque", "pixels"):
                count = facts.get(field, 0)
                if type(count) is not int or not 0 <= count <= 2**31 - 1:
                    raise ValueError("Invalid template evidence")
                conditions.append(f"(> {count} 0)")
    program = (
        "(defthm actor-ready ((n i64)) (requires (= n 1)) (and (= n 1) "
        + " ".join(conditions)
        + "))\n"
    )
    exe = shutil.which("lispect")
    if not exe:
        raise ValueError("Lispect required for the MCP actor gate")
    run = subprocess.run(
        [exe, "--json", "verify", "-"], input=program, capture_output=True, text=True, timeout=30
    )
    if run.returncode:
        raise ValueError("Lispect rejected MCP connection or template evidence")
    answer = json.loads(run.stdout)
    if (
        answer.get("ok") is not True
        or answer.get("theorems") != 1
        or answer.get("obligations") != 2
    ):
        raise ValueError("Incomplete Lispect proof")
    return dict(
        verifier="lispect",
        program=program,
        result=answer,
        sha256=hashlib.sha256(program.encode()).hexdigest(),
    )


async def preflight(session):
    if session.client_params is None:
        raise ValueError("Initialize MCP before the actor build")
    await asyncio.wait_for(session.send_ping(), timeout=5)
    assets = await asyncio.to_thread(inventory)
    proof = await asyncio.to_thread(prove, True, assets)
    return dict(connected=True, inventory=assets, preflight=proof)


def verify_live(directory):
    report = read_json(directory / "report.json")
    files = {
        "mcp-lispect.json": "mcp_lispect",
        "gaussians.npy": "checkpoint_sha256",
        "viewer.html": "viewer_sha256",
        "rig.json": "rig_sha256",
    }
    for name, key in files.items():
        if sha256(directory / name) != report.get(key):
            raise ValueError(f"Missing or changed actor artifact: {name}")
    gate = read_json(directory / "mcp-lispect.json")
    if not gate.get("connected") or not gate.get("humanoit"):
        raise ValueError("Missing MCP or Humanoit evidence")
    parts = gate.get("components", {}) if report["profile"] == "female-bob" else None
    comparisons = gate["comparisons"] if report.get("refinement") else None
    prove(
        gate["connected"],
        gate["inventory"],
        parts,
        fitting=gate["humanoit"],
        comparisons=comparisons,
    )


async def connect(args):
    try:
        return await _request(args)
    except Exception as exc:
        # AnyIO wraps server/tool failures in nested exception groups.
        while getattr(exc, "exceptions", None):
            exc = exc.exceptions[0]
        raise ValueError(f"Astrally MCP: {exc}") from exc


async def _request(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    workflow = getattr(args, "workflow", None)
    paths = [
        *([args.source] if args.source else []),
        *([args.output] if args.output else []),
        *([args.audio] if args.audio else []),
    ]
    root = Path(os.path.commonpath([str(p.absolute().parent.resolve()) for p in paths]))
    while not root.exists():
        root = root.parent
    env = {
        k: os.environ[k]
        for k in ("PATH", "PYTHONPATH", "HOME", "TMPDIR", "VIRTUAL_ENV", "ASTRALLY_HUMANOIT_HOME")
        if k in os.environ
    }
    if args.models:
        env["ASTRALLY_ACTOR_MODELS"] = str(args.models.absolute())
    if args.humanoit:
        env["ASTRALLY_HUMANOIT_HOME"] = str(args.humanoit.absolute())
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "astrally.cli", "mcp", "--root", str(root)], env=env
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        result = await asyncio.wait_for(client.initialize(), timeout=15)
        if result.serverInfo.name != "astrally":
            raise ValueError("Unexpected MCP server")
        await asyncio.wait_for(client.send_ping(), timeout=5)
        names = {t.name for t in (await client.list_tools()).tools}
        if not {"astrally_face_inventory", "astrally_face_actor"} <= names:
            raise ValueError("MCP actor tools unavailable")
        if workflow or args.live:
            check = await client.call_tool("astrally_face_inventory", {})
            if check.isError:
                raise ValueError(check.content[0].text)
            if workflow:
                if "astrally_face_workflow" not in names:
                    raise ValueError("MCP face workflow unavailable")
                response = await client.call_tool("astrally_face_workflow", workflow)
                if response.isError:
                    raise ValueError(response.content[0].text)
                return json.loads(response.content[0].text)
            from .performance import serve

            verify_live(args.source)
            cancel = threading.Event()
            try:
                await asyncio.to_thread(
                    serve, args.source, args.bind, args.port, args.http_port, args.subject, cancel
                )
            finally:
                cancel.set()
            return {}

        def rel(p):
            return str((p.absolute().parent.resolve() / p.name).relative_to(root))

        if args.sample:
            if "astrally_face_sample" not in names:
                raise ValueError("MCP sample tool unavailable")
            sample = await client.call_tool(
                "astrally_face_sample",
                dict(
                    sample=args.sample,
                    out=rel(args.output),
                    audio=rel(args.audio) if args.audio else None,
                ),
            )
            if sample.isError:
                raise ValueError(sample.content[0].text)
            return json.loads(sample.content[0].text)
        response = await client.call_tool(
            "astrally_face_actor",
            dict(
                source=rel(args.source),
                out=rel(args.output),
                audio=rel(args.audio) if args.audio else None,
                credit=args.credit,
                profile=args.profile,
                device=args.device,
            ),
        )
        if response.isError:
            raise ValueError(response.content[0].text)
        return json.loads(response.content[0].text)
