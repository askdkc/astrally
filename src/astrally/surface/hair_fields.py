"""Project registered linework and video onto locks and evaluate a shared wind field."""

import subprocess

import numpy as np

from .groom_ir import _check


def frame(cv, path, index):
    """Decode in display order, with zero-based indices and no audio."""
    _check(type(index) is int and 0 <= index < 1000000, "invalid frame index")
    _check(path.suffix.lower() in {".mp4", ".mov", ".m4v"}, "expected MP4 or MOV")
    try:
        data = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "mov",
                "-i",
                str(path.resolve()),
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                f"select=eq(n\\,{index})",
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-c:v",
                "png",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
            timeout=90,
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        raise ValueError("hair frame decode failed, check FFmpeg and video") from exc
    image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR) if data else None
    _check(image is not None, "missing hair video frame")
    return image[:, :, ::-1]


def load_maps(cv, spec, source):
    from astrally.movie.project import sha256

    maps, pins = [], {}
    for view in spec.get("paint", []):
        _check(isinstance(view, dict) and ("video" in view or "ink" in view), "invalid paint view")

        def asset(key, item=view):
            path = source(item[key])
            if item[key] not in pins:
                pins[item[key]] = sha256(path)
            return path

        def gray(key):
            im = cv.imdecode(np.frombuffer(asset(key).read_bytes(), np.uint8), cv.IMREAD_GRAYSCALE)
            _check(im is not None, "missing paint mask")
            return im

        visible = gray("visible") > 127
        _check(visible.any(), "empty visible hair mask")
        rgb = frame(cv, asset("video"), view["frame"]) if "video" in view else None
        if "gain_rgb" in view:
            gain = np.asarray(view["gain_rgb"], float)
            _check(
                rgb is not None
                and gain.shape == (3,)
                and np.isfinite(gain).all()
                and (gain > 0).all(),
                "expected three positive video calibration gains",
            )
            rgb = np.clip(rgb * gain, 0, 255)
        ink = 1 - gray("ink") / 255 if "ink" in view else None
        for im in (ink, rgb):
            _check(im is None or im.shape[:2] == visible.shape, "paint mask dimensions differ")
        theta = np.deg2rad(float(view["yaw_deg"]))
        origin = np.asarray(view["origin_px"], float)
        scale = float(view["px_per_m"])
        _check(
            origin.shape == (2,)
            and np.isfinite(origin).all()
            and np.isfinite(theta)
            and 0 < scale < 1e9,
            "invalid paint camera",
        )
        axis = np.array([np.cos(theta), -np.sin(theta)])
        maps.append((axis, origin, scale, visible, rgb, ink))
    return maps, pins


def depth_buffer(uv, depth, faces, size):
    """Orthographic depth at pixel centres, including interiors of intervening faces."""
    h, w = size
    z = np.full(size, -np.inf)
    u, v = np.rint(uv).astype(np.int64).T
    inside = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    np.maximum.at(z, (v[inside], u[inside]), depth[inside])
    if faces is None:
        return z
    # Batch triangles by the number of pixels in their clipped bounding boxes.
    p = uv[faces]
    lo = np.maximum(0, np.ceil(p.min(axis=1))).astype(int)
    hi = np.minimum([w - 1, h - 1], np.floor(p.max(axis=1))).astype(int)
    extent = np.maximum(hi - lo + 1, 0)
    counts = extent.prod(axis=1)
    ends = counts.cumsum()
    for base in range(0, int(ends[-1]), 131072):
        idx = np.arange(base, min(base + 131072, ends[-1]))
        i = ends.searchsorted(idx, side="right")
        dy, dx = np.divmod(idx - ends[i] + counts[i], extent[i, 0])
        x, y = lo[i, 0] + dx, lo[i, 1] + dy
        a, b, c = p[i].transpose(1, 0, 2)
        bx, by = (b - a).T
        cx, cy = (c - a).T
        det = bx * cy - by * cx
        valid = np.abs(det) > 1e-10
        det[~valid] = 1
        rx, ry = x - a[:, 0], y - a[:, 1]
        s, t = (rx * cy - ry * cx) / det, (ry * bx - rx * by) / det
        valid &= (s >= 0) & (t >= 0) & (s + t <= 1)
        d0, d1, d2 = depth[faces[i]].T
        d = d0 + s * (d1 - d0) + t * (d2 - d0)
        np.maximum.at(z, (y[valid], x[valid]), d[valid])
    return z


def project_fields(xyz, normals, maps, faces=None):
    """Front-facing, mask-gated samples with a per-camera depth test across locks."""
    color = np.zeros_like(xyz, dtype=float)
    total = np.zeros(len(xyz))
    darkness = np.zeros(len(xyz))
    for axis, origin, scale, visible, rgb, ink in maps:
        h, w = visible.shape
        uv = np.column_stack((xyz[:, ::2] @ axis, -xyz[:, 1])) * scale + origin
        ray = np.array([-axis[1], 0, axis[0]])
        depth = xyz @ ray
        facing = normals @ ray
        u, v = np.rint(uv).astype(np.int64).T
        ids = np.flatnonzero((u >= 0) & (u < w) & (v >= 0) & (v < h) & (facing > 0))
        z = depth_buffer(uv, depth, faces, visible.shape)
        ids = ids[visible[v[ids], u[ids]] & (depth[ids] >= z[v[ids], u[ids]] - 0.5 / scale)]
        x, y = u[ids], v[ids]
        if ink is not None:
            darkness[ids] = np.maximum(darkness[ids], ink[y, x] * facing[ids])
        if rgb is not None:
            weight = facing[ids] ** 4
            srgb = rgb[y, x] / 255
            linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
            color[ids] += linear * weight[:, None]
            total[ids] += weight
    seen = total > 1e-8
    color[seen] /= total[seen, None]
    return darkness, color, seen


