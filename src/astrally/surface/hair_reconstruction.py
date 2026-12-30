"""Registered orthographic hair masks -> swept locks and measured reprojections."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .groom_ir import _check


@dataclass
class Observation:
    view: str
    lock: str
    holdout: bool
    axis: np.ndarray
    origin: np.ndarray
    scale: float
    mask: np.ndarray
    digest: str
    weight: float = 1.0


def _mask(cv, path, mode, threshold):
    data = path.read_bytes()
    image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_UNCHANGED) if data else None
    _check(image is not None and image.dtype == np.uint8, f"expected 8-bit image: {path}")
    _check(mode in ("white", "dark", "alpha"), "expected white, dark or alpha")
    _check(type(threshold) is int and 0 <= threshold <= 255, "invalid threshold")
    if mode == "alpha":
        _check(image.ndim == 3 and image.shape[2] == 4, "missing alpha channel")
        gray = image[:, :, 3]
    else:
        gray = image if image.ndim == 2 else cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    mask = gray <= threshold if mode == "dark" else gray > threshold
    _check(mask.any() and not mask.all(), f"empty or solid mask: {path}")
    return mask, hashlib.sha256(data).hexdigest()


def _name(value):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value), "invalid ID")
    return value


def observations(cv, spec, folder, resolve=None):
    _check(
        isinstance(spec, dict) and spec["version"] == "astrally.hair-views/1", "invalid hair views"
    )
    seen = set()
    for view in spec["views"]:
        name = _name(view["id"])
        _check(name not in seen, "duplicate view ID")
        seen.add(name)
        angle = np.deg2rad(float(view["yaw_deg"]))
        origin = np.asarray(view["origin_px"], float)
        scale = float(view["px_per_m"])
        holdout = view.get("holdout", False)
        _check(
            type(holdout) is bool
            and origin.shape == (2,)
            and np.isfinite(origin).all()
            and np.isfinite(angle)
            and 0 < scale < 1e9,
            "invalid camera",
        )
        axis = np.array([np.cos(angle), -np.sin(angle)])
        locks = view["locks"]
        _check(isinstance(locks, dict) and locks, "missing locks")
        for lock, item in locks.items():
            _name(lock)
            _check(isinstance(item, dict), "expected lock image record")
            mask, digest = _mask(
                cv,
                resolve(item["image"]) if resolve else folder / item["image"],
                item.get("mode", "white"),
                item.get("threshold", 127),
            )
            weight = item.get("weight", 1)
            _check(type(weight) in (int, float) and 0 < weight <= 1, "invalid view confidence")
            yield Observation(name, lock, holdout, axis, origin, scale, mask, digest, weight)
    _check(seen, "missing views")


def _intervals(obs):
    rows = np.flatnonzero(obs.mask.any(axis=1))
    _check(len(rows) >= 4 and np.all(np.diff(rows) == 1), f"{obs.lock}: need contiguous rows")
    left = obs.mask.argmax(axis=1)[rows]
    right = obs.mask.shape[1] - 1 - obs.mask[:, ::-1].argmax(axis=1)[rows]
    _check(
        np.all(obs.mask[rows].sum(axis=1) == right - left + 1), f"{obs.lock}: split horizontal span"
    )
    return (
        (rows - obs.origin[1]) / obs.scale,
        ((left + right) / 2 - obs.origin[0]) / obs.scale,
        (right - left + 1) / (2 * obs.scale),
    )


def fit_lock(views, points):
    from scipy.optimize import nnls

    axes = np.array([o.axis for o in views])
    _check(
        len(views) >= 2 and np.linalg.cond(axes**2) < 30,
        "need independent fit views per lock, preferably front and profile",
    )
    intervals = [_intervals(o) for o in views]
    top = max(t[0] for t, _, _ in intervals)
    bottom = min(t[-1] for t, _, _ in intervals)
    _check(bottom > top, "no common vertical span")
    down = np.linspace(top, bottom, points)
    centers = np.stack([np.interp(down, t, c) for t, c, _ in intervals])
    widths = np.stack([np.interp(down, t, w) for t, _, w in intervals])
    weights = np.sqrt([o.weight for o in views])
    xz = np.linalg.lstsq(axes * weights[:, None], centers * weights[:, None], rcond=None)[0].T
    # The squared support radius of an axis-aligned ellipse is linear in rx², rz².
    radii = np.sqrt([nnls(axes**2 * weights[:, None], row**2 * weights)[0] for row in widths.T])
    _check((radii > 0).all(), "inconsistent widths, check registration")

    return np.column_stack([xz[:, 0], -down, xz[:, 1]]), radii


def smooth_sections(rows, limit):
    """Minimise bending with fixed end sections and bounded displacement (mm)."""
    y, raw = rows[:, 1], rows[:, [0, 2, 3, 4]]
    # A straight line gives zero residual even at unevenly spaced stations.
    t = (y[1:-1] - y[:-2]) / (y[2:] - y[:-2])
    d = np.zeros((len(t), len(y)))
    i = np.arange(len(t))
    d[i, i], d[i, i + 1], d[i, i + 2] = 1 - t, -1, t
    h = d.T @ d
    # Half the budget each for the centre and radii, in Euclidean norm.
    bound = limit / (2 * np.sqrt(2))
    lo, hi = raw - bound, raw + bound
    lo[:, 2:] = np.maximum(lo[:, 2:], np.minimum(raw[:, 2:], 0.01))
    a = raw.copy()
    step = 1 / np.abs(h).sum(axis=1).max()
    for _ in range(128):
        a[1:-1] = np.clip(a - step * (h @ a), lo, hi)[1:-1]
    return np.column_stack((a[:, 0], y, a[:, 1])) / 1000, a[:, 2:] / 1000


def simplify(guide, radii, tolerance, rings=None):
    """Split at the worst ring until all omitted sections meet the mm budget."""
    if not tolerance:
        return np.arange(len(guide))
    keep = [0, len(guide) - 1]
    pending = [tuple(keep)]
    data = np.column_stack((guide[:, ::2], radii))
    while pending:
        a, b = pending.pop()
        if b <= a + 1:
            continue
        t = (guide[a + 1 : b, 1] - guide[a, 1]) / (guide[b, 1] - guide[a, 1])
        delta = data[a + 1 : b] - (data[a] + t[:, None] * (data[b] - data[a]))
        # Bound displacement at every angle, including between sampled vertices.
        error = np.linalg.norm(delta[:, :2], axis=1) + np.abs(delta[:, 2:]).max(axis=1)
        if rings is not None:
            predicted = rings[a] + t[:, None, None] * (rings[b] - rings[a])
            detail = np.linalg.norm(rings[a + 1 : b] - predicted, axis=2).max(axis=1)
            error = np.maximum(error, detail)
        j = int(error.argmax())
        if error[j] * 1000 > tolerance:
            k = a + 1 + j
            keep.append(k)
            pending.extend([(a, k), (k, b)])
    return np.array(sorted(keep))


def scalp_sections(obs, points, model):
    """Infer missing front-view Z on a declared spherical shell, in metres."""
    _check(isinstance(model, dict) and np.allclose(obs.axis, [1, 0]), "scalp requires front view")
    center = np.asarray(model["center_mm"], float) / 1000
    radius = float(model["radius_mm"]) / 1000
    offset = float(model.get("offset_mm", 4.5)) / 1000
    depth = float(model["half_depth_mm"]) / 1000
    side = model["side"]
    _check(
        center.shape == (3,)
        and np.isfinite(center).all()
        and side in ("front", "back")
        and 0 < depth < radius < np.inf
        and 0 <= offset < np.inf,
        "invalid scalp parameters",
    )
    rows, centers, widths = _intervals(obs)
    down = np.linspace(rows[0], rows[-1], points)
    x = np.interp(down, rows, centers)
    width = np.interp(down, rows, widths)
    squared = (radius + offset) ** 2 - (x - center[0]) ** 2 - (-down - center[1]) ** 2
    _check((squared > 0).all(), "lock outside scalp shell")
    z = center[2] + (1 if side == "front" else -1) * np.sqrt(squared)
    return np.column_stack([x, -down, z]), np.column_stack([width, np.full(points, depth)])


def row_errors(obs, actual):
    """Signed horizontal correction at each visible image row, in mm."""
    for row in np.flatnonzero((obs.mask | actual).any(axis=1)):
        target = np.flatnonzero(obs.mask[row])
        mesh = np.flatnonzero(actual[row])
        left = right = None
        if target.size and mesh.size:
            left, right = (target[[0, -1]] - mesh[[0, -1]]) * (1000 / obs.scale)
        yield [int(row), float((obs.origin[1] - row) * 1000 / obs.scale), left, right]


def build_sections(args, views, digest, scalp, pins):
    names = sorted({o.lock for o in views})
    _check(isinstance(scalp, dict) and set(scalp) <= set(names), "invalid scalp lock IDs")
    for name in names:
        inputs = [o for o in views if o.lock == name and not o.holdout]
        if name in scalp:
            _check(
                len(inputs) == 1
                and any(o.lock == name and o.holdout and abs(o.axis[1]) > 0.5 for o in views),
                "scalp needs one fit and independent depth check",
            )
        else:
            _check(len(inputs) >= 2, "missing fitting views")
    header = dict(
        inferred_depth=sorted(scalp),
        **({"paint_sha256": pins} if pins else {}),
        version="astrally.hair-stations/1",
        references_sha256=digest,
        images_sha256=[o.digest for o in views],
        columns_mm=["x", "y", "z", "rx", "rz"],
    )
    if args.stations:
        table = json.loads(args.stations.read_bytes())
        _check(
            isinstance(table, dict) and all(table.get(k) == v for k, v in header.items()),
            "changed hair references or station format",
        )
        _check(args.smooth_mm is None, "edit smooth_mm in stations.json when rebuilding")
    else:
        points = 64 if args.points is None else args.points
        _check(4 <= points <= 128, "points must be 4–128")
        table = dict(
            **header,
            smooth_mm=1.1 if args.smooth_mm is None else args.smooth_mm,
            simplify_mm=0,
            locks={},
        )
        for name in names:
            inputs = [o for o in views if o.lock == name and not o.holdout]
            fit = (
                scalp_sections(inputs[0], points, scalp[name])
                if name in scalp
                else fit_lock(inputs, points)
            )
            table["locks"][name] = (np.column_stack(fit) * 1000).tolist()
    if args.simplify_mm is not None:
        table["simplify_mm"] = args.simplify_mm
    for key in ("smooth_mm", "simplify_mm"):
        _check(type(table[key]) in (float, int) and 0 <= table[key] < np.inf, f"invalid {key}")
    locks = table["locks"]
    _check(isinstance(locks, dict) and sorted(locks) == names, "station lock IDs differ")
    fits = {}
    count = None
    for name in names:
        rows = np.asarray(locks[name], float)
        _check(
            rows.ndim == 2
            and rows.shape[1] == 5
            and 4 <= len(rows) <= 128
            and (count is None or len(rows) == count)
            and np.isfinite(rows).all()
            and (np.diff(rows[:, 1]) < 0).all()
            and (rows[:, 3:] > 0).all(),
            f"{name}: invalid stations",
        )
        count = len(rows)
        fits[name] = smooth_sections(rows, table["smooth_mm"])
    return table, fits


def reduce_rings(fits, blocks, layers, tolerance):
    for name, (guide, radii) in fits.items():
        rings = blocks[name][:-2].reshape(-1, 32, 3)
        ids = simplify(guide, radii, tolerance, rings)
        vertices = np.r_[(ids[:, None] * 32 + np.arange(32)).ravel(), -2, -1]
        blocks[name] = blocks[name][vertices]
        layer = layers[name]
        for key in ("linear_rgb", "observed", "wind_x_m"):
            if key in layer:
                layer[key] = np.asarray(layer[key])[vertices].tolist()
        if layer["max_groove_mm"]:
            radial = rings[ids][:, :, ::2] - guide[ids, None, ::2]
            angle = np.arange(32) * (2 * np.pi / 32)
            original = np.column_stack([np.cos(angle), np.sin(angle)]) * radii[ids, None, :]
            layer["max_groove_mm"] = float(np.linalg.norm(radial - original, axis=2).max() * 1000)


def write_mesh(path, blocks):
    count = 32
    base = 1
    with path.open("x") as stream:
        for name, vertices in blocks.items():
            print("o", name, file=stream)
            for vertex in vertices:
                print("v", *map(float, vertex), file=stream)
            end = base + len(vertices) - 2
            for i in range(count):
                j = (i + 1) % count
                print("f", end, base + j, base + i, file=stream)
                print("f", end + 1, end - count + i, end - count + j, file=stream)
                for start in range(base, end - count, count):
                    a, b = start + i, start + j
                    print("f", a, b, b + count, file=stream)
                    print("f", a, b + count, a + count, file=stream)
            base = end + 2


def read_mesh(data):
    vertices, groups = [], {}
    name = None
    for line in data.decode().splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        op, *values = fields
        if op == "o":
            _check(len(values) == 1, "expected one object name")
            name = _name(values[0])
            _check(name not in groups, "duplicate object")
            groups[name] = []
        elif op == "v":
            _check(len(values) == 3, "expected xyz metres")
            vertices.append([float(v) for v in values])
        elif op == "f":
            _check(name and len(values) == 3, "expected named triangles")
            ids = [int(v.split("/")[0]) - 1 for v in values]
            _check(min(ids) >= 0 and max(ids) < len(vertices), "invalid face index")
            groups[name].append(ids)
        else:
            _check(op in ("s", "g", "vt", "vn", "usemtl", "mtllib"), "unsupported OBJ directive")
    xyz = np.asarray(vertices)
    _check(groups and all(groups.values()) and np.isfinite(xyz).all(), "invalid hair mesh")
    return xyz, groups


def topology(xyz, faces):
    edges = Counter((a, b) for f in faces for a, b in zip(f, f[1:] + f[:1], strict=False))
    bad = sum(n != 1 or edges[b, a] != 1 for (a, b), n in edges.items())
    a, b, c = xyz[faces].transpose(1, 0, 2)
    degenerate = np.linalg.norm(np.cross(b - a, c - a), axis=1) <= 1e-16
    # A completely inside-out mesh still has paired edges and the same silhouette.
    origin = a.mean(axis=0)
    volume6 = np.sum((a - origin) * np.cross(b - origin, c - origin))
    return dict(
        bad_directed_edges=bad,
        degenerate_faces=int(degenerate.sum()),
        nonpositive_volume=bool(volume6 <= 0),
    )


def project(cv, xyz, faces, obs):
    p = np.column_stack([xyz[:, ::2] @ obs.axis, -xyz[:, 1]]) * obs.scale + obs.origin
    _check(np.max(abs(p)) < 1e7, "projection outside supported range")
    h, w = obs.mask.shape
    vertices = p[np.unique(faces)]
    clipped = bool(((vertices < -0.5) | (vertices > [w - 0.5, h - 0.5])).any())
    mask = np.zeros((h, w), np.uint8)
    for tri in np.rint(p[faces] * 256).astype(np.int32):
        cv.fillConvexPoly(mask, tri, 1, shift=8)
    return mask.astype(bool), clipped


def measure(cv, target, actual):
    def boundary(mask):
        interior = cv.erode(
            mask.astype(np.uint8),
            np.ones((3, 3), np.uint8),
            borderType=cv.BORDER_CONSTANT,
            borderValue=0,
        )
        return mask & (interior == 0)

    def distances(a, b):
        return cv.distanceTransform((~b).astype(np.uint8), cv.DIST_L2, cv.DIST_MASK_PRECISE)[a]

    iou = float((target & actual).sum() / (target | actual).sum())
    if not actual.any():
        return dict(iou=iou, boundary_f1=0.0, p95_px=None)
    a, b = boundary(target), boundary(actual)
    forward, backward = distances(a, b), distances(b, a)
    recall, precision = (forward <= 2).mean(), (backward <= 2).mean()
    f1 = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
    return dict(
        iou=iou,
        boundary_f1=float(f1),
        p95_px=float(max(np.percentile(d, 95) for d in (forward, backward))),
    )


def check(cv, mesh, views, out):
    xyz, groups = read_mesh(mesh)
    _check(set(groups) == {o.lock for o in views}, "mesh objects differ from reference lock IDs")
    geometry = {k: topology(xyz, f) for k, f in groups.items()}
    rows = []
    for index, obs in enumerate(views):
        mask, clipped = project(cv, xyz, groups[obs.lock], obs)
        metrics = measure(cv, obs.mask, mask)
        p95 = metrics["p95_px"]
        metrics["p95_mm"] = None if p95 is None else p95 * 1000 / obs.scale
        overlay = np.zeros((*mask.shape, 3), np.uint8)
        overlay[mask & obs.mask] = (205, 205, 205)
        overlay[mask & ~obs.mask] = (40, 60, 255)
        overlay[obs.mask & ~mask] = (255, 180, 20)
        file = f"{index:04d}-{obs.view}-{obs.lock}.png"
        errors = file[:-4] + ".json"
        (out / errors).write_text(
            json.dumps(
                dict(
                    columns=["row_px", "y_mm", "left_mm", "right_mm"],
                    rows=list(row_errors(obs, mask)),
                ),
                allow_nan=False,
            )
            + "\n"
        )
        _check(cv.imwrite(str(out / file), overlay), "cannot save overlay")
        passed = not clipped and metrics["iou"] >= 0.95 and metrics["boundary_f1"] >= 0.95
        rows.append(
            dict(
                view=obs.view,
                lock=obs.lock,
                holdout=obs.holdout,
                overlay=file,
                errors=errors,
                image_sha256=obs.digest,
                clipped=clipped,
                passed=passed,
                **metrics,
            )
        )
    return dict(
        geometry=geometry,
        triangles={k: len(f) for k, f in groups.items()},
        measurements=rows,
        passed=all(r["passed"] for r in rows)
        and not any(any(g.values()) for g in geometry.values()),
    )


def run(args, resolve=None):
    from astrally.direct.shot import Asset
    from astrally.production.portrait_guard import master_evidence

    from .hair_fields import load_maps, shape_locks

    try:
        import cv2 as cv

        if args.groom_op == "reconstruct":
            import scipy.optimize  # noqa: F401
    except ImportError as exc:
        raise ValueError("install astrally[head-fit] for hair reconstruction") from exc
    source = args.references.read_bytes()
    try:
        spec = json.loads(source)

        _check(isinstance(spec, dict), "expected views object")
        master = spec.get("character_master")
        if master is not None:
            asset = Asset.model_validate(master)
            if resolve:
                resolve(asset.file)
            art = master_evidence(asset, args.references.parent)
        else:
            _check(
                spec.get("diagnostic") is True,
                "Missing character_master. Review front and three-quarter artwork first.",
            )
            art = dict(status="diagnostic_only", art_approved=False)
        views = list(observations(cv, spec, args.references.parent, resolve))
        maps, pins = load_maps(cv, spec, resolve or (lambda name: args.references.parent / name))
        extra = {"paint_sha256": pins} if pins else {}
        digest = hashlib.sha256(source).hexdigest()
        if getattr(args, "baseline", None):
            prior = json.loads(args.baseline.read_bytes())
            _check(
                isinstance(prior, dict)
                and prior["version"] == "astrally.hair-check/1"
                and prior["references_sha256"] == digest
                and prior.get("paint_sha256", {}) == pins
                and [(r["view"], r["lock"], r["image_sha256"]) for r in prior["measurements"]]
                == [(o.view, o.lock, o.digest) for o in views],
                "changed hair references",
            )
        out = args.out
        if args.groom_op == "reconstruct":
            table, fits = build_sections(args, views, digest, spec.get("scalp", {}), pins)
            blocks, layers = shape_locks(fits, maps, spec)
            reduce_rings(fits, blocks, layers, table["simplify_mm"])
            out.mkdir(parents=True, exist_ok=False)
            path = out / "hair.obj"
            if master is not None and master_evidence(asset, args.references.parent) != art:
                raise ValueError("Character artwork changed during hair generation")
            write_mesh(path, blocks)
            if maps or "wind" in spec:
                attributes = dict(
                    version="astrally.hair-fields/1",
                    locks=layers,
                    mesh_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    wind=spec.get("wind"),
                )
                (out / "fields.json").write_text(json.dumps(attributes, allow_nan=False) + "\n")
            (out / "stations.json").write_text(json.dumps(table, indent=2, allow_nan=False) + "\n")
            guides = dict(
                version="astrally.groom-styles/1",
                units="metres",
                axes="right-up-toward",
                lock_ids=list(fits),
                positions_m=[g.tolist() for g, r in fits.values()],
                radii_xz_m=[r.tolist() for g, r in fits.values()],
            )
            (out / "guides.json").write_text(json.dumps(guides, indent=2) + "\n")
        else:
            path = args.mesh
            out.mkdir(parents=True, exist_ok=False)
        mesh = path.read_bytes()
        report = dict(
            version="astrally.hair-check/1",
            art_guard=art,
            references_sha256=digest,
            mesh_sha256=hashlib.sha256(mesh).hexdigest(),
            **extra,
            **check(cv, mesh, views, out),
        )
    except (cv.error, np.linalg.LinAlgError, OverflowError) as exc:
        raise ValueError(f"invalid hair input: {exc}") from exc
    (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report
