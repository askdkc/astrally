"""Decode full-float Blender object coverage. No submitted EXR or NPZ is executed or loaded."""

import json

import numpy as np

from .face_edges import PARTS, border, pack


def _crypto_id(value):
    # Cryptomatte's uint32_to_float32 conversion avoids denormal and NaN exponents.
    bits = int(value, 16)
    if (bits >> 23) & 255 in (0, 255):
        bits ^= 1 << 23
    return bits


def read_passes(path, layer):
    try:
        import OpenEXR
    except ImportError as exc:
        raise ValueError("Install Astrally [finish] for OpenEXR face passes") from exc
    exr = OpenEXR.File(str(path), separate_channels=True)
    header = exr.header()
    prefix = layer + ".CryptoObject"
    metadata = [k[:-4] for k, v in header.items() if k.endswith("/name") and v == prefix]
    if len(metadata) != 1 or header[metadata[0] + "conversion"] != "uint32_to_float32":
        raise ValueError("Missing Cryptomatte object IDs")
    ids = json.loads(header[metadata[0] + "manifest"])
    planes = {name: c.pixels for part in exr.parts for name, c in part.channels.items()}
    combined = np.stack([planes[layer + ".Combined." + c] for c in "RGBA"], -1)
    crypto = np.stack([planes[f"{prefix}{i:02}.{c}"] for i in range(4) for c in "rgba"], -1)
    if combined.dtype != np.float32 or crypto.dtype != np.float32:
        raise ValueError("Expected full precision face passes")
    return ids, combined, crypto


def _lookup(ids, objects):
    if objects.keys() - ids.keys():
        raise ValueError("Missing registered mesh IDs")
    labels = {_crypto_id(ids[name]): part for name, part in objects.items()}
    if len(labels) != len(objects) or 0 in labels:
        raise ValueError("Ambiguous object coverage IDs")
    return labels


def _members(part):
    if part == "other":
        return ()
    result = {part, "head"}
    if part in ("il", "ir"):
        result.add("x" + part[1])
    if part == "texture":
        result.add("hair")
    if part not in {"hair", "texture", "el", "er"}:
        result.add("face")
    return result


def _coverage(crypto, labels):
    weights = crypto[..., 1::2]
    if not np.isfinite(weights).all() or weights.min() < 0 or weights.max() > 1:
        raise ValueError("Invalid object coverage")
    sums = np.zeros((*crypto.shape[:2], len(PARTS)), np.float32)
    owners = crypto[..., ::2].view(np.uint32)
    for rank in range(weights.shape[-1]):
        weight = weights[..., rank]
        active = weight > 0
        if not active.any():
            continue
        values, index = np.unique(owners[..., rank][active], return_inverse=True)
        membership = np.zeros((len(values), len(PARTS)), np.float32)
        for i, value in enumerate(values):
            if int(value) not in labels:
                raise ValueError("Unregistered visible object")
            for part in _members(labels[int(value)]):
                membership[i, PARTS.index(part)] = 1
        sums[active] += membership[index] * weight[active, None]
    return {part: sums[..., i] >= 0.5 for i, part in enumerate(PARTS)}


def _strand_lines(hair, owner):
    """One-pixel seams between distinct visible locks, excluding the outer silhouette."""
    line = np.zeros_like(hair)
    for axis in (0, 1):
        neighbor = np.roll(hair, 1, axis)
        line |= hair & neighbor & (owner != np.roll(owner, 1, axis))
    line[0] = line[:, 0] = False
    return line


def extract(ids, combined, crypto, objects, *, contours, jaw_y):
    alpha = combined[..., 3]
    if not np.allclose(crypto[..., 1::2].sum(-1), alpha, atol=1e-5):
        raise ValueError("Incomplete or unsupported transparent coverage")
    labels = _lookup(ids, objects)
    parts = _coverage(crypto, labels)
    if contours:
        owner = crypto[..., 0].view(np.uint32)
        parts["texture"] |= _strand_lines(parts["hair"], owner)
        lower = np.arange(alpha.shape[0])[:, None] >= jaw_y
        parts["jaw"] |= parts["face"] & border(parts["head"]) & lower
    return pack(parts)
