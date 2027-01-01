"""Replay registered anime face evidence. Scores are never read from the producer."""

from __future__ import annotations

import hashlib
import io
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import fingerprint, read_json, sha256

PARTS = (
    "xl",
    "xr",
    "il",
    "ir",
    "bl",
    "br",
    "nose",
    "lip",
    "el",
    "er",
    "jaw",
    "face",
    "hair",
    "texture",
    "head",
)
LINES = {"jaw", "texture"}
ANGLES = ("front", "front_right", "right", "back_right", "back", "back_left", "left", "front_left")
TARGET = 0.95
RADIUS = 2
LEGACY_VERSION = "astrally.face-edges/1"
VERSION = "astrally.face-edges/2"
BITS = {part: 1 << i for i, part in enumerate(PARTS)}
SIDE_VIEWS = ("front_left", "front_right", "left", "right")
EYES = tuple({prefix + side for prefix in "xib"} for side in "lr")


def visible_bits(mask):
    return int(np.bitwise_or.reduce(mask, axis=None, initial=0))


def border(mask):
    m = np.pad(mask, 1)
    return mask & ~(m[1:-1, :-2] & m[1:-1, 2:] & m[:-2, 1:-1] & m[2:, 1:-1])


def _hits(src, dst, radius):
    """Locate matching samples in one direction using a Euclidean disk."""
    try:
        import cv2
    except ImportError:
        found = np.zeros_like(dst)
        r = int(radius)
        for dy in range(-r, r + 1):
            dx = int(math.sqrt(max(0, radius**2 - dy**2)))
            if dy and abs(dy) >= len(dst):
                continue
            row = np.zeros_like(dst)
            if dy >= 0:
                row[dy:] = dst[: len(dst) - dy]
            else:
                row[:dy] = dst[-dy:]
            for offset in range(-dx, dx + 1):
                if abs(offset) >= row.shape[1]:
                    continue
                if offset >= 0:
                    found[:, offset:] |= row[:, : row.shape[1] - offset]
                else:
                    found[:, :offset] |= row[:, -offset:]
        return found & src
    distance = cv2.distanceTransform((~dst).astype("uint8"), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return src & (distance <= radius + 1e-6)


def _edge_samples(a, b, line, scale):
    """Return edge samples and directional hits within a shared bounding box."""
    if not math.isfinite(scale) or not 1 <= scale <= 8 or a.ndim != 2 or b.shape != a.shape:
        raise ValueError("Invalid face registration")
    a, b = a.astype(bool, copy=False), b.astype(bool, copy=False)
    # Crop both sides to the same union. A zero border outside it contributes
    # neither edge samples nor nearest neighbours, even for thin, disjoint parts.
    union = a | b
    rows = np.flatnonzero(union.any(axis=1))
    if not rows.size:
        return None
    cols = np.flatnonzero(union.any(axis=0))
    box = np.s_[rows[0] : rows[-1] + 1, cols[0] : cols[-1] + 1]
    a, b = a[box], b[box]
    x, y = (a, b) if line else (border(a), border(b))
    if not x.any() or not y.any():
        empty = np.zeros_like(x)
        return box, x, y, empty, empty
    radius = scale * RADIUS
    return box, x, y, _hits(x, y, radius), _hits(y, x, radius)


def compare(a, b, *, line=False, scale=1.0):
    """Symmetric nearest-edge F1 in reference pixels, with no local realignment."""
    samples = _edge_samples(a, b, line, scale)
    if samples is None:
        return None
    box, x, y, ref_hits, cg_hits = samples
    na, nb = int(np.count_nonzero(x)), int(np.count_nonzero(y))
    a, b = a[box].astype(bool, copy=False), b[box].astype(bool, copy=False)
    return _metric(
        int((a & b).sum()),
        int((a | b).sum()),
        na,
        nb,
        int(np.count_nonzero(ref_hits)),
        int(np.count_nonzero(cg_hits)),
        line=line,
    )


def _metric(intersection, union, na, nb, hits_a, hits_b, *, line):
    if not na and not nb:
        return None
    if not (
        0 <= hits_a <= na <= union and 0 <= hits_b <= nb <= union and 0 <= intersection <= union
    ):
        raise ValueError("Inconsistent face edge counts")
    recall = hits_a / na if na else 0.0
    precision = hits_b / nb if nb else 0.0
    score = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return dict(
        f1=score,
        precision=precision,
        recall=recall,
        ref=na,
        cg=nb,
        iou=None if line else intersection / union,
        passed=score >= TARGET,
    )


def _file(root, pin):
    rel = Path(pin["file"])
    p = root / rel
    if (
        rel.is_absolute()
        or ".." in rel.parts
        or not p.is_file()
        or p.resolve() != p
        or sha256(p) != pin["sha256"]
    ):
        raise ValueError(f"Missing, linked or stale face evidence: {rel}")
    return p


def _image(root, pin, mask=False):
    p = _file(root, pin)
    payload = p.read_bytes()
    if hashlib.sha256(payload).hexdigest() != pin["sha256"]:
        raise ValueError("Face image changed during replay")
    with Image.open(io.BytesIO(payload)) as im:
        if (
            im.format != "PNG"
            or getattr(im, "n_frames", 1) != 1
            or im.width * im.height > 12_000_000
        ):
            raise ValueError("Expected a single registered PNG up to 12 megapixels")
        if mask:
            if im.mode not in ("I;16", "I"):
                raise ValueError("Expected a 16 bit part mask")
            a = np.asarray(im, dtype=np.uint16)
            if np.any(a >= 1 << len(PARTS)):
                raise ValueError("Unknown face part")
            return a
        return np.asarray(im.convert("RGB"))


def unpack(mask):
    return {n: (mask & (1 << i)) != 0 for i, n in enumerate(PARTS)}


def pack(parts):
    if set(parts) != set(PARTS):
        raise ValueError("Missing or extra face part")
    bits = np.zeros(parts["head"].shape, np.uint16)
    for i, n in enumerate(PARTS):
        if parts[n].shape != bits.shape:
            raise ValueError("Masks have different dimensions")
        bits |= parts[n].astype(bool).astype(np.uint16) << i
    return bits


def _hash(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


def _check_masks(m):
    for part in PARTS:
        if np.any(m[part] & ~m["head"]):
            raise ValueError(f"Part outside head: {part}")
    if np.any(m["texture"] & ~m["hair"]) or np.any(m["jaw"] & ~m["face"]):
        raise ValueError("Unregistered jaw or hair edge")
    for side in "lr":
        if np.any(m["i" + side] & ~m["x" + side]):
            raise ValueError("Iris outside eye")


def check_camera(direction, cam, scale):
    values = [
        cam[k] for k in ("yaw", "pitch", "roll", "x", "y", "pixels_per_mm", "samples_per_pixel")
    ]
    if not all(type(v) in (int, float) and math.isfinite(v) for v in values):
        raise ValueError("Invalid camera")
    yaw, pitch, roll, _, _, ppm, sampling = values
    if (
        abs((yaw - ANGLES.index(direction) * 45 + 180) % 360 - 180) >= 22.5
        or abs(pitch) > 35
        or abs(roll) > 30
        or ppm <= 0
    ):
        raise ValueError(f"Wrong camera for {direction}")
    if scale is None:
        scale = ppm
    if abs(ppm - scale) > 1e-6:
        raise ValueError("Face magnification changed")
    if not 1 <= sampling <= 8:
        raise ValueError("Invalid face sampling")
    return scale, sampling


def _masks(root, row, used, legacy):
    images = [_image(root, row[k]) for k in ("reference", "capture")]
    planes = [_image(root, row[k], True) for k in ("reference_parts", "capture_parts")]
    if len({a.shape[:2] for a in images + planes}) != 1:
        raise ValueError("Mismatched face image and mask frame")
    # Exact pixels within a direction are legitimate only after independent replay.
    hashes = {_hash(img) for img in images}
    if used & hashes or (legacy and len(hashes) != 2):
        raise ValueError("Reused face image or substituted artwork")
    used.update(hashes)
    if (
        row["reference_parts"]["image_sha256"] != row["reference"]["sha256"]
        or row["capture_parts"]["image_sha256"] != row["capture"]["sha256"]
    ):
        raise ValueError("Unbound face masks")
    refs, pred = map(unpack, planes)
    _check_masks(refs)
    _check_masks(pred)
    return refs, pred, planes


def _hidden(row):
    if row["origin"] not in ("original", "approved_design", "generated_draft"):
        raise ValueError("Unknown face reference origin")
    hidden = row.get("hidden", {})
    if (
        not isinstance(hidden, dict)
        or set(hidden) - set(PARTS)
        or any(not isinstance(x, str) or not x.strip() for x in hidden.values())
    ):
        raise ValueError("Invalid face occlusion declaration")
    return hidden.keys()


def _mandatory(direction, hidden, legacy):
    mandatory = {"head", "hair", "texture"}
    if direction == "front":
        mandatory.update(set(PARTS) - {"el", "er"})
        if not legacy:
            # Only a host-registered occlusion with no coverage on either side
            # can exempt a completely hidden eye.
            for group in EYES:
                if group <= hidden:
                    mandatory -= group
    if direction in SIDE_VIEWS:
        mandatory.update(("jaw", "face", "lip", "nose"))
    return mandatory


def _needs_visible_eye(direction, visible):
    if direction == "front":
        return not visible.intersection(("xl", "xr"))
    return direction in SIDE_VIEWS and not any(group <= visible for group in EYES)


def reference_coverage(direction, row, bits):
    """Reject incomplete board annotations before allocating a render job."""
    hidden = _hidden(row)
    visible = {name for name in PARTS if bits & BITS[name]}
    missing = (_mandatory(direction, hidden, False) | (set(PARTS) - hidden)) - visible
    findings = [f"{name}.missing" for name in PARTS if name in missing]
    findings.extend(f"{name}.hidden_but_visible" for name in PARTS if name in hidden & visible)
    if _needs_visible_eye(direction, visible):
        findings.append("visible_eye")
    if row["origin"] == "generated_draft" or row.get("reviewed") is not True:
        findings.append("unreviewed")
    if findings:
        raise ValueError(f"{direction}: incomplete face reference coverage: {', '.join(findings)}")


def _score_view(direction, row, refs, pred, sampling, legacy, failures, scores=None):
    hidden = _hidden(row)
    if row["origin"] == "generated_draft" or row.get("reviewed") is not True:
        failures.append(direction + ".unreviewed")
    mandatory = _mandatory(direction, hidden, legacy)
    if direction in SIDE_VIEWS or (direction == "front" and not legacy):
        visible = {name for group in EYES for name in group if refs[name].any()}
        if _needs_visible_eye(direction, visible):
            failures.append(direction + ".visible_eye")
    rows = {}
    for name in PARTS:
        metric = (
            scores[name]
            if scores is not None
            else compare(refs[name], pred[name], line=name in LINES, scale=sampling)
        )
        if metric is None:
            if name in mandatory or name not in hidden:
                failures.append(direction + "." + name + ".missing")
        elif not metric["passed"] or name in hidden:
            failures.append(direction + "." + name)
        rows[name] = metric
    return rows


def evaluate(
    path,
    *,
    source=None,
    artwork=None,
    actor=None,
    panels=None,
    captures=None,
    review_art=None,
    native=None,
    full_diagnostics=False,
):
    """Consume per-view references and fresh captures, all bound to a single source."""
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("Linked face manifest")
    from . import face_replay

    manifest = sha256(path)
    raw = read_json(path)
    legacy = raw["version"] == LEGACY_VERSION
    if legacy and native is not None:
        raise ValueError("Metal verification requires version 2 face evidence")
    if not legacy and raw["version"] != VERSION:
        raise ValueError("Unsupported face evidence")
    if source is None:
        source = _file(path.parent, raw["source"])
    elif raw["source"]["sha256"] != sha256(source):
        raise ValueError("Face evidence belongs to another model")
    if artwork is not None and raw.get("artwork_sha256") != artwork:
        raise ValueError("Face evidence belongs to another artwork lock")
    if actor is not None and raw.get("actor") != actor:
        raise ValueError("Face evidence belongs to another actor")
    revision = raw["source"]["sha256"]
    views = raw["views"]
    if not isinstance(views, dict) or set(views) - set(ANGLES):
        raise ValueError("Unknown face direction")
    for direction, row in views.items():
        if row["source_sha256"] != revision:
            raise ValueError("Mixed face revisions")
        if panels is not None and row["panel_sha256"] != panels[direction]:
            raise ValueError("Wrong direction or reference panel")
        if legacy and row["capture_camera_sha256"] != fingerprint(row["camera"]):
            raise ValueError("Face camera changed")
    registration = projection = None
    rejection = None
    if not legacy:
        if panels is not None and captures is None:
            raise ValueError("Missing independently measured face captures")
        registration, projection, rejection = face_replay.verify(
            path.parent,
            raw,
            captures=captures,
            review_art=review_art,
            native=native,
            full_diagnostics=full_diagnostics,
        )
    diagnostic = legacy or projection == "study" or rejection is not None
    failures = [] if rejection is None else rejection["missing_parts"]
    results = {}
    used = set()
    scale = None
    for direction in ANGLES if rejection is None else ():
        if direction not in views:
            failures.append(direction + ".missing")
            continue
        row = views[direction]
        scale, sampling = check_camera(direction, row["camera"], scale)
        refs, pred, planes = _masks(path.parent, row, used, legacy)
        scores = native.scores(*planes, sampling) if native is not None else None
        results[direction] = _score_view(
            direction, row, refs, pred, sampling, legacy, failures, scores
        )
    if legacy or projection == "study":
        failures.append(
            "legacy face evidence lacks verified render passes"
            if legacy
            else "study projection is diagnostic only"
        )
    if sha256(path) != manifest:
        raise ValueError("Face manifest changed during replay")
    if sha256(source) != revision:
        raise ValueError("Source changed during edge measurement")
    return dict(
        version=raw["version"],
        diagnostic_only=diagnostic,
        provenance_verified=not legacy and rejection is None,
        **({"preflight_rejection": rejection} if rejection is not None else {}),
        registration_sha256=registration,
        source_sha256=revision,
        manifest_sha256=manifest,
        views=results,
        threshold=TARGET,
        tolerance_px=RADIUS,
        failures=failures,
        passed=not diagnostic and not failures,
        art_approved=False,
    )


def required(path, **bindings):
    if not path.is_file():
        return dict(passed=False, failures=["missing face-to-face evidence"], threshold=TARGET)
    return evaluate(path, **bindings)


def command(args):
    try:
        if getattr(args, "metal_check", None) is not None:
            from .face_native import batch

            report = batch([args.manifest, *args.metal_check])
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["passed"] else 1
        review = getattr(args, "review", None)
        if review is not None and (review.suffix.lower() != ".html" or review.exists()):
            raise ValueError("Use a fresh .html path for face review")
        if args.capture:
            from .face_replay import capture

            print(json.dumps(dict(manifest=str(capture(args.manifest)), verified=False)))
            return 0
        report = evaluate(args.manifest, full_diagnostics=review is not None)
        if review is not None:
            from .face_review import write_review

            write_review(args.manifest, report, review)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RuntimeError,
    ) as exc:
        print(f"face-to-face: {exc}", file=sys.stderr)
        return 2


def register(commands):
    p = commands.add_parser(
        "face-to-face", help="Replay all eight views and every visible face edge at 95%%"
    )
    p.add_argument("manifest", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--metal-check",
        nargs="*",
        type=Path,
        metavar="MORE_MANIFEST",
        help="Replay Cycles CPU with C++ and Metal coverage and boundary checks",
    )
    mode.add_argument("--review", type=Path, help="Save an interactive eight-view .html inspection")
    mode.add_argument(
        "--capture", action="store_true", help="Generate fresh passes from registration.json"
    )
    p.set_defaults(func=command)


def board_report(state, source, *, measured=None):
    from .board import TurnaroundBoard

    board = state.board
    if (
        not isinstance(board, TurnaroundBoard)
        or not board.cast
        or board.character_style in ("photoreal", "non-humanoid")
    ):
        return None
    images = {p.id: p.image.sha256 for p in board.panels}
    folder = source.with_name(source.name + ".fit") / "faces"
    actors = {}
    for actor, sheets in board.cast.items():
        panels = {k: images[getattr(sheets, k)] for k in ANGLES}
        captures = None
        if measured is not None:
            captures = {d: measured[getattr(sheets, d)] for d in ANGLES}
        actors[actor] = required(
            folder / actor / "face-edges.json",
            source=source,
            artwork=state.digest,
            actor=actor,
            panels=panels,
            captures=captures,
        )
    return dict(threshold=TARGET, actors=actors, passed=all(v["passed"] for v in actors.values()))


def review_blockers(root, source, artwork, *, oblique=None):
    review_art = {"front": artwork}
    if oblique is not None:
        review_art["front_left"] = oblique
    evidence = required(
        root / "face-edges.json", source=source, artwork=artwork, review_art=review_art
    )
    if evidence["passed"]:
        return []
    return [f"face-to-face: {f}" for f in evidence["failures"] or ["unverified"]]
