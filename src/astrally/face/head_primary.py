"""Coarse-to-fine deformation of a shared mesh from the two master cameras."""

import json

import numpy as np

from .head_check import anchors, measure
from .head_template import frame

MASTERS = ("front", "oblique")


def read_steps(path):
    with np.load(path, allow_pickle=False) as z:
        return [
            (float(z["spacing"][i]), z[f"keys{i}"], z[f"move{i}"]) for i in range(len(z["spacing"]))
        ]


def save_steps(path, steps):
    cols = {}
    for i, (_, keys, move) in enumerate(steps):
        cols[f"keys{i}"] = keys
        cols[f"move{i}"] = move
    np.savez_compressed(path, spacing=[s[0] for s in steps], **cols)


def tuck(v, owner, *, final=False):
    """Route the rim behind each ear using its depth/height envelope."""
    from scipy.spatial import ConvexHull

    v = v.copy()
    for code, sign in [(3, -1), (4, 1)]:
        pinna = v[owner == code, 1:]
        centre = np.array([-12.0, 17.0])
        hull = ConvexHull(pinna)
        region = (
            (owner == 2)
            & (v[:, 0] * sign > 30)
            & (abs(v[:, 1] + 12) < 59)
            & (abs(v[:, 2] - 17) < 62)
        )
        ii = np.flatnonzero(region)
        xy = v[ii, 1:] - centre
        distance = np.maximum(0.1, np.linalg.norm(xy, axis=1))
        normal = hull.equations[:, :2]
        limit = -hull.equations[:, 2] - normal @ centre + 2.1
        # Radial support radius of the padded convex envelope.
        radius = distance / np.maximum(0.01, np.max(xy @ (normal / limit[:, None]).T, axis=1))
        shift = 1.6 * np.logaddexp(0, (radius - distance) / 1.6)
        if final:
            # A long quad on the underside can cross the curved envelope
            # even with four clear corners. Pad the inner return locally.
            inside = np.clip((70 - abs(v[ii, 0])) / 8, 0, 1)
            shift += (
                inside
                * 5
                * np.exp(-0.5 * ((distance - radius) / 5) ** 2)
                * np.clip((xy[:, 1] + 4) / 16, 0, 1)
            )
        v[ii, 1:] += xy * (shift / distance)[:, None]
    return v


def apply(v, owner, steps):
    from scipy.ndimage import map_coordinates

    for scale, keys, move in steps:
        if (
            not 1.5 <= scale <= 60
            or not np.isfinite(move).all()
            or np.max(abs(move)) > scale * 0.45 + 1e-5
        ):
            raise ValueError("Invalid deformation")
        step = np.zeros_like(v)
        for channel in (0, 1):
            active = keys[:, 3] == channel
            if not active.any():
                continue
            ix = keys[active, :3]
            lo, hi = ix.min(0), ix.max(0)
            if np.max(hi - lo) > 400:
                raise ValueError("Invalid control grid")
            mask = (owner == 2) == bool(channel)
            coords = v[mask] / scale - lo
            good = ((coords >= -2) & (coords < hi - lo + 2)).all(axis=1)
            rows = np.flatnonzero(mask)[good]
            values = np.zeros(hi - lo + 5, "f")
            for axis in range(3):
                values[tuple((ix - lo + 2).T)] = move[active, axis]
                step[rows, axis] = map_coordinates(
                    values, (coords[good] + 2).T, order=3, prefilter=False, mode="constant"
                )
        v = v + step
    return v


def edges(actual, z, ids):
    for axis in (0, 1):
        a, b = [np.roll(x, -1, axis) for x in (actual, z)]
        ok = actual != a
        if axis == 1:
            ok[:, -1] = False
        else:
            ok[-1, :] = False
        y, x = np.where(ok)
        flip = z[y, x] < b[y, x]
        yy = y + flip * (axis == 0)
        xx = x + flip * (axis == 1)
        dy = (1 - 2 * flip.astype(int)) * (axis == 0)
        dx = (1 - 2 * flip.astype(int)) * (axis == 1)
        yield yy, xx, dy, dx, ids[yy, xx]


def targets(labels):
    import cv2

    out = {}
    for k in (0, 1, 2, 3, 4, 5, 6):
        m = (labels == k).astype("uint8")
        if not m.any():
            continue
        a = cv2.distanceTransform(1 - m, cv2.DIST_L2, 5)
        b = cv2.distanceTransform(m, cv2.DIST_L2, 5)
        out[k] = a - b
    return out


