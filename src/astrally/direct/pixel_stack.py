"""Registered part passes for create-3d. Motion is evidence, never a texture warp."""

from __future__ import annotations

import ctypes as ct
import json
import shutil
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image

from astrally.creation import Creation, local
from astrally.finish.composite import display, linear
from astrally.movie.project import fingerprint, sha256

from .host_cache import compiled_host


@dataclass
class Layer:
    part: str
    owner: int
    rgba: np.ndarray
    depth: np.ndarray
    motion: np.ndarray | None
    invalid: np.ndarray | None

    def hit(self, index, x, y):
        valid = self.invalid is not None and not self.invalid[y, x]
        return dict(
            layer=index,
            part=self.part,
            rgba=self.rgba[y, x].tolist(),
            depth_m=float(self.depth[y, x]),
            backward_px=self.motion[y, x].tolist() if valid else None,
        )


def _png(path, shape=None):
    with path.open("rb") as stream:
        header = stream.read(26)
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        if header[24:26] != b"\x08\x06" or not 0 < width * height <= 4096 * 2160:
            raise ValueError(f"Expected an RGBA8 PNG up to 8,847,360 pixels: {path}")
        stream.seek(0)
        with Image.open(stream, formats=["PNG"]) as image:
            if (
                image.mode != "RGBA"
                or image.size != (width, height)
                or getattr(image, "n_frames", 1) != 1
                or (shape is not None and image.size != shape[::-1])
            ):
                raise ValueError(f"Expected registered RGBA8 still PNG: {path}")
            return np.asarray(image)