def wind_basis(xyz, motion):
    """Two harmonic coefficients in metres. Coordinates are in the head frame."""
    _check(type(motion["hz"]) in (int, float), "expected numeric wind frequency")
    pin, free, amp, wave, frequency = (
        float(motion[k]) for k in ("pin_y_mm", "free_y_mm", "amplitude_mm", "wavelength_mm", "hz")
    )
    _check(
        np.isfinite([pin, free, amp, wave, frequency]).all()
        and pin > free
        and 0 <= amp <= (pin - free)
        and wave > 0
        and 0 < frequency <= 30,
        "invalid wind",
    )
    x, y, z = xyz.T * 1000
    fall = np.clip((pin - y) / (pin - free), 0, 1)
    strength = amp * 0.001 * fall**2 * (3 - 2 * fall)
    phase = 2 * np.pi * (x * 0.45 + z * 0.25 + y - pin) / wave
    return np.column_stack([strength * np.cos(phase), strength * np.sin(phase)])


def fill_hidden(points, triangles, rgb, observed):
    """Extend colours only through the local mesh, keeping observed samples fixed."""
    from scipy.sparse import csr_matrix
    from scipy.spatial import cKDTree

    _check(observed.any(), "no visible colour samples")
    if observed.all():
        return rgb
    out = rgb.copy()
    nearest = cKDTree(points[observed]).query(points[~observed])[1]
    out[~observed] = rgb[observed][nearest]
    a, b = triangles.ravel(), np.roll(triangles, 1, axis=1).ravel()
    graph = csr_matrix((np.ones(len(a)), (a, b)), shape=(len(points), len(points)))
    graph = graph.maximum(graph.T)
    graph.setdiag(1)
    rows = graph[~observed]
    norm = rows.sum(axis=1).A
    for _ in range(24):
        out[~observed] = (rows @ out) / norm
    return out


def shape_locks(fits, maps, spec):
    blocks, normals, spans = [], [], {}
    angle = np.arange(32) * (2 * np.pi / 32)
    circle = np.column_stack([np.cos(angle), np.sin(angle)])
    faces = []
    start = 0
    for name, (guide, radii) in fits.items():
        rings = np.repeat(guide[:, None, :], 32, axis=1)
        rings[:, :, ::2] += circle * radii[:, None, :]
        n = np.zeros_like(rings)
        n[:, :, ::2] = circle / radii[:, None, :]
        n /= np.linalg.norm(n, axis=2, keepdims=True)
        blocks.append(np.vstack([rings.reshape(-1, 3), guide[[0, -1]]]))
        normals.append(np.vstack([n.reshape(-1, 3), [0, 1, 0], [0, -1, 0]]))
        end = start + len(blocks[-1])
        a = np.arange(start, end - 34)
        b = a + 1 - 32 * ((a - start) % 32 == 31)
        faces.extend([np.stack([a, b, b + 32], 1), np.stack([a, b + 32, a + 32], 1)])
        spans[name] = slice(start, end)
        start = end
    xyz = np.vstack(blocks)
    normal = np.vstack(normals)
    triangles = np.vstack(faces)
    darkness, color, seen = project_fields(xyz, normal, maps, triangles)
    limit = float(spec.get("groove_mm", 0))
    _check(0 <= limit < np.inf, "invalid groove depth")
    if limit:
        _check(any(m[-1] is not None for m in maps), "groove_mm requires ink")
    painted = any(m[-2] is not None for m in maps)
    layers = {}
    for name, span in spans.items():
        guide, radii = fits[name]
        rings = xyz[span][:-2].reshape(-1, 32, 3)
        # Shrink radially so even a deep ink line cannot invert a narrow tip.
        radial = rings - guide[:, None, :]
        length = np.linalg.norm(radial, axis=2)
        depth = np.minimum(
            darkness[span][:-2].reshape(-1, 32) * limit * 0.001, radii.min(axis=1)[:, None] * 0.35
        )
        rings -= radial * (depth / length)[:, :, None]
        layer = dict(max_groove_mm=float(depth.max() * 1000))
        if painted:
            ok = seen[span]
            local = (
                triangles[(triangles[:, 0] >= span.start) & (triangles[:, 0] < span.stop)]
                - span.start
            )
            color[span] = fill_hidden(xyz[span], local, color[span], ok)
            layer.update(linear_rgb=color[span].tolist(), observed=ok.tolist())
        if "wind" in spec:
            wind = spec["wind"]
            _check(
                isinstance(wind, dict) and wind["pin_y_mm"] <= guide[0, 1] * 1000,
                f"{name}: wind would move the root",
            )
            layer["wind_x_m"] = wind_basis(xyz[span], wind).tolist()
        layers[name] = layer
    return {k: xyz[s] for k, s in spans.items()}, layers


def relief(xyz, normals, triangles, darkness, groove_mm):
    """Bound normal relief on an existing mesh by the thinnest incident triangle."""
    _check(0 <= groove_mm < np.inf, "invalid groove depth")
    a, b, c = xyz[triangles].transpose(1, 0, 2)
    longest = np.maximum.reduce(
        [np.linalg.norm(x - y, axis=1) for x, y in [(a, b), (b, c), (c, a)]]
    )
    height = np.linalg.norm(np.cross(b - a, c - a), axis=1) / np.maximum(longest, 1e-12)
    bound = np.full(len(xyz), np.inf)
    np.minimum.at(bound, triangles.ravel(), np.repeat(height * 0.1, 3))
    depth = np.minimum(bound, groove_mm * 0.001 * darkness)
    return -normals * depth[:, None]
