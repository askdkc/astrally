"""Estimate semantics, relative depth and backing separately from observed part passes."""

from __future__ import annotations

import ctypes as ct
import json
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from astrally.creation import Creation, local
from astrally.movie.project import read_json, sha256
from astrally.production.gates import guard_work

from .host_cache import compiled_host
from .optics import reflectors, remove_shadow
from .part_split import _save_masks, separate
from .pixel_stack import _png, _visible_pass, review
from .surface_recovery import (
    backing,
    confirmed_plane,
    directional_shadows,
    light_pass,
    observed_mask,
    restore_patches,
    restore_pattern,
)

ROLES = (
    "unknown",
    "backdrop",
    "sky",
    "ground",
    "support",
    "round_object",
    "column",
    "panel",
    "highlight",
    "trim",
    "foreground",
)
COLORS = (
    "777777",
    "394756",
    "79c5ef",
    "708c53",
    "c69050",
    "ee6557",
    "37b59a",
    "6976ce",
    "fff3be",
    "e5b8e2",
    "8c70b5",
)
METHODS = ("unknown", "one_sided", "two_sided", "surface", "pattern", "patches")


@cache
def _library():
    with compiled_host("scene_infer") as path:
        lib = ct.CDLL(str(path))
    for name, count in (
        ("scene_role", 13),
        ("example_cost", 9),
        ("accept_example", 2),
        ("depth_prior", 2),
        ("occlusion_vote", 4),
        ("sheet_support", 4),
        ("reflective_shell", 7),
        ("enclosed_glint", 5),
        ("contact_island", 5),
    ):
        fn = getattr(lib, "lispect_call_" + name)
        fn.argtypes = [ct.c_int64] * count + [ct.POINTER(ct.c_int64)]
        fn.restype = ct.c_int
    lib.enclosures.argtypes = [ct.c_int] * 3 + [ct.c_void_p] * 2
    lib.estimate.argtypes = [ct.c_int] * 3 + [ct.c_void_p] * 10
    lib.enclosures.restype = lib.estimate.restype = ct.c_int
    lib.relax_sheet.argtypes = [ct.c_int] * 2 + [ct.c_void_p] * 2
    lib.relax_sheet.restype = ct.c_int
    lib.reflection_codes.argtypes = [ct.c_size_t] + [ct.c_void_p] * 3
    lib.relight.argtypes = [ct.c_size_t, ct.c_int] + [ct.c_void_p] * 4
    lib.reflection_codes.restype = lib.relight.restype = ct.c_int
    return lib


def _leaf(name, *args):
    result = ct.c_int64()
    if getattr(_library(), "lispect_call_" + name)(*map(int, args), ct.byref(result)):
        raise RuntimeError(f"Lispect failed: {name}")
    return result.value


