"""Split a registered still into editable, disjoint candidates for create-3d."""

from __future__ import annotations

import colorsys
import ctypes as ct
import json
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from astrally.creation import Component, Creation, PixelLayer, PixelSource, local
from astrally.movie.project import sha256

from .host_cache import compiled_host
from .pixel_stack import _compare, _visible_pass


@cache
def _kernel():
    with compiled_host("part_split") as binary:
        lib = ct.CDLL(str(binary))
    lib.split_parts.argtypes = [ct.c_int] * 5 + [ct.c_void_p] * 5
    lib.split_parts.restype = ct.c_int
    lib.lispect_call_trim_grain.argtypes = [ct.c_int64] * 3 + [ct.POINTER(ct.c_int64)]
    return lib


def _decode(path):
    with path.open("rb") as stream:
        header = stream.read(25)
        stream.seek(0)
        try:
            with Image.open(stream, formats=["PNG", "JPEG"]) as image:
                if (
                    image.width * image.height > 8847360
                    or getattr(image, "n_frames", 1) != 1
                    or image.mode not in {"L", "LA", "P", "RGB", "RGBA"}
                    or (image.format == "PNG" and header[24] > 8)
                    or image.getexif().get(274, 1) != 1
                ):
                    raise ValueError("Expected an upright 8-bit still up to 8,847,360 pixels")
                return np.asarray(image.convert("RGBA"))
        except Image.DecompressionBombError as exc:
            raise ValueError("Oversized input image") from exc


def _components(rgba, spec):
    h, w, channels = rgba.shape
    if channels != 4 or rgba.dtype != np.uint8 or not rgba.flags.c_contiguous:
        raise ValueError("Expected packed RGBA8")
    marked = np.zeros((h, w), np.uint8)
    for name, points in spec.seeds.items():
        for x, y in points:
            if x >= w or y >= h or not rgba[y, x, 3]:
                raise ValueError(f"{name}: seed must be on a visible pixel")
            marked[y, x] = 1
    labels = np.empty((h, w), np.int32)
    parents = np.empty_like(labels)
    links = np.empty(2 * labels.size, np.int32)
    edge = _kernel().split_parts(
        w,
        h,
        -1 if spec.edge is None else spec.edge,
        spec.min_area,
        spec.max_parts,
        *(a.ctypes.data for a in (rgba, marked, parents, links, labels)),
    )
    if edge < 0:
        raise RuntimeError("Lispect part separation failed")
    if not np.array_equal(labels != 0, rgba[..., 3] != 0):
        raise RuntimeError("Region coverage differs from source alpha")
    return labels, edge


def _assign(labels, spec, reserved):
    """Combine named islands, keep large candidates, retain all overflow for review."""
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    count = int(np.count_nonzero(sizes))
    if not count:
        raise ValueError("No visible pixels to separate")
    names = sorted(spec.seeds)
    table = np.zeros(len(sizes), np.uint8)
    if len(names) > spec.max_parts:
        raise ValueError("Increase max_parts to hold all named parts")
    for i, name in enumerate(names, 1):
        for x, y in spec.seeds[name]:
            region = labels[y, x]
            if table[region] and table[region] != i:
                raise ValueError(f"Conflicting seeds on one region at ({x}, {y}). Lower edge.")
            table[region] = i
            sizes[region] = 0

    remaining = np.flatnonzero(sizes)
    space = spec.max_parts - len(names)
    overflow = len(remaining) > space
    if overflow and not space:
        raise ValueError("Increase max_parts for unassigned pixels")
    # Select by area, breaking ties by the deterministic component index.
    limit = space - int(overflow)
    if not limit:
        remaining = remaining[:0]
    elif overflow:
        cutoff = np.partition(sizes[remaining], -limit)[-limit]
        above = remaining[sizes[remaining] > cutoff]
        ties = remaining[sizes[remaining] == cutoff]
        remaining = np.concatenate((above, ties[: limit - len(above)]))
    taken = set(reserved) | set(names)
    serial = 0
    for region in remaining[np.argsort(-sizes[remaining], kind="stable")[:limit]]:
        while True:
            serial += 1
            name = f"region_{serial:03d}"
            if name not in taken:
                break
        names.append(name)
        table[region] = len(names)
    residual = None
    if overflow:
        residual = "unassigned"
        while residual in taken:
            residual = f"unassigned_{serial}"
            serial += 1
        names.append(residual)
        table[table == 0] = len(names)
        table[0] = 0
    return table[labels], names, count, residual


