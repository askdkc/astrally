"""Register, select and reproduce isolated, local Blender character assets."""

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image
from pydantic import ValidationError

from astrally.blender_bridge.runner import blender_worker, resolve_blender
from astrally.costume.schema import check
from astrally.movie.project import fingerprint, read_json, sha256
from astrally.production.records import save

from . import gate
from .schema import Asset, Fit, Select

BUNDLED = {
    name: Path(__file__).with_name("data") / name
    for name in ("gym-fitness-ladies", "gym-fitness-hands")
}


# Only these exact source-and-descriptor pairs are stock construction bases.
BASE_PINS = {
    "gym-fitness-ladies": "024ce6e8cf9c4e85116577318fabe94f51c86f303a1468d9b3a1d3814c9e4a80",
    "gym-fitness-hands": "4651cc6b64e5a7fd35b3a80478ca2e9aa3a550062d5f0098a632d90fb8a94708",
}


def register(sub):
    pars = sub.add_parser("master", help="Register and fit reusable, pinned local body masters")
    ops = pars.add_subparsers(dest="operation", required=True)
    policy = ops.add_parser(
        "plan", help="Inspect fixed limits and the review digest for independent trust"
    )
    policy.add_argument("review", type=Path, nargs="?")
    policy.set_defaults(func=main)
    for op in ("install", "draft", "prepare", "register", "list", "fit", "verify", "schema"):
        p = ops.add_parser(op)
        p.set_defaults(func=main)
        if op == "schema":
            p.add_argument("kind", choices=["asset", "fit", "review", "trust"])
            continue
        if op != "prepare":
            p.add_argument("--library", type=Path, required=True)
        if op == "install":
            p.add_argument("template", choices=sorted(BUNDLED), help="Bundled body master")
        if op in {"draft", "prepare", "register"}:
            p.add_argument("descriptor", type=Path)
            p.add_argument("--scene", type=Path, required=True)
        if op in {"prepare", "register"}:
            p.add_argument("--review", type=Path, required=True)
        if op == "prepare":
            p.add_argument("--out", type=Path, required=True)
        if op == "register":
            p.add_argument("--signatures", type=Path, required=True)
        if op in {"fit", "verify"}:
            p.add_argument("--draft", action="store_true", help="Use the separate draft workspace")
            p.add_argument("recipe", type=Path)
            p.add_argument("--out", type=Path, required=True)


def source_digest(path):
    check(path.is_file() and 0 < path.stat().st_size <= 536870912, "invalid local master size")
    return sha256(path)


def _load(library, choice):
    root = library / choice.id / choice.revision
    check(
        root.resolve() == root
        and not (root / "asset.json").is_symlink()
        and (root / "asset.json").is_file(),
        "unknown master",
    )
    asset = Asset.model_validate(read_json(root / "asset.json"))
    check(
        asset.id == choice.id
        and asset.revision == choice.revision
        and fingerprint(asset.document()) == choice.pin,
        "master descriptor or revision changed",
    )
    scene = root / "master.blend"
    check(
        not scene.is_symlink() and source_digest(scene) == asset.source_sha256,
        "master file hash mismatch",
    )
    return asset, scene


def select(library, choice):
    asset, scene = _load(library.resolve(), choice)
    _require_approval(asset, scene)
    return asset, scene


def _require_approval(asset, scene):
    if BASE_PINS.get(asset.id) != fingerprint(asset.document()):
        check(
            (scene.parent / "approval.json").is_file(), "unapproved master: signed review required"
        )
        gate.verify_registered(scene.parent, asset)


def pinned_body(descriptor, scene):
    """Surface tools also accept a descriptor directly, including bundled bases."""
    asset = Asset.model_validate(read_json(descriptor))
    check(source_digest(scene) == asset.source_sha256, "pinned master changed")
    check(
        scene.resolve() == (descriptor.resolve().parent / "master.blend"),
        "expected the registered master beside its descriptor",
    )
    _require_approval(asset, scene.resolve())
    return asset.document()