def constraints(m, cam, name, cap, ref, fields, scale):
    import cv2

    proj, ids, actual, z = cap
    axes = frame(cam.yaw, cam.pitch, cam.roll)[:2] * cam.px_m / 1000
    grads = {}
    for code in np.unique(actual):
        mask = cv2.GaussianBlur((actual == code).astype("f"), (7, 7), 1.36)
        grads[code] = np.stack(
            (cv2.Sobel(mask, cv2.CV_32F, 1, 0), cv2.Sobel(mask, cv2.CV_32F, 0, 1)), 2
        )
    for y, x, dy, dx, idx in edges(actual, z, ids):
        a, b = actual[y, x], actual[y + dy, x + dx]
        for pair in np.unique(a * 8 + b):
            inside, outside = divmod(int(pair), 8)
            if not inside or inside not in fields or outside not in fields:
                continue
            take = a * 8 + b == pair
            i, j = y[take], x[take]
            p, q = i + dy[take], j + dx[take]
            # Distance to the nearer side of each reference boundary. Signed
            # offsets are positive when this edge ought to move into the part.
            da, db = fields[inside], fields[outside]
            e1 = 0.5 * (da[i, j] + da[p, q])
            e2 = -0.5 * (db[i, j] + db[p, q])
            delta = np.where(abs(e1) < abs(e2), e1, e2)
            # Exterior contour is independent of the class on its inner side.
            if outside == 0:
                delta = e2
            if inside == 6 and outside == 5:
                delta = e2
            if inside == 5 and outside == 6:
                delta = e1
            if 3 in (inside, outside) or 4 in (inside, outside):
                delta = e1 if inside in (3, 4) else e2
            g = grads[inside]
            grad = g[i, j] + g[p, q]
            length = np.maximum(0.1, np.linalg.norm(grad, axis=1))
            normal = grad / length[:, None]
            strength = 1.6 if outside == 0 else 1.0
            if 3 in (inside, outside) or 4 in (inside, outside):
                strength = 2
            if inside == 6 and outside == 0:
                strength = 1.7
            if {inside, outside} == {5, 6}:
                strength = 0.84
            if {inside, outside} == {5, 1}:
                strength = 2.25
            w = strength / np.sqrt(1 + (delta / max(5, scale * 1.8)) ** 2)
            if {inside, outside} == {5, 6}:
                w = strength / np.sqrt(1 + (delta / 24) ** 2)
            if name == "oblique" and inside == 1:
                w *= 1 + 1.3 * np.clip((i - 730) / 42, 0, 1)
            yield idx[take], normal @ axes, delta, w
    for part, xy in cam.features.items():
        idx = anchors(name, part, m.anchors)
        err = np.array(xy) - proj[idx, :2]
        for a in range(2):
            yield idx, np.tile(axes[a], (len(idx), 1)), err[:, a], np.full(len(idx), 13.0)


def lattice(points, channel, scale):
    # Trilinear collocation. A cubic B-spline prolongation smooths the update.
    a = points / scale
    lower = np.floor(a).astype("i")
    offsets = np.indices((2, 2, 2)).reshape(3, -1).T
    pts = lower[:, None, :] + offsets
    weights = np.prod(1 - abs(a[:, None, :] - pts), axis=2)
    enc = np.concatenate(
        [pts, np.broadcast_to(channel[:, None, None], pts.shape[:2] + (1,))], axis=2
    )
    keys, indices = np.unique(enc.reshape(-1, 4), axis=0, return_inverse=True)
    return keys.astype("i"), indices.reshape(-1, 8), weights


def protect(model, v, original, scale):
    # Penalise departures from the broad reference planes across the surface,
    # including the neck under the jaw and areas invisible to the masters.
    idx = np.arange(0, len(v), 29)
    for axis in range(3):
        strength = np.where(model.owner[idx] == 2, 0.14, 0.38)
        if axis == 1:
            strength *= 1.7
        yield (
            idx,
            np.broadcast_to(np.eye(3)[axis], (len(idx), 3)),
            (original - v)[idx, axis],
            strength,
        )
    # Anchor both profiles to the existing assembly. Keep the measured
    # forehead, lips, chin and throat in the same sagittal envelope.
    from types import SimpleNamespace

    for yaw in (-90, 90, 180):
        cam = SimpleNamespace(yaw=yaw, cx=380, cy=400, px_m=2800)
        p, idx, a, z = model.capture(cam, v, (920, 760))
        for y, x, dy, dx, i in edges(a, z, idx):
            outer = a[y + dy, x + dx] == 0
            i = i[outer]
            proj = frame(yaw)[:2] * 2.8
            delta = (original[i] - v[i]) @ proj.T
            for axis in [0, 1]:
                weight = np.where(
                    model.owner[i] == 2,
                    0.42,
                    np.where((original[i, 2] > 87) & (original[i, 2] < 114), 0.34, 1.4),
                )
                yield i, np.tile(proj[axis], (len(i), 1)), delta[:, axis], weight