def _describe(rgba, mask):
    rows, cols = mask.shape
    x, y = np.flatnonzero(mask.any(0)), np.flatnonzero(mask.any(1))
    if not x.size:
        raise ValueError("Cannot classify an empty region")
    x0, y0, x1, y1 = map(int, (x[0], y[0], x[-1] + 1, y[-1] + 1))
    w, h = x1 - x0, y1 - y0
    count = int(mask.sum())
    aspect = 1000 * (w - h) // max(w, h)
    fill = 1000 * count // (w * h)
    area = 1000 * count // mask.size
    width, height, bottom = 1000 * w // cols, 1000 * h // rows, 1000 * y1 // rows
    mean = np.rint(rgba[mask, :3].mean(axis=0)).astype(int).tolist()
    touches = sum((x0 == 0, y0 == 0, x1 == cols, y1 == rows))
    rounded = False
    if abs(aspect) < 175 and 680 <= fill <= 870:
        v, u = np.ogrid[:h, :w]
        disk = ((2 * u + 1) / w - 1) ** 2 + ((2 * v + 1) / h - 1) ** 2 <= 1
        overlap = np.count_nonzero(disk & mask[y0:y1, x0:x1])
        rounded = 2 * overlap >= 0.90 * (disk.sum() + count)
    role = _leaf(
        "scene_role",
        touches,
        y0 == 0,
        y1 == rows,
        width,
        height,
        bottom,
        aspect,
        fill,
        area,
        *mean,
        rounded,
    )
    vector = [*mean, aspect, fill, width, height, 500 * (x0 + x1) // cols, 500 * (y0 + y1) // rows]
    return dict(
        box=[x0, y0, x1, y1],
        pixels=count,
        vector=vector,
        role=ROLES[role],
        prior=_leaf("depth_prior", role, bottom),
    )


def _examples(path, root, output):
    if path is None:
        return [], {}
    path = path.resolve(strict=True)
    guard_work(root, path, output, stage=5, method="3d")
    pin = sha256(path)
    recipe = Creation.model_validate(read_json(path))
    if not recipe.pixel_layers:
        raise ValueError("Expected named example layers")
    samples = []
    hashes = {"recipe": pin, "layers": {}}
    for spec in recipe.pixel_layers:
        if spec.origin == "estimated":
            raise ValueError("Do not classify from estimated examples")
        if spec.origin == "residual":
            continue
        image = local(path.parent, spec.rgba, ".png")
        guard_work(root, image, output, stage=5, method="3d")
        hashes["layers"][spec.rgba] = sha256(image)
        rgba = _png(image)
        if hashes["layers"][spec.rgba] != sha256(image):
            raise ValueError("Changed example layer")
        desc = _describe(rgba, rgba[..., 3] > 0)
        samples.append((spec.part, recipe.parts[spec.part].kind, desc["vector"]))
    if not samples or pin != sha256(path):
        raise ValueError("Missing examples or changed example recipe")
    return samples, hashes


def _meaning(name, kind, desc, examples, authored):
    if authored:
        return dict(label=name, kind=kind, basis="authored")
    scores = {}
    for label, example_kind, vector in examples:
        cost = _leaf(
            "example_cost", *(abs(x - y) for x, y in zip(desc["vector"], vector, strict=True))
        )
        if label not in scores or cost < scores[label][0]:
            scores[label] = cost, example_kind
    nearest = sorted((score, label, k) for label, (score, k) in scores.items())
    if nearest:
        score, label, example_kind = nearest[0]
        runner_up = nearest[1][0] if len(nearest) > 1 else 10000
        if _leaf("accept_example", score, runner_up):
            return dict(label=label, kind=example_kind, basis="example", cost=score)
    role = desc["role"]
    return dict(
        label=role,
        kind={
            "column": "architecture",
            "panel": "prop",
            "support": "prop",
            "round_object": "prop",
            "ground": "nature",
            "sky": "nature",
        }.get(role),
        basis="shape_and_context" if role != "unknown" else "unknown",
    )


def _order(rows, votes):
    """Insert strong evidence first, recording conflicts rather than hiding cycles."""
    edges = []
    for a, b in zip(*np.nonzero(votes), strict=True):
        a, b = int(a), int(b)
        weight = _leaf("occlusion_vote", a, b, votes[a, b], votes[b, a])
        if weight:
            edges.append((weight, a, b))
    reach = {i: set() for i in rows}
    conflicts = []
    for weight, a, b in sorted(edges, reverse=True):
        if a in reach[b]:
            conflicts.append([a, b, weight])
            continue
        for i, after in reach.items():
            if i == a or a in after:
                after.update({b} | reach[b])
    order = []
    pending = set(rows)
    while pending:
        choices = pending.difference(*(reach[i] for i in pending))
        i = min(choices, key=lambda k: (rows[k]["prior"], k))
        order.append(i)
        pending.remove(i)
    return order, conflicts


def _relax(rgb, fixed):
    """Solve coarse to fine from observed RGB. Only observations enter the coarse constraints."""
    h, w = fixed.shape
    if fixed.all():
        return rgb
    padded = np.pad(fixed, ((0, h % 2), (0, w % 2)))
    values = np.pad(rgb, ((0, h % 2), (0, w % 2), (0, 0)))
    values[~padded] = 0
    hh, ww = (h + 1) // 2, (w + 1) // 2
    counts = padded.reshape(hh, 2, ww, 2).sum((1, 3), dtype=np.uint32)
    sums = values.reshape(hh, 2, ww, 2, 3).sum((1, 3), dtype=np.uint32)
    coarse = (sums // np.maximum(1, counts[..., None])).astype(np.uint16)
    seed = _relax(coarse, counts != 0)
    plane = np.ascontiguousarray(seed.repeat(2, 0).repeat(2, 1)[:h, :w])
    plane[fixed] = rgb[fixed]
    if _library().relax_sheet(w, h, fixed.ctypes.data, plane.ctypes.data):
        raise RuntimeError("Surface relaxation failed")
    return plane


def _spans(mask, empty):
    """Project a common surface between two samples, stopping at transparent gaps."""
    x = np.arange(mask.shape[1], dtype=np.int32)
    stop = np.maximum.accumulate(np.where(empty, x, -1), axis=1)
    left = np.maximum.accumulate(np.where(mask, x, -1), axis=1) > stop
    stop = np.minimum.accumulate(np.where(empty, x, len(x))[:, ::-1], axis=1)[:, ::-1]
    right = np.minimum.accumulate(np.where(mask, x, len(x))[:, ::-1], axis=1)[:, ::-1] < stop
    return left & right


def _silhouette(mask):
    """Convex extent of a solid behind a cutout, using the ends of occupied rows."""
    ys = np.flatnonzero(mask.any(1))
    xs = np.arange(mask.shape[1])

    def side(view):
        ends = view.argmax(1)
        hull = []
        for y in ys:
            while len(hull) >= 2:
                a, b = hull[-2:]
                if (ends[b] - ends[a]) * (y - b) < (ends[y] - ends[b]) * (b - a):
                    break
                hull.pop()
            hull.append(y)
        return np.interp(np.arange(len(mask)), hull, ends[hull])[:, None]

    return mask.any(1)[:, None] & (xs >= side(mask)) & (xs[::-1] >= side(mask[:, ::-1]))


def _fringe(ids, residual, rank):
    """Two-pixel ownership hypothesis only for unclassified anti-aliased edges."""
    if not residual:
        return ids
    nearest = rank[ids].astype(np.uint16)
    nearest[nearest == 0] = 256
    h, w = ids.shape
    free = ids == residual
    for _ in range(2):
        padded = np.pad(nearest, 1, constant_values=256)
        for dy in range(3):
            for dx in range(3):
                np.minimum(nearest, padded[dy : dy + h, dx : dx + w], out=nearest, where=free)
    lookup = np.full(257, residual, np.uint8)
    lookup[rank[rank > 0]] = np.flatnonzero(rank)
    return np.where(ids == residual, lookup[nearest], ids)


def _sheets(rgba, ids, targets, rank, role, method, donor, plate):
    # If several unrelated surfaces touch the same hole, extending each
    # boundary along the nearest ray gives spurious radial wedges.
    pairs = np.bincount((ids.astype(np.int32) * 256 + donor).ravel(), minlength=65536).reshape(
        256, 256
    )
    mixed = (pairs[:, 1:] > 0).sum(axis=1) > 1
    mixed[0] = False
    if not mixed.any():
        return
    empty = ids == 0
    for sheet in np.argsort(rank)[::-1]:
        if role[sheet] not in (1, 2, 3, 4, 6, 7, 10):
            continue
        eligible = np.zeros((256, 256, 4), bool)
        for i in np.flatnonzero(mixed):
            for j in np.union1d(0, np.flatnonzero(pairs[i])):
                for m in range(4):
                    eligible[i, j, m] = _leaf("sheet_support", rank[i], rank[j], rank[sheet], m)
        target = eligible[targets, donor, method]
        if not target.any():
            continue
        observed = (ids == sheet) & (rgba[..., 3] == 255)
        if not observed.any():
            continue
        if role[sheet] in (4, 6, 7, 10) and not empty.any():
            target &= _silhouette(observed)
        else:
            target &= _spans(observed, empty) | _spans(observed.T, empty.T).T
        if not target.any():
            continue
        # Edge texels can carry the foreground's anti-aliasing colour.
        core = observed.copy()
        core[1:] &= observed[:-1]
        core[:-1] &= observed[1:]
        core[:, 1:] &= observed[:, :-1]
        core[:, :-1] &= observed[:, 1:]
        if not core.any():
            continue
        y, x = np.flatnonzero(observed.any(1)), np.flatnonzero(observed.any(0))
        crop = np.s_[y[0] : y[-1] + 1, x[0] : x[-1] + 1]
        field = _relax(rgba[crop][..., :3].astype(np.uint16) << 8, np.ascontiguousarray(core[crop]))
        plate[target, :3] = (field[target[crop]] + 128) >> 8
        plate[target, 3] = 255
        method[target] = 3
        donor[target] = sheet
        pairs[:, sheet] += np.bincount(targets[target], minlength=256)


def _solve(rgba, ids, owners, kinds, authored, residual, examples):
    h, w = ids.shape
    if (
        ids.dtype != np.uint8
        or rgba.dtype != np.uint8
        or rgba.shape != (h, w, 4)
        or not ids.flags.c_contiguous
        or not rgba.flags.c_contiguous
        or not 0 < h * w <= 8847360
        or not np.array_equal(rgba[..., 3] > 0, ids != 0)
        or set(np.unique(ids)) - {0} != set(owners.values())
    ):
        raise ValueError("Invalid observed coverage or part IDs")
    votes = np.zeros((256, 256), np.uint32)
    if _library().enclosures(w, h, residual, ids.ctypes.data, votes.ctypes.data):
        raise RuntimeError("Occlusion scan failed")
    role = np.zeros(256, np.uint8)
    rank = np.zeros(256, np.uint8)
    boxes = np.zeros((256, 4), np.int32)
    rows = {}
    for name, i in owners.items():
        if i == residual:
            continue
        desc = _describe(rgba, ids == i)
        role[i] = ROLES.index(desc["role"])
        boxes[i] = desc["box"]
        desc["meaning"] = _meaning(name, kinds[name], desc, examples, name in authored)
        desc["part"] = name
        desc["enclosures"] = {int(j): int(votes[i, j]) for j in np.flatnonzero(votes[i])}
        rows[i] = desc
    order, conflicts = _order(rows, votes)
    for pos, i in enumerate(order, 1):
        rank[i] = rows[i]["rank"] = pos
    plate = np.zeros_like(rgba)
    donor, method = np.zeros_like(ids), np.zeros_like(ids)
    depth = np.zeros(ids.shape, np.uint32)
    best = np.full(ids.shape, 2**31 - 1, np.int32)
    buffers = (ids, rgba, rank, role, boxes, best, plate, donor, method, depth)
    if _library().estimate(w, h, residual, *(a.ctypes.data for a in buffers)):
        raise RuntimeError("Lispect depth and backing scan failed")
    targets = _fringe(ids, residual, rank)
    _sheets(rgba, ids, targets, rank, role, method, donor, plate)
    supported = donor != 0
    if (
        not np.array_equal(depth != 0, rank[ids] != 0)
        or np.any(supported & (rank[donor] <= rank[targets]))
        or not np.array_equal(plate[..., 3] > 0, supported)
    ):
        raise RuntimeError("Estimated surfaces disagree with ownership order")
    relative = depth.astype(np.float32) / (1024 * max(len(order), 1))
    return (
        rows,
        conflicts,
        dict(
            role=role[ids],
            depth_relative=relative,
            depth_valid=depth != 0,
            behind_id=donor,
            fill_owner=np.where(supported, targets, 0),
            method=method,
        ),
        plate,
    )


def _save(work, fields, plate, visible, restored, relit, illuminated):
    palette = np.array([list(bytes.fromhex(c)) for c in COLORS], np.uint8)
    codes = np.where(fields["depth_valid"], (1 - fields["depth_relative"]) * 65534 + 1, 0)
    images = {
        "underlay": plate,
        "reflection": fields["reflection"] * 85,
        "roles": palette[fields["role"]],
        "depth": np.rint(codes).astype(np.uint16),
    }
    if restored is not None:
        images.update(
            restored=restored,
            relit=relit,
            shadow=np.minimum(fields["shadow_weight"], 255).astype("u1"),
            fill=np.where(
                visible, np.array([0, 85, 170, 255, 212, 128], "u1")[fields["method"]], 0
            ),
        )
    if illuminated is not None:
        images["illumination"] = illuminated
    if "pattern_sample" in fields:
        images["pattern"] = (fields["pattern_sample"] >= 0).astype("u1") * 255
    if "light_overlap" in fields:
        images["overlap"] = np.minimum(fields["light_overlap"].astype("u2") * 85, 255).astype("u1")
    # Keep lossless outputs and all the reopen checks, but encode in parallel.
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(Image.fromarray(image).save, work / f"{name}.png")
            for name, image in images.items()
        ]
        np.savez_compressed(work / "estimates.npz", **fields)
        for job in jobs:
            job.result()
    with np.load(work / "estimates.npz", allow_pickle=False) as check:
        if any(not np.array_equal(check[k], v) for k, v in fields.items()):
            raise RuntimeError("Changed estimate fields after save")
    if not np.array_equal(_png(work / "underlay.png"), plate):
        raise RuntimeError("Changed backing pixels after save")


def _proposal(work, ids, fields, focus, names, parts, relit, weight):
    """Reassign the exposed area to its estimated owners in an editable review copy."""
    visible = (ids == focus) | (fields["fill_owner"] == focus)
    revised = np.where(visible, fields["behind_id"], ids)
    retained = np.flatnonzero(np.bincount(revised.ravel())[1:]) + 1
    if not retained.size:
        return None
    remap = np.zeros(256, np.uint8)
    remap[retained] = np.arange(1, len(retained) + 1)
    labels = [names[i] for i in retained]
    folder = work / "proposal"
    folder.mkdir()
    restored = _png(work / "restored.png")
    _save_masks(folder, restored, remap[revised], labels, parts, dict.fromkeys(labels, "estimated"))
    snapshot = Creation.model_validate(read_json(folder / "parts.json"))
    owners = {name: i for i, name in enumerate(labels, 1)}
    actual, _, _ = _visible_pass(folder, snapshot, owners, None, ())
    if not np.array_equal(actual, restored):
        raise RuntimeError("The editable backing proposal changed on replay")
    # Only changed owners need additional PNGs. Preserve the original recipe.
    for i in np.unique(revised[weight > 0]):
        spec = snapshot.pixel_layers[int(remap[i]) - 1]
        layer = _png(folder / spec.rgba).copy()
        mask = (revised == i) & (weight > 0)
        layer[mask] = relit[mask]
        spec.rgba = "relit-" + spec.rgba
        Image.fromarray(layer).save(folder / spec.rgba, compress_level=1)
        actual[mask] = _png(folder / spec.rgba)[mask]
    if not np.array_equal(actual, relit):
        raise RuntimeError("Shadow correction differs from the saved layers")
    (folder / "relit.json").write_text(snapshot.model_dump_json(indent=2, exclude_defaults=True))
    return dict(
        recipe="proposal/parts.json",
        relit_recipe="proposal/relit.json",
        restored_pixels=int(np.count_nonzero(visible & (revised != 0))),
        unsupported_pixels=int(np.count_nonzero(visible & (revised == 0))),
        fringe_pixels=int(np.count_nonzero(visible & (ids != focus))),
    )


def infer(
    source,
    parts,
    recipe,
    root: Path,
    output: Path,
    *,
    examples=None,
    lights=None,
    focus=None,
    probes=(),
):
    guard_work(root, output, stage=5, method="3d")
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a fresh inference directory")
    samples, hashes = _examples(examples, root, output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp) / "study"
        observed = work / "observed"
        work.mkdir()
        if source:
            evidence = separate(source, parts, root, observed)
            authored = set(source.seeds)
        else:
            if not recipe or not recipe.pixel_layers or not recipe.pixel_layers[0].visible_only:
                raise ValueError("Inference requires a flat image or visible-only layers")
            if any(p.origin == "estimated" for p in recipe.pixel_layers):
                raise ValueError("Use the observed layers as input, not an estimated proposal")
            evidence = review(recipe, root, observed)
            authored = {name for name, part in recipe.parts.items() if part.kind != "region"}
        saved = Creation.model_validate(read_json(observed / "parts.json"))
        owners = evidence["part_ids"]
        kinds = {name: p.kind for name, p in saved.parts.items()}
        authored.update(p.part for p in saved.pixel_layers if p.origin == "seed")
        residual = next((owners[p.part] for p in saved.pixel_layers if p.origin == "residual"), 0)
        # Older splits stored the residual ID only in the adjacent report.
        if (
            not source
            and not residual
            and (root / "parts.json").is_file()
            and (root / "report.json").is_file()
            and (root / "regions.png").is_file()
        ):
            prior = read_json(local(root, "report.json", ".json"))
            original = local(root, "parts.json", ".json")
            pins = prior.get("sha256")
            if (
                isinstance(pins, dict)
                and pins.get("parts.json") == sha256(original)
                and Creation.model_validate(read_json(original)) == recipe
                and isinstance(prior.get("residual"), str)
            ):
                residual = owners.get(prior.get("residual"), 0)
        rgba = _png(observed / "composite.png")
        with np.load(observed / "front.npz", allow_pickle=False) as data:
            original = data["part_id"].astype(np.uint8)
        ids, reflection, groups = reflectors(
            rgba, original, owners, authored, residual, _library(), _leaf
        )
        present = set(np.unique(ids))
        active = {k: i for k, i in owners.items() if i in present}
        rows, conflicts, fields, plate = _solve(
            rgba, ids, active, kinds, authored, residual, samples
        )
        fields.update(reflection=reflection, surface_id=ids)
        names = {i: name for name, i in owners.items()}
        for i, group in groups.items():
            rows[i]["reflection"] = group
        if focus is not None and (focus not in owners or owners[focus] == residual):
            raise ValueError("Choose a classified part ID for --focus")
        if focus is not None and focus not in active:
            focus = names[int(ids[original == owners[focus]][0])]
        illumination = lighting = pattern = patches = pattern_report = known = None
        if lights:
            illumination, overlap, invalid, lighting = light_pass(lights, root, output, rgba)
            fields.update(light_overlap=overlap, light_unsupported=invalid)
        material = illumination if lights else rgba
        if focus is None:
            for i in sorted(rows, key=lambda j: -rows[j]["pixels"]):
                row = rows[i]
                if row["role"] in {"backdrop", "sky", "ground", "support"}:
                    continue
                if np.any((ids == i) & (fields["method"] > 0)):
                    focus = row["part"]
                    break
                # Dense ornament can leave all the small islands in the residual.
                if row["pixels"] >= ids.size * 0.01 and known is None:
                    known = observed_mask(material, ids, i, rows)
                    if lights:
                        known &= invalid == 0
                    pattern, patches = backing(material, known, row["box"])
                    if pattern is not None or patches is not None:
                        focus = row["part"]
                        break
                    known = None
        visible = restored = relit = None
        shadow = proposal = None
        if focus:
            target = owners[focus]
            if known is None:
                known = observed_mask(material, ids, target, rows)
                if lights:
                    known &= invalid == 0
                pattern, patches = backing(material, known, rows[target]["box"])
            if pattern is not None:
                pattern_report = restore_pattern(pattern, material, ids, target, fields, plate)
                if pattern_report is None:
                    pattern = None
            if patches is not None:
                pattern_report = restore_patches(patches, material, ids, target, fields, plate)
            visible = (ids == owners[focus]) | (fields["fill_owner"] == owners[focus])
            restored = np.where(visible[..., None], plate, rgba)
            directional = (
                None
                if lights
                else directional_shadows(rgba, known, rows[target]["box"], pattern, patches)
            )
            if lights:
                relit = np.where(visible[..., None], restored, illumination)
                mode = "light_passes"
            elif directional is not None:
                reference, affected, angles = directional
                illumination = rgba.copy()
                illumination[affected, :3] = reference[affected]
                relit = np.where(visible[..., None], restored, illumination)
                lighting = dict(directions_degrees=angles)
                mode = "directional"
            elif pattern_report is not None:
                relit = restored.copy()
                mode = "pattern_only"
            else:
                relit, weight, receiver = remove_shadow(
                    restored, ids, fields, owners[focus], rows, _library(), _leaf
                )
                mode = "contact"
            if mode != "contact":
                if not pattern_report and mode in ("directional", "light_passes"):
                    confirmed_plane(
                        relit, material, known, rows[target]["box"], ids == target, fields
                    )
                weight = np.any(relit != restored, axis=2).astype(np.uint16) * 256
                receiver = None
            fields["shadow_weight"] = weight
            shadow = dict(
                mode=mode, receiver=names.get(receiver), pixels=int(np.count_nonzero(weight))
            )
        _save(work, fields, plate, visible, restored, relit, illumination)
        if focus:
            proposal = _proposal(
                work, ids, fields, owners[focus], names, saved.parts, relit, weight
            )
        hits = []
        for x, y in probes:
            if not 0 <= x < ids.shape[1] or not 0 <= y < ids.shape[0]:
                raise ValueError("Probe outside image")
            hits.append(
                dict(
                    x=x,
                    y=y,
                    part=names.get(ids[y, x]),
                    observed_part=names.get(original[y, x]),
                    reflection=int(reflection[y, x]),
                    shadow_weight=int(weight[y, x]) if focus else None,
                    lights_blocked=int(overlap[y, x]) if lights else None,
                    pattern_support=int(fields["pattern_support"][y, x])
                    if "pattern_support" in fields
                    else 0,
                    meaning=rows.get(int(ids[y, x]), {}).get("meaning"),
                    fill_owner=names.get(fields["fill_owner"][y, x]),
                    behind=names.get(fields["behind_id"][y, x]),
                    method=METHODS[fields["method"][y, x]],
                    depth_relative=float(fields["depth_relative"][y, x])
                    if fields["depth_valid"][y, x]
                    else None,
                )
            )
        for i, row in rows.items():
            counts = np.bincount(fields["method"][ids == i], minlength=len(METHODS))
            row["backing"] = dict(zip(METHODS, counts.tolist(), strict=True))
        report = dict(
            backend="lispect",
            visual_review="pending",
            estimated=True,
            depth_units="relative_near_0_far_1",
            part_ids=owners,
            roles=ROLES,
            colors=COLORS,
            methods=METHODS,
            examples=hashes,
            focus=focus,
            proposal=proposal,
            shadow=shadow,
            lighting=lighting,
            pattern=pattern_report,
            reflection_codes=["none", "reflector", "glint", "reflected_band"],
            probes=hits,
            conflicts=conflicts,
            residual=names.get(residual),
            parts={r["part"]: r for r in rows.values()},
            observed_sha256=sha256(observed / "report.json"),
            sha256={
                str(p.relative_to(work)): sha256(p)
                for p in sorted(work.rglob("*"))
                if p.is_file() and observed not in p.parents
            },
        )
        (work / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
        work.rename(output)
    return dict(output_path=str(output), **report)
