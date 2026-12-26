"""Refine occluding edges using the surface normal in the image plane."""

import numpy as np

from astrally.production import opencv_accel

from .head_template import frame


class _MetalField:
    def __init__(self, mask):
        self.mask = mask

    def __getitem__(self, coordinates):
        y, x = coordinates
        return opencv_accel.signed_distances(self.mask, np.asarray(y), np.asarray(x))


def distances(labels, *, backend="cpu", codes=range(1, 6)):
    import cv2

    result = {}
    for code in codes:
        mask = labels == code
        if not mask.any() or mask.all():
            continue
        if backend == "opencv-metal":
            result[code] = _MetalField(mask)
        else:
            outside = cv2.distanceTransform((~mask).astype("uint8"), cv2.DIST_L2, 5)
            inside = cv2.distanceTransform(mask.astype("uint8"), cv2.DIST_L2, 5)
            result[code] = outside - inside
    return result


def contact(model, cam, view, fields):
    """At a depth step use the closer patch, even on an internal silhouette."""
    import cv2

    _, ids, actual, z = view
    axes = frame(cam.yaw, cam.pitch, cam.roll)[:2, model.axes] * cam.px_m / 1000
    mask = np.zeros_like(actual, bool)
    for axis in [0, 1]:
        for shift in [-1, 1]:
            near = np.roll(z, shift, axis)
            boundary = (actual != np.roll(actual, shift, axis)) & (z >= near)
            mask |= boundary
    mask[[0, -1]] = False
    mask[:, [0, -1]] = False
    for code, field in fields.items():
        y, x = np.where(mask & (actual == code))
        if not len(x):
            continue
        binary = (actual == code).astype("f")
        blurred = cv2.GaussianBlur(binary, (9, 9), 1.9)
        dx = cv2.Sobel(blurred, cv2.CV_32F, 1, 0)[y, x]
        dy = cv2.Sobel(blurred, cv2.CV_32F, 0, 1)[y, x]
        length = np.maximum(0.1, np.hypot(dx, dy))
        # Positive distance to the target moves this boundary inwards.
        delta = field[y, x]
        strength = {1: 1.0, 2: 1.4, 3: 2.2, 4: 2.2, 5: 0.72}[code]
        weight = strength / np.sqrt(1 + (delta / 7) ** 2)
        if cam.origin != "inferred":
            weight *= 3.1
        jac = model.weights[ids[y, x]] * (
            (dx / length)[:, None] * axes[0] + (dy / length)[:, None] * axes[1]
        )
        yield jac * weight[:, None], (delta + 0.5) * weight


def refine(model, values, pack, labels, fields):
    """Damped normal step with a bounded trust region around the current mesh."""
    v = model.vertices(values)
    normal = np.diag(1000 / model.limit.astype(float) ** 2)
    rhs = -normal @ values
    from .head_check import anchors

    for name, cam in pack.views.items():
        view = model.capture(cam, v, labels[name].shape)
        # A pitch change moves a landmark in both image axes. Use the full
        # projection derivative to protect the primary images during contour work.
        axes = frame(cam.yaw, cam.pitch, cam.roll)[:2, model.axes] * cam.px_m / 1000
        for part, xy in cam.features.items():
            idx = anchors(name, part, model.anchors)
            residual = np.array(xy) - view[0][idx, :2]
            radius = 0.05 * np.linalg.norm(np.ptp(xy, axis=0))
            distance = np.linalg.norm(residual, axis=1) / radius
            weight = (65 if cam.origin != "inferred" else 8) * np.minimum(1, distance)
            for axis in range(2):
                jac = model.weights[idx] * axes[axis] * weight[:, None]
                normal += jac.T @ jac
                rhs += jac.T @ (residual[:, axis] * weight)
        if model.kind == "studio" and name in ("side", "side_l"):
            # Profile silhouette supplies depth constraints where point tracks
            # are ambiguous. Use the physically visible rim in both profiles.
            idx, delta = profile_edges(labels[name], view[1], name == "side_l")
            jac = model.weights[idx] * axes[0]
            w = 4 / np.sqrt(1 + (delta / 10) ** 2)
            jac = jac * w[:, None]
            normal += jac.T @ jac
            rhs += jac.T @ (delta * w)
        for jac, delta in contact(model, cam, view, fields[name]):
            normal += jac.T @ jac
            rhs += jac.T @ delta
    # Preserve the fitted facial feature locations. Do not change the input
    # annotations or compensate for inconsistent tracks by stretching the lips.

    ids = np.concatenate(list(model.anchors.values()))
    for axis in range(3):
        jac = model.weights[ids] * (model.axes == axis)
        normal += 15000 * (jac.T @ jac)
    # The external contour cannot constrain the depth of the concha.
    # Preserve its relief by penalising local changes of strain across the
    # actual ear vertices. Both ears have the same topology.
    for code in (3, 4):
        selected = np.flatnonzero(model.owner == code)[::59]
        local = model.weights[selected].astype(float)
        centred = local - local.mean(axis=0)
        for axis in range(3):
            jac = centred * (model.axes == axis)
            normal += 105 * (jac.T @ jac)
    # Re-solve on the free controls to prevent clipping from introducing
    # an unintended displacement in the opposite direction.
    normal += np.eye(len(values)) * 1500
    move = np.linalg.solve(normal, rhs)
    for _ in range(3):
        active = ((move > 0) & (values >= model.limit - 0.001)) | (
            (move < 0) & (values <= -model.limit + 0.001)
        )
        if not active.any():
            break
        normal[active, :] = 0
        normal[:, active] = 0
        normal[active, active] = 1
        rhs[active] = 0
        move = np.linalg.solve(normal, rhs)
    return np.clip(values + 0.5 * np.clip(move, -0.7, 0.7), -model.limit, model.limit).astype("f")


def profile_edges(labels, ids, left):
    """Return paired row intersections, ignoring background and cropped edges."""
    if not left:
        labels = labels[:, ::-1]
        ids = ids[:, ::-1]
    row = np.arange(len(labels))
    want = np.argmax(labels > 0, axis=1)
    have = np.argmax(ids >= 0, axis=1)
    valid = (want > 0) & (have > 0) & (labels[row, want] != 6)
    return ids[row[valid], have[valid]], (want[valid] - have[valid]) * (1 if left else -1)
