"""Propose a separate lock from a fixed neutral head. No writes to the source lock."""

import json

import numpy as np

from astrally.movie.project import read_json, sha256

from .head_check import VIEWS, anchors, conflicts, load_pack
from .head_fit import Model, edge, targets
from .head_template import project


def estimate(name, source, model, reference):
    """Robust registration from whole contours, ear centroids and facial landmarks."""
    low, high = VIEWS[name]
    guides = targets(reference)
    base = np.array([source.cx, source.cy, source.px_m, source.yaw, 0.0, 0.0])
    names = ["cx", "cy", "px_m", "yaw", "pitch", "roll"]
    step = np.array([1, 1, 10, 0.2, 0.2, 0.2])
    limits = np.array([65, 45, 0.085 * source.px_m, 12, 9, 7])

    def camera(z):
        return source.model_copy(update=dict(zip(names, z.tolist(), strict=True)))

    z = base.copy()
    for _ in range(14):
        cam = camera(z)
        p, idx, actual, _ = model.capture(cam, model.base, reference.shape)
        samples = []
        for code, (labels, coords) in guides.items():
            if code == 5:
                continue
            y, x = np.where(edge(actual == code))
            if not len(x):
                continue
            y, x = y[::6], x[::6]
            if code in (3, 4):
                # Centroids remain informative even when two ears barely overlap.
                delta = coords[1:].mean(0) - np.stack((x, y), 1).mean(0)
                samples.append((idx[y, x], np.tile(delta, (len(x), 1)), 1.5))
            else:
                delta = coords[labels[y, x]] - np.stack((x, y), 1)
                samples.append((idx[y, x], delta, 1.0))
        for part, xy in cam.features.items():
            i = anchors(name, part, model.anchors)
            samples.append((i, np.array(xy) - p[i, :2], 4.0))
        ids = np.concatenate([i for i, _, _ in samples])
        error = np.concatenate([d for _, d, _ in samples])
        weights = np.concatenate([np.full(len(i), w) for i, _, w in samples])
        weights = np.repeat(weights / np.sqrt(1 + (np.linalg.norm(error, axis=1) / 24) ** 2), 2)
        jac = np.stack(
            [
                (project(model.base[ids], camera(z + h))[:, :2] - p[ids, :2]).ravel()
                for h in np.diag(step)
            ],
            axis=1,
        )
        reg = step / limits * 48
        move = np.linalg.lstsq(
            np.vstack([jac * weights[:, None], np.diag(reg)]),
            np.r_[error.ravel() * weights, (base - z) / step * reg],
            rcond=None,
        )[0]
        z = np.clip(z + step * move, base - limits, base + limits)
        z[3] = np.clip(z[3], low, high)
    return camera(z)


def propose(path, pin, output, kind="studio"):
    from .workflow import preflight

    path = path.resolve(strict=True)
    if output.parent.resolve() != path.parent:
        raise ValueError("Place the new proposal next to the source lock")
    pack, labels = load_pack(path, pin)
    live = preflight(path.parent, pack.humanoit)
    if not (
        live["connected"]
        and live["preflight"]["result"]["ok"]
        and live["fit_proof"]["result"]["ok"]
    ):
        raise ValueError("Failed live face preflight")
    model = Model(kind)
    data = read_json(path)
    for name, cam in pack.views.items():
        if name != "front":
            proposed = estimate(name, cam, model, labels[name])
            for k in ("yaw", "cx", "cy", "px_m", "pitch", "roll"):
                data["views"][name][k] = getattr(proposed, k)
    if sha256(path) != pin:
        raise ValueError("Changed calibration source")
    with output.open("x") as f:
        json.dump(data, f, indent=2)
    digest = sha256(output)
    pack, _ = load_pack(output, digest)
    return dict(
        parent=pin,
        pin=digest,
        preflight=live,
        template=kind,
        diagnosis=conflicts(pack, model.anchors),
        certified=False,
    )