def runner(src, work, asset, fit=None, *, review=None):
    worker = Path(__file__).with_name("worker.py")
    req = dict(asset=asset.document(), source=str(src), fit=fit.model_dump() if fit else None)
    req["review"] = review
    save(work / "input.json", req)
    cmd = [
        resolve_blender(),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "-t",
        "1" if review else "2",
        "--python-exit-code",
        "1",
        *blender_worker(
            worker,
            str(work / "input.json"),
            device="cpu" if review else "auto",
        ),
    ]
    with (work / "blender.log").open("x") as log:
        proc = subprocess.run(
            cmd, stdout=log, stderr=subprocess.STDOUT, timeout=3600 if review else 240, cwd=work
        )
    if proc.returncode:
        raise ValueError(
            "Blender master inspection failed: " + (work / "blender.log").read_text()[-800:]
        )
    check(source_digest(src) == asset.source_sha256, "source changed during processing")
    if review:
        gate.freeze_captures(work, asset)
    return read_json(work / "observed.json")


def catalog(lib):
    check(lib.is_dir(), "unknown library")
    result = {"masters": [], "bases": [], "drafts": [], "unverified": []}
    for group, parent in (("masters", lib), ("drafts", lib / ".drafts")):
        if parent.is_symlink():
            raise ValueError("linked draft library")
        for file in sorted(parent.glob("*/*/asset.json")):
            item = dict(id=file.parent.parent.name, revision=file.parent.name)
            try:
                check(file.resolve() == file, "linked asset")
                asset = Asset.model_validate(read_json(file))
                pin = fingerprint(asset.document())
                choice = Select(**item, pin=pin)
                if group == "drafts":
                    _load(parent, choice)
                    bucket = group
                else:
                    select(lib, choice)
                    bucket = "bases" if BASE_PINS.get(asset.id) == pin else group
                result[bucket].append(
                    dict(
                        **item,
                        pin=pin,
                        controls=[c.name for c in asset.controls],
                        license=asset.license,
                        approved=bucket == "masters",
                    )
                )
            except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                result["unverified"].append(dict(**item, reason=str(exc), approved=False))
    return result


def _publish(args, lib):
    op = args.operation
    check(op in {"install", "register", "draft", "prepare"}, "invalid publication operation")
    review = op in {"prepare", "register"}
    if op == "install":
        folder = BUNDLED[args.template]
        asset = Asset.model_validate(read_json(folder / "asset.json"))
        check(
            asset.id == args.template and fingerprint(asset.document()) == BASE_PINS[asset.id],
            "bundled master pin mismatch",
        )
        src = folder / "master.blend"
    else:
        asset = Asset.model_validate(read_json(args.descriptor))
        src = args.scene.resolve(strict=True)
        if review:
            check(getattr(args, "review", None) is not None, "a signed master review is required")
            check(asset.id not in BUNDLED, "reserved base ID")
        if op == "register":
            check(getattr(args, "signatures", None) is not None, "missing master signatures")
            signatures = read_json(args.signatures)
            check(signatures.keys() == gate.ROLES, "missing independent master signatures")
    check(
        src.suffix == ".blend" and source_digest(src) == asset.source_sha256,
        "invalid .blend source or SHA-256",
    )
    if op == "prepare":
        out = args.out.absolute()
    else:
        folder = lib / ".drafts" if op == "draft" else lib
        out = folder / asset.id / asset.revision
    check(
        out.resolve() == out and not out.exists() and not out.is_symlink(),
        "revision exists or is outside library",
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp) / "registration"
        work.mkdir()
        scene = work / "master.blend"
        shutil.copyfile(src, scene)
        check(source_digest(scene) == asset.source_sha256, "master copy changed")
        if review:
            request = gate.snapshot(args.review, work, asset)
            plan = gate.Review.model_validate(read_json(work / "plan.json"))
            base = gate.base_evidence(plan)
            data = runner(scene, work, asset, review=request)
            payload, trust = gate.measure(work, asset, data, base)
            if op == "prepare":
                result = dict(payload=payload, messages=gate.messages(payload), approved=False)
                save(work / "request.json", result)
                work.rename(out)
                return result
            authority = gate.authenticate(payload, signatures, trust)
            save(
                work / "approval.json",
                dict(payload=payload, signatures=signatures, authority=authority),
            )
            gate.verify_registered(work, asset)
        else:
            data = runner(scene, work, asset)
        save(work / "asset.json", asset.document())
        check(source_digest(src) == asset.source_sha256, "source changed during approval")
        work.rename(out)
    return dict(
        id=asset.id,
        revision=asset.revision,
        pin=fingerprint(asset.document()),
        sha256=asset.source_sha256,
        rig=data["rig"],
        meshes=data["meshes"],
        approved=op == "register",
        kind={"draft": "draft", "register": "master", "install": "base"}[op],
    )


