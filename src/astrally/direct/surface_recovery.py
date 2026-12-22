"""Recover periodic surfaces and independently shadowed RGB light contributions."""

from __future__ import annotations

import ctypes as ct
from functools import cache
from math import gcd
from pathlib import Path
from typing import Annotated

import numpy as np
from PIL import Image
from pydantic import Field

from astrally.creation import local
from astrally.finish.composite import display, linear
from astrally.movie.project import Name, Record, Text, read_json, sha256
from astrally.production.gates import guard_work

from .host_cache import compiled_host

RGB = Annotated[
    list[Annotated[float, Field(ge=0, le=1e6, allow_inf_nan=False)]],
    Field(min_length=3, max_length=3),
]


class Light(Record):
    rgb: RGB
    shadow: Text


class Lighting(Record):
    ambient: RGB
    lights: dict[Name, Light] = Field(min_length=2, max_length=16)


@cache
def _lib():
    with compiled_host("surface_recovery") as path:
        lib = ct.CDLL(str(path))
    i, p = ct.c_int, ct.c_void_p
    lib.light_transport.argtypes = [ct.c_size_t, i] + [p] * 8
    lib.score_shifts.argtypes = [i, i, p, p, i, p, i, p, p]
    lib.estimate_tile.argtypes = [i, i] + [p] * 6
    lib.attached_shadows.argtypes = [i, i] + [p] * 5
    lib.quilt.argtypes = [i, i, i, p, p, p, i, p]
    lib.grain_pass.argtypes = [i, p, p, p, p, p]
    lib.lispect_call_texture_sample.argtypes = [ct.c_int64] * 3 + [ct.POINTER(ct.c_int64)]
    lib.lispect_call_branch.argtypes = [ct.c_int64] * 3 + [ct.POINTER(ct.c_int64)]
    return lib


def _ptrs(*arrays):
    if not all(a.flags.c_contiguous and a.flags.aligned for a in arrays):
        raise ValueError("Expected packed recovery buffers")
    return [a.ctypes.data for a in arrays]


def light_pass(path: Path, root, output, rgba):
    """Read target-specific occlusion passes. Only invert supported, opaque samples."""
    path = path.resolve(strict=True)
    pin = sha256(path)
    spec = Lighting.model_validate(read_json(path))
    masks = [local(path.parent, v.shadow, ".png") for v in spec.lights.values()]
    guard_work(root, output, path, *masks, stage=5, method="3d")
    h, w = rgba.shape[:2]
    maps = np.empty((len(masks), h, w), np.uint8)
    hashes = {}
    for k, (name, mask) in enumerate(zip(spec.lights, masks, strict=True)):
        digest = sha256(mask)
        with mask.open("rb") as stream:
            header = stream.read(26)
            stream.seek(0)
            if header[24:26] != b"\x08\x00":
                raise ValueError("Shadow maps must be grayscale 8-bit PNGs")
            with Image.open(stream, formats=["PNG"]) as im:
                if (
                    im.size != (w, h)
                    or getattr(im, "n_frames", 1) != 1
                    or im.getexif().get(274, 1) != 1
                    or "transparency" in im.info
                ):
                    raise ValueError("Expected registered opaque shadow maps")
                maps[k] = np.asarray(im)
        if sha256(mask) != digest:
            raise ValueError("Changed shadow map")
        hashes[name] = digest
    if pin != sha256(path):
        raise ValueError("Changed lighting recipe")
    energy = np.array([spec.ambient] + [v.rgb for v in spec.lights.values()])
    totals = energy.sum(0)
    if not totals.all() or not np.all(energy[1:].sum(1) > 0):
        raise ValueError("Every light and total RGB channel needs positive energy")
    powers = np.rint(energy / totals * 65535).astype(np.int32)
    decode = np.rint(linear(np.arange(256) / 255) * 65535).astype(np.uint16)
    encode = np.rint(display(np.arange(65536) / 65535) * 255).astype(np.uint8)
    out = rgba.copy()
    overlap = np.zeros((h, w), np.uint8)
    invalid = np.zeros_like(overlap)
    if (
        rgba.shape != (h, w, 4)
        or rgba.dtype != np.uint8
        or _lib().light_transport(
            w * h, len(maps), *_ptrs(rgba, maps, powers, decode, encode, out, overlap, invalid)
        )
    ):
        raise ValueError("Invalid light transport pass")
    return (
        out,
        overlap,
        invalid,
        dict(
            recipe_sha256=pin,
            maps=hashes,
            overlap_pixels=int((overlap > 1).sum()),
            unsupported_pixels=int(invalid.sum()),
        ),
    )