def _fields(path, covered, field_id):
    shape = covered.shape
    try:
        with ZipFile(path) as data:

            def read(name, stride):
                entry = data.getinfo(name + ".npy")
                if entry.file_size > shape[0] * shape[1] * stride + 10240:
                    raise ValueError("Oversized field")
                with data.open(entry) as stream:
                    return np.lib.format.read_array(stream, allow_pickle=False)

            depth = read("depth_m", 4)
            ids = tick = None
            if field_id is not None:
                ids = read("part_id" if "part_id.npy" in data.namelist() else "object_id", 4)
            if "tick_120.npy" in data.namelist():
                tick = read("tick_120", 8)
            motion = read("backward_px", 8) if "backward_px.npy" in data.namelist() else None
            # Fields.sample has both directions. Temporal.Passes only has backward motion.
            key = "disocclusion" if "disocclusion.npy" in data.namelist() else "occlusion"
            invalid = read(key, 1) if key + ".npy" in data.namelist() else None
    except (BadZipFile, EOFError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid depth/motion NPZ: {path}") from exc
    if depth.dtype != np.float32 or depth.shape != shape:
        raise ValueError("Expected registered float32 depth_m")
    if ids is not None and (
        ids.shape != shape or ids.dtype.kind not in "iu" or np.any(ids[covered] != field_id)
    ):
        raise ValueError(f"Layer coverage disagrees with field_id in {path.name}")
    if tick is not None and (tick.shape or tick.dtype.kind not in "iu" or tick < 0):
        raise ValueError("Expected a nonnegative integer tick_120")
    if (motion is None) != (invalid is None) or (
        motion is not None
        and (
            motion.shape != (*shape, 2)
            or motion.dtype != np.float32
            or invalid.shape != shape
            or invalid.dtype != bool
            or not np.isfinite(motion).all()
        )
    ):
        raise ValueError("Expected registered finite float32 backward_px and bool occlusion")
    return np.ascontiguousarray(depth), motion, invalid, None if tick is None else int(tick)


def _snapshot(recipe, root, work, owners):
    """Make editable copies before decoding. Keep geometry and rig sources in the original."""
    layers = []
    copies = []
    shape = None
    tick = None
    for i, spec in enumerate(recipe.pixel_layers, 1):
        stem = f"{i:03d}-{spec.part}"
        image = work / f"{stem}.png"
        shutil.copyfile(local(root, spec.rgba, ".png"), image)
        if spec.visible_only:
            copies.append(spec.model_copy(update={"rgba": image.name}))
            continue
        rgba = _png(image, shape)
        shape = rgba.shape[:2]
        fields = None
        if spec.fields:
            fields = f"{stem}.npz"
            shutil.copyfile(local(root, spec.fields, ".npz"), work / fields)
            depth, motion, invalid, at = _fields(work / fields, rgba[..., 3] > 0, spec.field_id)
            if at is not None:
                if tick is not None and at != tick:
                    raise ValueError("Pixel layers disagree on tick_120")
                tick = at
        else:
            depth = np.broadcast_to(np.float32(spec.depth_m), shape)
            motion = invalid = None
        if np.any((rgba[..., 3] != 0) & ((depth <= 0) | ~np.isfinite(depth))):
            raise ValueError(f"{stem}: every covered sample needs positive finite depth_m")
        layers.append(Layer(spec.part, owners[spec.part], rgba, depth, motion, invalid))
        copies.append(spec.model_copy(update={"rgba": image.name, "fields": fields}))
    editable = Creation(
        version=recipe.version,
        parts={name: {"kind": recipe.parts[name].kind} for name in owners},
        pixel_layers=copies,
    )
    (work / "parts.json").write_text(editable.model_dump_json(indent=2, exclude_defaults=True))
    return editable, layers, tick


@cache
def _library():
    with compiled_host("pixel_stack") as binary:
        lib = ct.CDLL(str(binary))
    lib.pixel_tile.argtypes = [ct.c_size_t, ct.c_int, ct.c_int] + [ct.c_void_p] * 7
    lib.pixel_tile.restype = ct.c_int
    lib.visible_plane.argtypes = [ct.c_size_t, ct.c_int] + [ct.c_void_p] * 3
    lib.visible_plane.restype = ct.c_int
    return lib


def _compose(layers, selection=0, probes=()):
    h, w = layers[0].depth.shape
    if any(
        layer.depth.shape != (h, w)
        or layer.depth.dtype != np.float32
        or layer.rgba.shape != (h, w, 4)
        or layer.rgba.dtype != np.uint8
        for layer in layers
    ):
        raise ValueError("Expected matching float32 depth and RGBA8 planes")
    front = np.empty(h * w, np.uint8)
    pixels = np.empty((h * w, 4), np.uint8)
    owners = np.array([layer.owner for layer in layers], np.int32)
    table = np.rint(linear(np.arange(256) / 255) * (1 << 24)).astype(np.int64)
    samples = {}
    kernel = _library().pixel_tile
    # Bound scratch space even when many passes overlap.
    step = min(65536, 2**20 // len(layers))
    for start in range(0, h * w, step):
        end = min(start + step, h * w)
        n = end - start
        rgba = np.ascontiguousarray(
            np.stack([layer.rgba.reshape(-1, 4)[start:end] for layer in layers])
        )
        z = np.stack([layer.depth.reshape(-1)[start:end] for layer in layers]).view(np.uint32)
        light = np.zeros((n, 4), np.int64)
        here = [(x, y) for x, y in probes if start <= y * w + x < end]
        order = np.zeros((n, len(layers)), np.uint8) if here else None
        if kernel(
            n,
            len(layers),
            selection,
            rgba.ctypes.data,
            z.ctypes.data,
            owners.ctypes.data,
            table.ctypes.data,
            light.ctypes.data,
            front[start:end].ctypes.data,
            order.ctypes.data if here else None,
        ):
            raise RuntimeError("Lispect pixel integration failed")
        covered = light[:, 3:]
        rgb = light[:, :3] / (np.maximum(covered, 1) * (1 << 24))
        pixels[start:end, :3] = np.rint(display(rgb) * 255)
        pixels[start:end, 3:] = np.rint(covered * (255 / (1 << 30)))
        for x, y in here:
            indices = order[y * w + x - start]
            samples[x, y] = [layers[int(i) - 1].hit(int(i), x, y) for i in indices if i]
    return pixels.reshape(h, w, 4), front.reshape(h, w), samples


def _front_pass(work, layers, front, tick):
    depth = np.zeros(front.shape, np.float32)
    motion = np.zeros((*front.shape, 2), np.float32)
    invalid = np.ones(front.shape, bool)
    owners = np.array([0] + [layer.owner for layer in layers], np.uint32)
    stats = []
    for i, layer in enumerate(layers, 1):
        mask = front == i
        depth[mask] = layer.depth[mask]
        if layer.motion is not None:
            valid = mask & ~layer.invalid
            motion[valid] = layer.motion[valid]
            invalid[valid] = False
        stats.append(
            dict(
                part=layer.part,
                layer=i,
                covered=int(np.count_nonzero(layer.rgba[..., 3])),
                nearest=int(mask.sum()),
            )
        )
    np.savez_compressed(
        work / "front.npz",
        layer_id=front,
        part_id=owners[front],
        depth_m=depth,
        backward_px=motion,
        occlusion=invalid,
        **({"tick_120": tick} if tick is not None else {}),
    )
    return stats


def _visible_pass(work, recipe, owners, focus, probes):
    """Stream disjoint masks. Never infer a metric depth or reveal an invented plate."""
    shape = None
    stats = []
    index = [0]
    stamp = _library().visible_plane
    for i, spec in enumerate(recipe.pixel_layers, 1):
        rgba = _png(work / spec.rgba, shape)
        if shape is None:
            shape = rgba.shape[:2]
            front = np.zeros(shape, np.uint8)
            pixels = np.empty_like(rgba)
        if stamp(front.size, i, rgba.ctypes.data, front.ctypes.data, pixels.ctypes.data):
            raise ValueError(f"Overlapping visible-only regions at layer {i}")
        count = int(np.count_nonzero(rgba[..., 3]))
        stats.append(dict(part=spec.part, layer=i, covered=count, nearest=count))
        index.append(owners[spec.part])
    ids = np.array(index, np.uint32)[front]
    np.savez_compressed(work / "front.npz", layer_id=front, part_id=ids)
    if focus:
        mask = ids == owners[focus]
        for name, keep in (("only", mask), ("without", ~mask)):
            Image.fromarray(np.where(keep[..., None], pixels, 0)).save(work / f"{name}.png")
    samples = {}
    for x, y in probes:
        if not (0 <= x < shape[1] and 0 <= y < shape[0]):
            raise ValueError("Probe outside image")
        i = int(front[y, x])
        samples[x, y] = []
        if i:
            samples[x, y].append(
                dict(
                    layer=i,
                    part=recipe.pixel_layers[i - 1].part,
                    rgba=pixels[y, x].tolist(),
                    depth_m=None,
                    backward_px=None,
                )
            )
    return pixels, stats, samples


def _compare(path, work, pixels):
    target = _png(path, pixels.shape[:2])
    delta = np.abs(pixels.astype(np.int16) - target)
    error = delta.max(axis=2).astype(np.uint8)
    Image.fromarray(error).save(work / "difference.png")
    return dict(
        reference_sha256=sha256(path),
        exact=not error.any(),
        changed_pixels=int(np.count_nonzero(error)),
        max_channel_error=int(error.max()),
    )


def review(recipe: Creation, root: Path, output: Path, *, focus=None, probes=(), reference=None):
    from astrally.production.gates import guard_work

    if not recipe.pixel_layers:
        raise ValueError("--pixels requires pixel_layers")
    owners = {name: i for i, name in enumerate(sorted({p.part for p in recipe.pixel_layers}), 1)}
    if focus is not None and focus not in owners:
        raise ValueError("--focus must name a part with pixel layers")
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a fresh pixel review directory")
    paths = [local(root, p.rgba, ".png") for p in recipe.pixel_layers]
    paths.extend(local(root, p.fields, ".npz") for p in recipe.pixel_layers if p.fields)
    target = local(root, reference, ".png") if reference is not None else None
    if target:
        paths.append(target)
    guard_work(root, output, *paths, stage=5, method="3d")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp) / "review"
        work.mkdir()
        editable, layers, tick = _snapshot(recipe, root, work, owners)
        if recipe.pixel_layers[0].visible_only:
            pixels, stats, samples = _visible_pass(work, editable, owners, focus, probes)
        else:
            h, w = layers[0].depth.shape
            if any(not (0 <= x < w and 0 <= y < h) for x, y in probes):
                raise ValueError("Probe outside image")
            pixels, front, samples = _compose(layers, probes=probes)
            stats = _front_pass(work, layers, front, tick)
        h, w = pixels.shape[:2]
        Image.fromarray(pixels).save(work / "composite.png")
        report = dict(
            backend="lispect",
            size=[w, h],
            part_ids=owners,
            focus=focus,
            recipe_sha256=fingerprint(recipe.model_dump()),
            visual_review="pending",
            tick_120=tick,
            layers=stats,
            visible_only=recipe.pixel_layers[0].visible_only,
            probes=[
                dict(x=x, y=y, rgba=pixels[y, x].tolist(), hits=samples[x, y]) for x, y in probes
            ],
        )
        if focus and layers:
            for name, selection in (("only", owners[focus]), ("without", -owners[focus])):
                selected, _, _ = _compose(layers, selection)
                Image.fromarray(selected).save(work / f"{name}.png")
        if target:
            report["comparison"] = _compare(target, work, pixels)
        report["sha256"] = {p.name: sha256(p) for p in sorted(work.iterdir())}
        (work / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
        work.rename(output)
    return dict(output_path=str(output), **report)
