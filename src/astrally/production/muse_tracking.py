"""PTS-aligned, seeded OpenCV tracking for a single local reference shot."""
from __future__ import annotations

from hashlib import file_digest
from pathlib import Path

from astrally.reference_video.media import local_input, probe, stream_rgb

_FOOTPRINT = 5


def _in_frame(p, gray):
    x, y = p
    h, w = gray.shape
    return _FOOTPRINT <= x < w-_FOOTPRINT and _FOOTPRINT <= y < h-_FOOTPRINT


def _patch(p, gray, cv):
    return cv.getRectSubPix(gray, (_FOOTPRINT*2+1, _FOOTPRINT*2+1), tuple(map(float, p)))


def _follow(previous, current, points, templates, cv, np):
    names = list(points)
    if not names:
        return {}
    inputs = np.float32([points[k] for k in names]).reshape(-1, 1, 2)
    options = dict(winSize=(17, 17), maxLevel=2, minEigThreshold=1e-4)
    forward, fstatus, _ = cv.calcOpticalFlowPyrLK(previous, current, inputs, None, **options)
    if forward is None:
        return {}
    backward, bstatus, _ = cv.calcOpticalFlowPyrLK(current, previous, forward, None, **options)
    if backward is None:
        return {}
    kept = {}
    for i, key in enumerate(names):
        xy = forward[i, 0]
        if (not fstatus[i, 0] or not bstatus[i, 0] or not _in_frame(xy, current)
                or np.linalg.norm(backward[i, 0] - inputs[i, 0]) > .8):
            continue
        patch = _patch(xy, current, cv)
        if patch.std() < 4:
            continue
        correlation = cv.matchTemplate(patch, templates[key], cv.TM_CCOEFF_NORMED)[0, 0]
        if correlation >= .80:
            kept[key] = xy
    return kept


def _seeds(spec, count):
    if spec.get("version") != "astrally.muse-track/1":
        raise ValueError("Unsupported seeded motion manifest")
    anchors = spec["anchors"]
    marks = spec["marks"]
    if len(anchors) != 2 or not marks or len(set(anchors+marks)) != len(anchors+marks):
        raise ValueError("Expected two distinct anchors and disjoint feature markers")
    names = set(anchors + marks)
    cuts = spec["cut_ordinals"]
    if (any(type(cut) is not int or not 0 < cut < count for cut in cuts)
            or sorted(set(cuts)) != cuts):
        raise ValueError("Expected increasing interior cut ordinals")
    keyframes = {}
    for entry in spec["keys"]:
        ordinal = entry["ordinal"]
        if type(ordinal) is not int or not 0 <= ordinal < count or ordinal in keyframes:
            raise ValueError("Invalid or duplicate seed ordinal")
        if entry["points"].keys() - names:
            raise ValueError("Unknown landmark in seed mask")
        keyframes[ordinal] = entry["points"]
    if not keyframes:
        raise ValueError("Missing landmark seeds")
    return anchors, marks, keyframes, set(cuts)


def _reseed(points, templates, keys, gray, cv, np):
    for name, value in keys.items():
        if value is None:  # an explicit occlusion stays missing until reseeded
            points.pop(name, None)
            templates.pop(name, None)
            continue
        pixel = np.asarray(value, dtype=np.float32)
        if pixel.shape != (2,) or not _in_frame(pixel, gray):
            raise ValueError(f"Landmark {name} outside decoded view")
        points[name] = pixel
        templates[name] = _patch(pixel, gray, cv)


def _xy(name, points):
    return None if name not in points else points[name].tolist()


def _digest(video):
    with video.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def track(video: Path, spec):
    """Track approved point identities; never substitute a new feature silently."""
    try:
        import cv2 as cv
        import numpy as np
    except ImportError as exc:
        raise ValueError("Motion tracking requires OpenCV and NumPy") from exc

    source = local_input(video)
    digest = _digest(video)
    if digest != spec.get("source_sha256"):
        raise ValueError("The seeds do not match this video SHA-256")
    metadata, clock = probe(source)
    anchors, marks, seeds, cuts = _seeds(spec, metadata["decoded_frames"])
    previous, points, templates = None, {}, {}
    frames = []
    for ordinal, image in enumerate(stream_rgb(source, metadata["video"]["index"],
                                                range(metadata["decoded_frames"]))):
        if list(image.size) != spec.get("decoded_size"):
            raise ValueError("Seed canvas must match the decoded review image (max edge 960)")
        gray = cv.cvtColor(np.asarray(image), cv.COLOR_RGB2GRAY)
        if ordinal in cuts:
            points, templates = {}, {}
        elif previous is not None:
            points = _follow(previous, gray, points, templates, cv, np)
        _reseed(points, templates, seeds.get(ordinal, {}), gray, cv, np)
        head = [_xy(k, points) for k in anchors]
        if None in head or np.linalg.norm(np.subtract(*head)) <= 1:
            head = None
        frames.append(dict(ordinal=ordinal, pts=str((clock.pts[ordinal]-clock.pts[0])*clock.tick),
                           anchors=head, marks={k: _xy(k, points) for k in marks}))
        previous = gray
    if digest != _digest(video):
        raise ValueError("Source video changed during tracking")
    return dict(version="astrally.muse-observations/1", frames=frames, source_sha256=digest,
                end_pts=str((clock.pts[-1]-clock.pts[0])*clock.tick), cut_ordinals=sorted(cuts))