def solve_step(m, v, data, scale):
    from scipy.sparse import csr_matrix

    ids, dirs, errors, w = [np.concatenate(rows) for rows in zip(*data, strict=True)]
    keys, idx, weights = lattice(v[ids], (m.owner[ids] == 2).astype("i"), scale)
    # Solve in Cartesian coordinates with weakly regularised, shared control points.
    j = (idx[:, :, None] * 3 + np.arange(3)).reshape(-1)
    mat = (weights[:, :, None] * dirs[:, None, :] * w[:, None, None]).reshape(-1)
    system = csr_matrix((mat, j, np.arange(0, len(j) + 1, 24)), shape=(len(ids), 3 * len(keys)))
    right = system.T @ (w * errors)
    # Keep neighbouring control translations coherent, especially in depth.
    from scipy.sparse import vstack

    number = {tuple(k): j for j, k in enumerate(keys.tolist())}
    pairs = []
    for j, (x, y, z, b) in enumerate(keys.tolist()):
        for k in ((x + 1, y, z, b), (x, y + 1, z, b), (x, y, z + 1, b)):
            if k in number:
                pairs.append((j, number[k]))
    if pairs:
        pairs = np.array(pairs)
        coeff = np.array([5.0, 8.0, 5.0]) * np.sqrt(scale / 12)
        pp = (pairs[:, None, :] * 3 + np.arange(3)[None, :, None]).reshape(-1)
        weights = np.tile(np.column_stack((coeff, -coeff)).reshape(-1), len(pairs))
        smooth = csr_matrix(
            (weights, pp, np.arange(0, len(pp) + 1, 2)), shape=(len(pp) // 2, 3 * len(keys))
        )
        system = vstack([system, smooth], format="csr")
    damping = np.tile([2.0, 5.0, 2.0], len(keys)) * (scale * 0.7 + 2.1)
    diag = np.asarray(system.power(2).sum(0)).ravel() + damping
    move = np.zeros_like(right)
    r = right.copy()
    p = r / diag
    norm = np.sum(r * p)
    for _ in range(45):
        if norm < 1e-9:
            break
        h = system.T @ (system @ p) + damping * p
        alpha = norm / np.sum(p * h)
        move += alpha * p
        r -= alpha * h
        d = r / diag
        value = np.sum(r * d)
        p = d + (value / norm) * p
        norm = value
    move = np.clip(move.reshape(-1, 3) * 0.74, -scale * 0.21, scale * 0.21)
    return scale, keys, move.astype("f")


def shoulder(v, owner):
    # Shape the shoulder line separately from the collar opening. Keep the
    # anterior throat and jaw unchanged, with a smooth transition to the bust.
    v = v.copy()
    x, d, y = v.T

    def bell(x, r):
        return np.exp(-0.5 * (x / r) ** 2)

    band = np.clip((y - 108) / 57, 0, 1)
    band = band * band * (3 - 2 * band)
    x += band * np.sign(x) * (5 * bell(abs(x) - 64, 26))
    d += band * (10 * bell(d - 34, 46) + 5 * bell(d + 28, 42))
    y -= band * (10 * bell(abs(x) - 87, 52) * bell(d + 14, 53))
    return v


def optimize(m, v, pack, labels, schedule, steps, out):
    target = {n: targets(labels[n]) for n in MASTERS}
    history = []
    base = v
    v = shoulder(v, m.owner)
    v = tuck(v, m.owner)
    original = v.copy()
    for scale in schedule:
        samples = []
        rows = {}
        for name in MASTERS:
            cam = pack.views[name]
            ref = labels[name]
            cap = m.capture(cam, v, ref.shape)
            rows[name] = measure(name, cam, ref, cap[2], cap[0], m.anchors)
            samples.extend(constraints(m, cam, name, cap, ref, target[name], scale))
        samples.extend(protect(m, v, original, scale))
        score = {
            n: {
                k: round(
                    100
                    * min(item["iou"], 1 - item.get("max_error_mpx", 0) / item.get("span_mpx", 1)),
                    2,
                )
                for k, item in row.items()
            }
            for n, row in rows.items()
        }
        history.append(score)

        step = solve_step(m, v, samples, scale)
        steps.append(step)
        v = restrain(original, apply(v, m.owner, [step]), m.owner)
    v = finish(v, base, m.owner)
    save_steps(out / "lattice.npz", steps)
    (out / "iterations.json").write_text(json.dumps(history, indent=2))
    return v


def restrain(original, v, owner):
    # Saturating influence curbs runaway accumulated offsets near the throat.
    delta = v - original
    zone = np.clip((original[:, 2] - 104) / 19, 0, 1)
    neck = np.where(owner == 2, 0.0, zone)
    # Distribute corrections along the underside rather than allowing a chin spur.
    zone2 = np.clip((original[:, 2] - 70) / 18, 0, 1) * np.clip((original[:, 1] - 25) / 38, 0, 1)
    jaw = (owner != 2) * zone2 * (1 - neck)
    jaw_delta = delta / (1 + (delta / np.array([7.0, 5.0, 6.5])) ** 4) ** 0.25
    amount = (np.abs(delta) / np.array([7.0, 6.0, 6.0])) ** 4
    change = delta / (1 + amount) ** 0.25
    return (v + neck[:, None] * (change - delta) + jaw[:, None] * (jaw_delta - delta)).astype("f")


def schedule(n):
    return np.geomspace(33, 5, n)


def replay(v, owner, path):
    base = v
    v = tuck(shoulder(v, owner), owner)
    original = v.copy()
    for step in read_steps(path):
        v = restrain(original, apply(v, owner, [step]), owner)
    return finish(v, base, owner)


def finish(v, base, owner):
    """Diffuse displacement, not the native detail, on Studio's actual edge graph."""
    from scipy.sparse import csr_matrix

    from .studio_head import template

    _, faces, _, _ = template()
    n, q = faces["Head"]
    a, b = q.ravel(), np.roll(q, -1, axis=1).ravel()
    d = base[:n]
    weights = 1 / np.maximum(np.linalg.norm(d[a] - d[b], axis=1), 0.1)
    graph = csr_matrix((weights, (a, b)), shape=(n, n))
    den = np.maximum(graph.sum(1).A1[:, None], 1e-5)
    initial = v[:n] - d
    move = initial.copy()
    for _ in range(96):
        move += 0.47 * ((graph @ move) / den - move)
    x, _, y = d.T
    focus = 1 - np.clip((abs(x) - 42) / 17, 0, 1) * np.clip((62 - y) / 14, 0, 1)
    focus *= 1 - 0.7 * np.exp(-0.5 * ((y - 99) / 13) ** 2)
    new = v.copy()
    new[:n] = d + initial + (move - initial) * focus[:, None]
    # Resolve a folded patch around the neck and preserve the native eyelid
    # normals by blending displacement over the affected one-ring neighbourhood.
    for _ in range(4):

        def normal(pts):
            a, b, c, e = pts[q].transpose(1, 0, 2)
            return np.cross(a - c, b - e)

        dot = np.sum(normal(d) * normal(new[:n]), axis=1)
        bad = np.unique(q[dot <= 0])
        if not len(bad):
            break
        from scipy.spatial import cKDTree

        distance = cKDTree(d[bad]).query(d)[0]
        blend = np.exp(-0.5 * (distance / 9) ** 2)
        new[:n] -= blend[:, None] * (new[:n] - d) * 0.63
    # Do not alter the hidden base cap as a side effect of a collar fit.
    t = np.clip((d[:, 2] - 181) / 34, 0, 1)
    new[:n] += (d - new[:n]) * (t * t * (3 - 2 * t))[:, None]
    return attach(tuck(new, owner, final=True), owner, faces["Locks"][0])


def attach(v, owner, count):
    """Connect each guide root to the actual scalp inside the outer volume."""
    from scipy.spatial import cKDTree

    v = v.copy()
    # The Studio locks have 56 stations and 12 vertices per section.
    locks = v[-count:].reshape(-1, 56, 12, 3)
    roots = locks[:, 0].mean(1)
    scalp = v[(owner == 1) & (v[:, 2] < -42)]
    _, idx = cKDTree(scalp).query(roots)
    shift = scalp[idx] - roots
    t = np.linspace(0, 1, 6)
    locks[:, :6] += shift[:, None, None, :] * (1 - t * t * (3 - 2 * t))[None, :, None, None]
    return v