def execute(args):
    op = args.operation
    if op == "plan":
        result = dict(
            landmarks=sorted(gate.LANDMARKS),
            segments=gate.SEGMENTS,
            cameras=sorted(gate.PANELS),
            bases=sorted(BUNDLED),
            roles=sorted(gate.ROLES),
            initial_target=gate.INITIAL_TARGET,
            point_target=gate.POINT_TARGET,
            different_pixels=0,
            approved=False,
        )
        if args.review:
            plan = gate.Review.model_validate(read_json(args.review))
            result.update(actor=plan.actor, plan_sha256=fingerprint(plan.model_dump()))
        return result
    if op == "schema":
        return {"asset": Asset, "fit": Fit, "review": gate.Review, "trust": gate.Trust}[
            args.kind
        ].model_json_schema()
    lib = None if op == "prepare" else args.library.resolve()
    if op == "list":
        return catalog(lib)
    if op in {"prepare", "draft", "install", "register"}:
        return _publish(args, lib)
    check(op in {"fit", "verify"}, "unknown master operation")
    recipe = Fit.model_validate(read_json(args.recipe))
    draft = getattr(args, "draft", False)
    if draft:
        asset, src = _load(lib / ".drafts", recipe.master)
    else:
        asset, src = select(lib, recipe.master)
    recipe.validate_for(asset)
    if recipe.reference:
        ref = recipe.reference
        with Image.open(ref.image.local(args.recipe.resolve().parent)) as im:
            w, h = im.size
            check(
                max(w, h) <= 8192 and all(0 <= m.xy[0] < w and 0 <= m.xy[1] < h for m in ref.marks),
                "invalid reference dimensions or landmark",
            )
            im.verify()
        size = [w, h]
    else:
        size = None
    out = args.out.resolve()
    check(not out.is_relative_to(lib), "keep generated variants outside the master library")
    params = dict(document=recipe.model_dump(), size=size)
    if op == "fit":
        check(not out.exists(), "choose a new output directory")
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            work = Path(tmp) / "candidate"
            work.mkdir()
            save(work / "resolved.json", params)
            actual = runner(src, work, asset, recipe)
            check(
                actual["invariants"] == read_json(src.parent / "observed.json")["invariants"],
                "master structure differs from registered inspection",
            )
            report = dict(
                parameters=fingerprint(params),
                master=asset.source_sha256,
                blend=sha256(work / "result.blend"),
                observed=actual,
            )
            save(work / "report.json", report)
            work.rename(out)
    else:
        report = read_json(out / "report.json")
        check(
            read_json(out / "resolved.json") == params
            and report["parameters"] == fingerprint(params),
            "stale recipe",
        )
        check(
            report["master"] == asset.source_sha256
            and report["blend"] == sha256(out / "result.blend"),
            "stale asset or result",
        )
        expected = report["observed"]
        registered = read_json(src.parent / "observed.json")
        check(expected == read_json(out / "observed.json"), "saved observation report mismatch")
        check(expected["before"] == registered["evaluated"], "stale baseline geometry")
        with tempfile.TemporaryDirectory() as tmp:
            got = runner_reopen(out / "result.blend", Path(tmp), asset, params)
        check(
            got["invariants"] == registered["invariants"],
            "topology, UVs, rig or weights changed",
        )
        for field in ("invariants", "evaluated", "landmarks", "key_values"):
            check(got[field] == expected[field], f"saved {field} mismatch")
    data = report["observed"]
    return dict(
        operation=op,
        result=str(out / "result.blend"),
        geometry=data["evaluated"],
        changed=data["changed"],
        landmarks=data["landmarks"],
        integrity=True,
        approved=False,
    )


def runner_reopen(scene, work, asset, params):
    """Reopen the completed file, never mutate the registered copy."""
    save(work / "resolved.json", params)
    saved = asset.model_copy(update={"source_sha256": source_digest(scene)})
    return runner(scene, work, saved)


def main(args: argparse.Namespace):
    try:
        result = execute(args)
    except (
        ValueError,
        ValidationError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0
