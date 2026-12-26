"""Independently reconstruct the Metal ID masks, compare with CPU, and export the review."""

import argparse
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.production import face_edges as edges
from astrally.production import face_parts, face_passes, face_replay, face_review


def require(ok, what):
    if not ok:
        raise ValueError(what)


def raw(folder, direction, ext, dtype, shape, digest):
    path = folder / f"{direction}.{ext}"
    require(sha256(path) == digest, f"Changed file {path}")
    return np.fromfile(path, dtype).reshape(shape)


def resolve(ids, labels, jaw_y, *, jaw_start_y=None):
    """Reduce exactly 8 visible samples, independently of the Metal code."""
    roles = [face_passes._members(k) for k in labels]
    lut = np.array([sum(1 << edges.PARTS.index(n) for n in group) for group in roles], np.uint16)
    mask = lut[ids[..., 0]]
    varied = (ids != ids[..., :1]).any(-1)
    mixed = ids[varied]
    membership = lut[mixed]
    mask[varied] = 0
    for i in range(len(edges.PARTS)):
        mask[varied] |= (((membership >> i) & 1).sum(1) >= 4).astype(np.uint16) << i
    owner = ids[..., 0].copy()
    ranks = (mixed[:, :, None] == mixed[:, None, :]).sum(2)
    owner[varied] = mixed[np.arange(len(mixed)), ranks.argmax(1)]
    m = edges.unpack(mask)
    m["texture"] |= face_passes._strand_lines(m["hair"], owner)
    if jaw_start_y is None:
        lower = np.arange(mask.shape[0])[:, None] >= jaw_y
        m["jaw"] |= m["face"] & edges.border(m["head"]) & lower
    else:
        m["jaw"] = edges.border(m["face"])
        m["jaw"][:jaw_start_y] = False
    return m


def image_data(im):
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return face_review._png(buf.getvalue())


def audit_view(root, folder, d, row, record, labels, failures):
    h, w = record["height"], record["width"]
    pins = record["files"][d]
    rgba = raw(folder, d, "rgba", np.uint8, (h, w, 4), pins["rgba"])
    ids = raw(folder, d, "ids", np.uint8, (h, w, 8), pins["visible"])
    pair = raw(folder, d, "masks", "<u2", (h, w, 2), pins["masks"])
    lines = raw(folder, d, "lines", "<u2", (h, w), pins["lines"])
    overlay = raw(folder, d, "overlay", np.uint8, (h, w, 4), pins["overlay"])
    ref = edges._image(root, row["reference_parts"], True)
    require(np.array_equal(ref, pair[..., 0]), d + " reference changed")
    artwork = face_replay._still(edges._file(root, row["panel"]))
    require(
        int((np.asarray(artwork) != rgba).any(axis=2).sum()) == pins["different_pixels"],
        d + " RGBA residual",
    )
    require(
        np.array_equal(rgba[..., 3], np.rint((ids != 0).sum(-1) * 255 / 8)), d + " alpha/coverage"
    )
    if "jaw_start_y" in row:
        face_replay._check_reference_jaw(ref, row, d)
    masks = resolve(ids, labels, row["camera"]["y"], jaw_start_y=row.get("jaw_start_y"))
    bits = edges.pack(masks)
    require(np.array_equal(bits, pair[..., 1]), d + " visible mask")
    require(np.array_equal(bits & 0x2400, lines), d + " line pass")
    im = Image.fromarray(rgba)
    expected = face_replay._overlay(im, ref, bits)
    require(np.array_equal(overlay, expected.convert("RGBA")), d + " overlay")
    refs = edges.unpack(ref)
    edges._check_masks(refs)
    edges._check_masks(masks)
    scale = row["camera"]["samples_per_pixel"]
    scores = edges._score_view(d, row, refs, masks, scale, False, failures)
    require(scores == record["views"][d], d + " CPU vs Metal scores")
    layers = {p: face_review._layer(refs[p], masks[p], p, scale, scores[p]) for p in edges.PARTS}
    return dict(
        layers=layers,
        scores=scores,
        scale=scale,
        reference=image_data(artwork),
        capture=image_data(im),
        origin=row["origin"],
        reviewed=row["reviewed"],
        hidden=row["hidden"],
    )


def audit(registration, folder, output):
    folder = folder.resolve()
    reg, pin = face_replay._registration(registration.resolve())
    root = registration.resolve().parent
    edges._file(root, reg["source"])
    record = read_json(folder / "record.json")
    require(record.get("lines", "geometry") == reg["lines"], "Line definition changed")
    require(
        record["registration_sha256"] == pin and record["source_sha256"] == reg["source"]["sha256"],
        "Stale inputs",
    )
    require(
        record["diagnostic_only"] and not record["art_approved"] and not record["passed"],
        "Study approval",
    )
    require(
        record["threshold"] == edges.TARGET
        and record["tolerance_px"] == edges.RADIUS
        and record["samples"] == 8
        and record["coverage"] == 0.5,
        "Thresholds changed",
    )
    obj = face_parts.coverage_labels(reg["objects"])
    require(
        record["objects"][0] == "background" and set(record["objects"][1:]) == set(obj),
        "ID table changed",
    )
    labels = ["other"] + [obj[name] for name in record["objects"][1:]]
    failures = []
    views = {
        d: audit_view(root, folder, d, reg["views"][d], record, labels, failures)
        for d in edges.ANGLES
    }
    failures.append("study projection is diagnostic only")
    require(failures == record["failures"], "Changed occlusion or review status")
    data = dict(
        actor=reg["actor"],
        views=views,
        source=record["source_sha256"],
        manifest=sha256(folder / "record.json"),
        diagnostic=True,
        failures=failures,
        passed=False,
        threshold=edges.TARGET,
        radius=edges.RADIUS,
    )
    template = Path(face_review.__file__).with_name("face_review.html").read_text()
    with output.open("x") as f:
        f.write(
            template.replace(
                "__FACE_REVIEW__",
                json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c"),
            )
        )
    print(
        reg["actor"],
        "8 views, 120 slots",
        sum(m is not None for row in record["views"].values() for m in row.values()),
        "measured",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registration", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("html", type=Path)
    opts = parser.parse_args()
    audit(opts.registration, opts.evidence, opts.html)
