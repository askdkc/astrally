"""Import the paint from a PSD-derived StandRig draft, never its motion engine."""

import base64
import io
import json
import subprocess
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from astrally.blender_bridge.runner import require_blender_access

from .cel_guard import trusted_blender, worker_environment
from .cel_plan import verify_plan

_TRANSFORM = dict(x=0, y=0, rotation=0, scaleX=1, scaleY=1, pivotX=0, pivotY=0, opacity=1)
_PART_FIELDS = {
    "id",
    "name",
    "kind",
    "parentId",
    "visible",
    "drawOrder",
    "transform",
    "assetId",
    "compositing",
    "blendMode",
}
_PNG_PREFIX = "data:image/png;base64,"
_LIMIT = 128 << 20


def _bounded_json(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"Input exceeds {limit} bytes: {path.name}")
    return json.loads(raw), sha256(raw).hexdigest()


def _index(rows):
    result = {}
    for row in rows:
        key = row["id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("Missing or duplicate StandRig ID")
        result[key] = row
    return result


def _rig(bundle):
    if (
        bundle.get("format") != "standrig-bundle"
        or type(bundle.get("version")) is not int
        or bundle["version"] != 1
    ):
        raise ValueError("Expected a StandRig v1 self-contained .srig bundle")
    rig = bundle["rig"]
    if rig.get("schemaVersion") != "0.1.0":
        raise ValueError("Expected an unpacked StandRig PSD draft, not a modeled rig")
    meta = rig.get("metadata", {})
    if (
        meta.get("source") != "psd-import"
        or not isinstance(meta.get("importReport"), dict)
        or meta.get("alphaBleedImport")
    ):
        raise ValueError("Export the PSD draft before modeling, with no alpha bleed")
    report = meta["importReport"]
    layers = report.get("layers", [])
    expected_hidden = {
        f"{row['path']}: hidden-layer"
        for row in layers
        if "hidden-layer" in row.get("warnings", [])
    }
    if set(report.get("warnings", [])) - expected_hidden or any(
        row.get("kind") == "skipped" or set(row.get("warnings", [])) - {"hidden-layer"}
        for row in layers
    ):
        raise ValueError("StandRig import warnings require manual reconciliation before transfer")
    if rig.get("physics", {}).get("chains") or any(
        rig.get(key) for key in ("facialPresets", "tracking", "symmetry")
    ):
        raise ValueError("StandRig motion/face data is not imported; use the original PSD draft")
    return rig


def _decode(asset):
    url = asset.get("src")
    if asset.get("type") != "image" or not isinstance(url, str) or not url.startswith(_PNG_PREFIX):
        raise ValueError("StandRig requires a self-contained embedded PNG")
    data = base64.b64decode(url[len(_PNG_PREFIX) :], validate=True)
    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        if (
            not 1 <= im.width <= 8192
            or not 1 <= im.height <= 8192
            or im.width * im.height > 16_777_216
            or getattr(im, "n_frames", 1) != 1
            or im.size != (asset["width"], asset["height"])
        ):
            raise ValueError("Invalid dimensions or animated embedded PNG")
        if not im.convert("RGBA").getchannel("A").getbbox():
            raise ValueError("Empty embedded PNG")
    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        im.verify()
    return data


def _walk_parts(rig):
    parts = _index(rig["parts"])
    children = defaultdict(list)
    for part in parts.values():
        kind = part["kind"]
        if (
            kind not in ("image", "group")
            or part.keys() - _PART_FIELDS
            or part.get("blendMode", "normal") != "normal"
            or part.get("compositing", "pass-through") not in ("pass-through", "isolate")
        ):
            raise ValueError(f"Unsupported StandRig mesh, effect or blend: {part['id']}")
        if type(part["visible"]) is not bool or type(part["drawOrder"]) is not int:
            raise ValueError("Invalid StandRig visibility or draw order")
        t = part["transform"]
        expected = _TRANSFORM | ({key: t.get(key) for key in ("x", "y")} if kind == "image" else {})
        if t != expected or any(type(t[k]) is not int or abs(t[k]) > 32768 for k in ("x", "y")):
            raise ValueError(f"Unsupported StandRig transform: {part['id']}")
        parent = part["parentId"]
        if parent is not None and (parent not in parts or parts[parent]["kind"] != "group"):
            raise ValueError(f"Invalid StandRig parent: {part['id']}")
        children[parent].append(part)
    if len(parts) > 256:
        raise ValueError("StandRig supports at most 256 draft layers")
    visited = set()

    def walk(parent, visible):
        for part in sorted(children[parent], key=lambda p: p["drawOrder"]):
            ident = part["id"]
            visited.add(ident)
            if part["kind"] == "group":
                yield from walk(ident, visible and part["visible"])
            else:
                # A hidden group is structural, not a variant that may be made visible.
                yield part, visible

    leaves = list(walk(None, True))
    if len(visited) != len(parts) or len(leaves) < 2:
        raise ValueError("Cyclic hierarchy or fewer than two StandRig paint layers")
    return leaves


def _timeline(sheet, ids):
    required = {"fps", "frames", "cues"}
    if (
        not required <= sheet.keys()
        or sheet.keys() - (required | {"exclusive", "pivots"})
        or not isinstance(sheet["fps"], str)
        or len(sheet["fps"]) > 20
    ):
        raise ValueError("Expected exposure sheet with fps, frames and cues")
    fps = Fraction(sheet["fps"])
    end = sheet["frames"]
    if not 1 <= fps <= 120 or type(end) is not int or not 1 <= end <= 10000:
        raise ValueError("Invalid exposure clock")
    pivots = sheet.get("pivots", {})
    if not isinstance(pivots, dict) or pivots.keys() - ids:
        raise ValueError("Invalid pivot layer")
    cue_fields = {"visible", "dx", "dy", "rotation_deg"}
    cues = defaultdict(dict)
    for cue in sheet["cues"]:
        if (
            not {"frame", "part"} <= cue.keys()
            or cue.keys() - ({"frame", "part"} | cue_fields)
            or not cue.keys() & cue_fields
        ):
            raise ValueError("Invalid exposure cue fields")
        frame, part = cue["frame"], cue["part"]
        if (
            type(frame) is not int
            or not 1 <= frame <= end
            or part not in ids
            or frame in cues[part]
            or ("visible" in cue and type(cue["visible"]) is not bool)
            or any(type(cue[k]) is not int or abs(cue[k]) > 32768 for k in ("dx", "dy") if k in cue)
        ):
            raise ValueError("Invalid, duplicate or out-of-range exposure cue")
        if "rotation_deg" in cue:
            angle = cue["rotation_deg"]
            if part not in pivots:
                raise ValueError("Planar rotation requires an explicit pivot")
            if type(angle) not in (float, int) or not -180 <= angle <= 180:
                raise ValueError("Invalid planar rotation angle")
        cues[part][frame] = cue
    return fps, end, cues


def _keys(part, visible, cues):
    values = dict(dx=0, dy=0, visible=part["visible"])
    for frame in sorted({1, *cues}):
        for k in values.keys() & cues.get(frame, {}).keys():
            values[k] = cues[frame][k]
        yield [frame, values["dx"], values["dy"], visible and values["visible"]]


def _hinge(pivot, width, height, cues):
    if (
        not isinstance(pivot, list)
        or len(pivot) != 2
        or any(
            type(v) is not int or not 0 <= v <= limit
            for v, limit in zip(pivot, (width, height), strict=True)
        )
    ):
        raise ValueError("Expected pivot pixel coordinates inside the cel bounds")
    angles = {1: 0}
    angles.update(
        {frame: row["rotation_deg"] for frame, row in cues.items() if "rotation_deg" in row}
    )
    return dict(pivot=pivot, angles=sorted([frame, angle] for frame, angle in angles.items()))


def _check_exclusive_banks(layers, banks):
    """Deny gaps or double exposures in declared substitution channels."""
    if not isinstance(banks, dict):
        raise ValueError("Invalid exclusive exposure banks")
    by_id = {layer["id"]: layer["keys"] for layer in layers}
    used = set()
    for name, ids in banks.items():
        if (
            not isinstance(ids, list)
            or not 2 <= len(ids) <= 64
            or any(not isinstance(i, str) or i not in by_id or i in used for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError(f"Invalid exclusive exposure bank {name}")
        used.update(ids)
        changes = sorted((frame, part, show) for part in ids for frame, _, _, show in by_id[part])
        visible = set()
        for frame, batch in groupby(changes, key=lambda item: item[0]):
            for _, part, show in batch:
                (visible.add if show else visible.discard)(part)
            if len(visible) != 1:
                raise ValueError(
                    f"Exclusive exposure bank {name}: expected one visible drawing at frame {frame}"
                )


def prepare(bundle, sheet):
    rig = _rig(bundle)
    width, height = (rig["stage"][k] for k in ("width", "height"))
    if rig["stage"]["background"] != "transparent" or any(
        type(v) is not int or not 4 <= v <= 8192 for v in (width, height)
    ):
        raise ValueError("Expected a transparent, bounded StandRig canvas")
    leaves = _walk_parts(rig)
    records = _index(rig["assets"])
    fps, end, cues = _timeline(sheet, {part["id"] for part, shown in leaves if shown})
    assets, names, layers = {}, {}, []
    for part, shown in leaves:
        aid = part["assetId"]
        asset = records[aid]
        if aid not in names:
            raw = _decode(asset)
            digest = sha256(raw).hexdigest()
            names[aid] = digest + ".png"
            assets[names[aid]] = raw
        t = part["transform"]
        layers.append(
            dict(
                id=part["id"],
                name=part["name"],
                parent=part["parentId"],
                image=names[aid],
                bounds=[t["x"], t["y"], asset["width"], asset["height"]],
                keys=list(_keys(part, shown, cues.get(part["id"], {}))),
            )
        )
        pivots = sheet.get("pivots", {})
        if part["id"] in pivots:
            layers[-1].update(
                _hinge(
                    pivots[part["id"]], asset["width"], asset["height"], cues.get(part["id"], {})
                )
            )
    _check_exclusive_banks(layers, sheet.get("exclusive", {}))
    plan = dict(
        size=[width, height], fps=[fps.numerator, fps.denominator], frames=end, parts=layers
    )
    plan["lispect"] = verify_plan(plan, assets)
    return plan, assets


def run(source, out, exposures):
    from astrally.production.gates import guard_work

    if exposures is None:
        raise ValueError("Supply an authored --exposures JSON sheet")
    if out.suffix.lower() != ".blend" or out.exists() or out.is_symlink():
        raise ValueError("Expected a new .blend output")
    bundle, source_sha = _bounded_json(source, _LIMIT)
    sheet, exposures_sha = _bounded_json(exposures, 2 << 20)
    plan, files = prepare(bundle, sheet)
    approval = guard_work(source, exposures, out, stage=8)
    if approval:
        approved = {v for k, v in approval["files"][8].items() if k.startswith("cel.")}
        if not {sha256(data).hexdigest() for data in files.values()} <= approved:
            raise ValueError("StandRig uses unreviewed cel artwork")
    require_blender_access()
    plan.update(bundle_sha256=source_sha, exposure_sha256=exposures_sha)
    worker = Path(__file__).resolve().parents[1] / "scripts" / "standrig_cels.py"
    with TemporaryDirectory(prefix="astrally-standrig-") as temp:
        stage = Path(temp)
        for name, png in files.items():
            (stage / name).write_bytes(png)
        (stage / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run(
            [
                trusted_blender(),
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "2",
                "--python",
                str(worker),
                "--",
                str(stage),
            ],
            env=worker_environment(),
            capture_output=True,
            text=True,
            timeout=180,
        )
        built = stage / "scene.blend"
        if result.returncode or not built.is_file():
            raise ValueError(
                f"StandRig scene build failed: {(result.stderr or result.stdout)[-800:].strip()}"
            )
        with out.open("xb") as dest, built.open("rb") as src:
            while chunk := src.read(1 << 20):
                dest.write(chunk)
    return dict(
        success=True,
        path=str(out),
        parts=len(plan["parts"]),
        frames=plan["frames"],
        bundle_sha256=source_sha,
        exposure_sha256=exposures_sha,
    )