def _trim_grains(rgba, ids, names, residual, spec):
    """Return only boundary outliers to a dense residual, before saving visible layers."""
    if not residual or spec.edge is not None:
        return 0
    background = names.index(residual) + 1
    counts = np.bincount(ids.ravel())
    if counts[background] * 3 < ids.size:
        return 0
    marked = np.zeros(ids.shape, bool)
    for points in spec.seeds.values():
        for x, y in points:
            marked[y, x] = True
    n = 0
    for i in np.flatnonzero(counts >= 128):
        if i == 0 or i == background:
            continue
        y, x = np.nonzero(ids == i)
        pixels = rgba[y, x]
        anchor = np.median(pixels[:: max(1, len(x) // 64)], axis=0)
        same = (pixels == anchor).all(axis=1)
        accept = ct.c_int64()
        if _kernel().lispect_call_trim_grain(
            int(len(x)), int(same.sum()), int(marked[y[~same], x[~same]].any()), ct.byref(accept)
        ):
            raise RuntimeError("Lispect boundary check failed")
        if not accept.value:
            continue
        outside = np.abs(pixels - anchor).max(1) > 4
        y, x = y[outside], x[outside]
        for _ in range(2):
            rim = np.zeros(len(x), bool)
            for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                rim |= (
                    ids[(y + dy).clip(0, ids.shape[0] - 1), (x + dx).clip(0, ids.shape[1] - 1)]
                    == background
                )
            ids[y[rim], x[rim]] = background
            n += int(rim.sum())
            y, x = y[~rim], x[~rim]
    return n


def _save_masks(work, rgba, ids, names, parts, origins):
    def save(row):
        i, name = row
        mask = ids == i
        y = np.flatnonzero(mask.any(axis=1))
        x = np.flatnonzero(mask.any(axis=0))
        box = [int(x[0]), int(y[0]), int(x[-1]) + 1, int(y[-1]) + 1]
        region = dict(index=i, pixels=int(mask.sum()), box_xyxy=box)
        plane = np.zeros_like(rgba)
        if i == 1:
            # Retain RGB under zero coverage once, without inventing a part there.
            mask |= ids == 0
        np.copyto(plane, rgba, where=mask[..., None])
        filename = f"{i:03d}-{name}.png"
        Image.fromarray(plane).save(work / filename, compress_level=1)
        return region, PixelLayer(
            part=name, rgba=filename, visible_only=True, origin=origins.get(name)
        )

    # Independent full-frame layers, bounded to about 64 MiB of RGBA/mask scratch.
    workers = min(6, len(names), max(1, (64 << 20) // (ids.size * 5)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        saved = list(pool.map(save, enumerate(names, 1)))
    layers = [layer for _, layer in saved]
    regions = {layer.part: region for region, layer in saved}
    palette = [0, 0, 0]
    for i in range(1, len(names) + 1):
        color = colorsys.hsv_to_rgb((0.56 + (i - 1) * 0.618034) % 1, 0.68, 0.96)
        palette.extend(round(c * 255) for c in color)
    preview = Image.fromarray(ids)
    preview.putpalette(palette)
    preview.save(work / "regions.png", transparency=0)
    recipe = Creation(
        version="astrally.creation/1",
        parts={
            name: Component(kind=parts[name].kind if name in parts else "region") for name in names
        },
        pixel_layers=layers,
    )
    (work / "parts.json").write_text(recipe.model_dump_json(indent=2, exclude_defaults=True))
    return recipe, regions


def separate(spec: PixelSource, parts: dict[str, Component], root: Path, output: Path) -> dict:
    from astrally.production.gates import guard_work

    suffix = Path(spec.image).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg"}:
        raise ValueError("Expected a PNG or JPEG")
    path = local(root, spec.image, suffix)
    guard_work(root, path, output, stage=5, method="3d")
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a fresh separation directory")
    digest = sha256(path)
    rgba = _decode(path)
    if sha256(path) != digest:
        raise ValueError("Source changed during separation")
    labels, edge = _components(rgba, spec)
    ids, names, count, residual = _assign(labels, spec, parts)
    del labels
    trimmed = _trim_grains(rgba, ids, names, residual, spec)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp) / "split"
        work.mkdir()
        Image.fromarray(rgba).save(work / "source.png")
        origins = dict.fromkeys(spec.seeds, "seed")
        if residual:
            origins[residual] = "residual"
        recipe, regions = _save_masks(work, rgba, ids, names, parts, origins)
        owners = {name: i for i, name in enumerate(sorted(names), 1)}
        pixels, _, _ = _visible_pass(work, recipe, owners, None, ())
        Image.fromarray(pixels).save(work / "composite.png")
        comparison = _compare(work / "source.png", work, pixels)
        with np.load(work / "front.npz", allow_pickle=False) as front:
            if not comparison["exact"] or not np.array_equal(front["layer_id"], ids):
                raise RuntimeError("Saved regions did not reproduce the source and ownership")
        report = dict(
            backend="lispect",
            source=spec.model_dump(),
            source_sha256=digest,
            size=list(ids.shape[::-1]),
            components=count,
            selected_edge=edge,
            trimmed_grains=trimmed,
            regions=regions,
            part_ids=owners,
            residual=residual,
            comparison=comparison,
            visible_only=True,
            visual_review="pending",
            sha256={p.name: sha256(p) for p in sorted(work.iterdir())},
        )
        (work / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
        work.rename(output)
    return dict(output_path=str(output), **report)