def _shifts(rgba, known):
    """Propose lattice vectors from autocorrelation, then check joint colour in image space."""
    h, w = known.shape
    if min(h, w) < 18:
        return []
    # High-pass differences suppress a smooth lighting ramp and flat background.
    edges = np.zeros((h, w), np.int16)
    for axis in (0, 1):
        a, b = (np.s_[1:, :], np.s_[:-1, :]) if axis == 0 else (np.s_[:, 1:], np.s_[:, :-1])
        delta = np.abs(rgba[a][..., :3].astype(np.int16) - rgba[b][..., :3]).max(2)
        edges[a] = np.maximum(edges[a], delta * (known[a] & known[b]))
    points = np.flatnonzero(edges >= 16)
    if len(points) < max(128, known.sum() // 40):
        return []
    candidates = set()
    # A bounded window keeps the Fourier scratch independent of delivery size.
    windows = {(int(max(0, h - 384) * f), int(max(0, w - 384) * (1 - f))) for f in (0, 0.5, 1)}
    for y, x in windows:
        patch = edges[y : y + 384, x : x + 384].astype(np.float32)
        if patch.std() < 4:
            continue
        ph, pw = patch.shape
        shape = (2 * ph, 2 * pw)
        spectrum = np.fft.rfft2(patch - patch.mean(), s=shape, axes=(0, 1))
        corr = np.fft.irfft2(np.abs(spectrum) ** 2, s=shape, axes=(0, 1))
        mh, mw = min(ph // 2, h // 3), min(pw // 2, w // 3)
        region = np.roll(corr, mw, axis=1)[: mh + 1, : 2 * mw + 1]
        peaks = region > corr[0, 0] * 0.16
        for axis in (0, 1):
            for d in (-1, 1):
                peaks &= region >= np.roll(region, d, axis=axis)
        peaks[0, : mw + 1] = False
        yx = np.argwhere(peaks)
        for j in np.argsort(-region[peaks])[:96]:
            dy, dx = map(int, yx[j])
            candidates.add((dx - mw, dy))
    if not candidates:
        return []
    vectors = np.array(sorted(candidates, key=lambda p: (p[0] ** 2 + p[1] ** 2, p)), np.int32)
    index = np.ascontiguousarray(points[:: max(1, len(points) // 4096)], dtype=np.int32)
    stats = np.zeros_like(vectors)
    if _lib().score_shifts(
        w,
        h,
        *_ptrs(rgba, known),
        len(index),
        index.ctypes.data,
        len(vectors),
        *_ptrs(vectors, stats),
    ):
        raise RuntimeError("Lispect displacement scoring failed")
    return [tuple(map(int, v)) for v in vectors[stats[:, 1] > 0]]


def _phases(shape, u, v):
    # Two points are copies iff their difference has integer coordinates
    # in this lattice. This also handles staggered rows and diagonal motifs.
    a, b = u
    c, d = v
    det = abs(a * d - b * c)
    # Reduce to a horizontal row period plus an offset every g scanlines.
    # The search is bounded by the FFT window. No full-image sort is needed.
    g = gcd(b, d)
    width = det // g
    if d:
        j = next(j for j in range(d // g) if (g - b * j) % d == 0)
        shift = (j * a + ((g - b * j) // d) * c) % width
    else:
        shift = a % width
    y, x = np.ogrid[: shape[0], : shape[1]]
    return ((y % g) * width + (x - (y // g) * shift) % width).astype(np.int32)


def motif(rgba, known):
    """Use original observations only. Reserve a deterministic subset for validation."""
    h, w = known.shape
    if rgba.shape != (h, w, 4) or rgba.dtype != np.uint8 or known.dtype != bool:
        raise ValueError("Invalid pattern input")
    vectors = _shifts(rgba, known)
    if len(vectors) < 2:
        return None
    holdout = (np.random.default_rng(1837).integers(0, 8, (h, w), dtype=np.uint8) == 0) & known
    train = known & ~holdout
    if holdout.sum() < 64:
        return None
    for v in vectors[1:]:
        u = vectors[0]
        count = abs(u[0] * v[1] - u[1] * v[0])
        if not 2 <= count <= min(65536, known.size // 8):
            continue
        phase = _phases(known.shape, u, v)
        tile = np.zeros((count, 3), np.uint8)
        sample = np.zeros(count, np.int32)
        support = np.zeros(count, np.uint32)
        if _lib().estimate_tile(h * w, count, *_ptrs(rgba, train, phase, tile, sample, support)):
            raise RuntimeError("Lispect motif estimation failed")
        valid = support > 0
        if valid.mean() < 0.95 or np.ptp(tile[valid], axis=0).max() < 20:
            return None
        test = phase[holdout]
        error = np.abs(rgba[holdout, :3].astype(int) - tile[test])
        matched = float(np.mean((error.max(1) <= 4) & valid[test]))
        if matched < 0.78:
            return None
        return (
            tile[phase],
            support[phase],
            sample[phase],
            dict(mode="lattice", vectors=[u, v], validated_pixels=len(test), agreement=matched),
        )
    return None


def _flat_reference(rgba, known, box):
    """Use only registered, agreeing, unoccluded bands above and below the subject."""
    h, w = known.shape
    x0, y0, x1, y1 = box
    size = min(x1 - x0, y1 - y0)
    if w < 2 or y0 < 4 or y1 + max(5, size // 4) > h:
        return None
    top = np.s_[y0 - 4 : y0, :]
    bottom = np.s_[h - 4 : h, :]
    ref = rgba[top][0, :, :3]
    good = known[top].all(0) & known[bottom].all(0)
    for strip in (top, bottom):
        good &= (np.abs(rgba[strip][..., :3].astype(np.int16) - ref) <= 2).all((0, 2))
    if good.mean() < 0.8 or np.abs(np.diff(ref.astype(int), axis=0)).max() > 3:
        return None
    return np.broadcast_to(ref, (h, w, 3)).copy(), np.broadcast_to(good, (h, w)).copy()


def _branches(loss, center, foot, size):
    y, x = np.nonzero(loss >= 8)
    radius = np.hypot(x - center, y - foot) / size
    angle = np.arctan2(y - foot, x - center)
    sector = np.rint(angle * 36 / (2 * np.pi)).astype(int) % 36
    rings = np.minimum((radius * 20).astype(int), 39)
    bins = np.bincount(sector * 40 + rings, minlength=36 * 40).reshape(36, 40)
    votes = bins + np.roll(bins, 1, 0) + np.roll(bins, -1, 0)
    found = []
    for k in np.argsort(-votes[:, 8:].sum(1)):
        occupied = votes[k] >= 2
        ok = ct.c_int64()
        if _lib().lispect_call_branch(
            int(occupied[2:8].sum()), int(occupied[8:].sum()), int(occupied.sum()), ct.byref(ok)
        ):
            raise RuntimeError("Shadow direction scoring failed")
        if ok.value and all(abs((k - j + 18) % 36 - 18) >= 5 for j in found):
            found.append(int(k))
    return [10 * k for k in found]


def _texture_means(rgba, known):
    # Separate slow local illumination from the pattern with 13x13 box sums.
    # Do not count the foreground or transparent samples in the denominator.
    def sums(channel):
        values = np.pad(channel, ((7, 6), (7, 6)))
        integral = values.cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
        return (integral[13:, 13:] - integral[:-13, 13:]) - (
            integral[13:, :-13] - integral[:-13, :-13]
        )

    count = sums(known)
    means = np.empty_like(rgba)
    for c in range(3):
        means[..., c] = (sums(known * rgba[..., c]) + count // 2) // np.maximum(1, count)
    means[..., 3] = count
    return means


def directional_shadows(rgba, known, box, pattern, patches):
    """Find separate shadow directions on a verified plane, without assuming a light count."""
    signal = rgba
    if patches is not None:
        _, _, base = patches
        means = _texture_means(rgba, known)
        signal = means.copy()
        signal[..., 3] = 255
        ref = np.broadcast_to(base, means.shape[:2] + (3,)).copy()
        eligible = means[..., 3] >= 24
    elif pattern is None:
        flat = _flat_reference(rgba, known, box)
        if flat is None:
            return None
        ref, eligible = flat
    else:
        ref, support, _, _ = pattern
        eligible = support > 0
    h, w = known.shape
    x0, y0, x1, foot = box
    size = min(x1 - x0, foot - y0)
    if size < 8:
        return None
    center = (x0 + x1) // 2
    y, x = np.ogrid[:h, :w]
    eligible &= known & (np.abs(x - center) <= 2 * size) & (np.abs(y - foot) <= size)
    seed = (np.abs(x - center) <= size * 0.34) & (np.abs(y - foot) <= size * 0.15)
    loss = np.zeros_like(known, dtype=np.uint8)
    if _lib().attached_shadows(w, h, *_ptrs(signal, ref, eligible, seed, loss)):
        raise RuntimeError("Shadow tracing failed")
    angles = _branches(loss, center, foot, size)
    if not angles or (pattern is None and len(angles) < 2):
        return None
    if patches is not None:
        corrected = rgba.copy()
        if _lib().grain_pass(h * w, *_ptrs(rgba, means, base, loss, corrected)):
            raise RuntimeError("Lispect texture relighting failed")
        return corrected[..., :3], loss > 6, angles
    return ref, loss > 0, angles


def observed_mask(rgba, ids, focus, rows):
    allowed = np.ones(256, bool)
    allowed[0] = allowed[focus] = False
    for i, row in rows.items():
        if row["meaning"]["basis"] in ("authored", "example") and row["role"] not in {
            "backdrop",
            "ground",
            "support",
        }:
            allowed[i] = False
    return allowed[ids] & (rgba[..., 3] == 255)


def restore_pattern(pattern, rgba, ids, focus, fields, plate):
    """Limit restoration to a verified opaque occluder and its supported phases."""
    ref, support, sample, report = pattern
    target = ids == focus
    rim = np.zeros_like(target)
    rim[1:] |= target[:-1]
    rim[:-1] |= target[1:]
    rim[:, 1:] |= target[:, :-1]
    rim[:, :-1] |= target[:, 1:]
    rim &= ~target
    # A repeating background elsewhere in the frame does not prove a local match.
    if not rim.any() or not np.all(rgba[target, 3] == 255):
        return None
    delta = ref[rim].astype(np.int16) - rgba[rim, :3]
    match = (np.abs(delta).max(1) <= 5) & (support[rim] > 0) & (rgba[rim, 3] == 255)
    if match.mean() < 0.55:
        return None
    supported = target & (support > 0)
    if not supported.any():
        return None
    # Previously unassigned neighbouring pixels can be part of a fine line.
    # Do not replace the observed pattern outside the object's mask.
    fringe = (fields["fill_owner"] == focus) & ~target
    plate[fringe] = 0
    for key in ("method", "fill_owner", "behind_id"):
        fields[key][fringe] = 0
    fields["pattern_support"] = np.where(supported, support, 0)
    fields["pattern_sample"] = np.where(supported, sample, -1)
    fields["behind_id"][supported] = ids.ravel()[sample[supported]]
    fields["method"][supported] = 4
    fields["fill_owner"][supported] = focus
    plate[supported, :3] = ref[supported]
    plate[supported, 3] = 255
    return dict(**report, rim_agreement=float(match.mean()), restored_pixels=int(supported.sum()))


def _patch_pool(rgba, known, box):
    """Look for stationary detail on all sides. Do not quilt across distinct materials."""
    h, w = known.shape
    side = min(16, min(w, h) // 6)
    if side < 6:
        return None
    x0, y0, x1, y1 = box
    reach = max(x1 - x0, y1 - y0, 4 * side)
    x, y = max(0, x0 - reach), max(0, y0 - reach)
    nx = (min(w, x1 + reach) - x) // side
    ny = (min(h, y1 + reach) - y) // side
    if min(nx, ny) < 4:
        return None
    # A fixed upper bound keeps descriptor and candidate work independent of 4K frame size.
    grid = np.arange(nx * ny, dtype=np.int32)
    if grid.size > 2048:
        grid = np.random.default_rng(311).choice(grid, 2048, replace=False)
    xs = x + (grid % nx) * side
    ys = y + (grid // nx) * side
    offsets = (np.arange(side)[:, None] * w + np.arange(side)).ravel()
    start = ys * w + xs
    complete = known.ravel()[start[:, None] + offsets].all(1)
    start, xs, ys = start[complete], xs[complete], ys[complete]
    if len(start) < 12:
        return None
    rgb = rgba.reshape(-1, 4)[start[:, None] + offsets, :3].astype(np.int16)
    means = rgb.mean(1)
    median = np.median(means, axis=0)
    roughness = np.abs(np.diff(rgb.reshape(len(rgb), side, side, 3), axis=2)).mean((1, 2, 3))
    target = np.median(roughness)
    if target < 12:
        return None
    valid = np.zeros(len(start), bool)
    for k in range(len(start)):
        ok = ct.c_int64()
        if _lib().lispect_call_texture_sample(
            int(np.abs(means[k] - median).max()),
            int(roughness[k]),
            int(abs(roughness[k] - target)),
            ct.byref(ok),
        ):
            raise RuntimeError("Texture descriptor check failed")
        valid[k] = ok.value
    if valid.mean() < 0.60 or valid.sum() < 12:
        return None
    if not (
        valid[xs < x0].any()
        and valid[xs >= x1].any()
        and valid[ys < y0].any()
        and valid[ys >= y1].any()
    ):
        return None
    pool = np.random.default_rng(911).permutation(start[valid]).astype(np.int32)
    return side, pool, np.rint(median).astype(np.uint8)


def backing(rgba, known, box):
    repeat = motif(rgba, known)
    if repeat is not None:
        return repeat, None
    return None, _patch_pool(rgba, known, box)


def restore_patches(pool, rgba, ids, focus, fields, plate):
    side, starts, _ = pool
    h, w = ids.shape
    hole = ids == focus
    if not np.all(rgba[hole, 3] == 255):
        return None
    pick = np.full(ids.shape, -1, np.int32)
    if _lib().quilt(w, h, side, *_ptrs(rgba, hole, starts), len(starts), pick.ctypes.data):
        raise RuntimeError("Texture reconstruction failed")
    selected = pick[hole]
    if (selected < 0).any() or hole.ravel()[selected].any():
        raise RuntimeError("A patch donor is not an observation")
    plate[hole] = rgba.reshape(-1, 4)[selected]
    fields["method"][hole] = 5
    fields["fill_owner"][hole] = focus
    fields["behind_id"][hole] = ids.ravel()[selected]
    fields["pattern_sample"] = pick
    return dict(
        mode="patches", side=side, source_patches=len(starts), restored_pixels=len(selected)
    )


def confirmed_plane(relit, material, known, box, hole, fields):
    """Prevent occluded colours from leaking into an otherwise verified smooth plane."""
    flat = _flat_reference(material, known, box)
    if flat is None:
        return
    ref, valid = flat
    y, x = np.nonzero(valid & known)
    if not len(y):
        return
    loss = ref[y, x].astype(np.int16) - material[y, x, :3]
    if (np.abs(loss).max(1) <= 3).mean() < 0.75:
        return
    supported = hole & valid & (fields["behind_id"] != 0) & (relit[..., 3] == 255)
    relit[supported, :3] = ref[supported]
