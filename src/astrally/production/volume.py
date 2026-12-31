"""Orthographic silhouette fusion and an independent mesh rasterizer."""

from __future__ import annotations

import math
import struct
from functools import lru_cache

import numpy as np
from PIL import Image
from pydantic import Field

from astrally.direct import mesh_scan
from astrally.harness.contracts import Vec
from astrally.movie.project import Record
from astrally.scripts.compute import available, dispatch

from . import opencv_accel


class EmptyVolumeError(ValueError):
    """No occupied cell at this sampling density."""


class View(Record):
    azimuth: float = Field(allow_inf_nan=False)
    elevation: float = Field(default=0, ge=-90, le=90)
    width: float = Field(default=1, gt=0, le=10000)
    target: Vec = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    crop: bool = False
    background: list[int] | None = Field(default=None, min_length=3, max_length=3)

    def axes(self):
        a, e = map(math.radians, (self.azimuth, self.elevation))
        return np.array(
            [
                [math.cos(a), math.sin(a), 0],
                [math.sin(a) * math.sin(e), -math.cos(a) * math.sin(e), -math.cos(e)],
            ]
        )

    def project(self, points, size, *, device="cpu"):
        """Select float32 MLX for previews. Fit and visibility use float64 by default."""
        if device == "mlx":
            from astrally.core.mlx_backend import project

            return project(points, self.target, self.axes(), size, self.width)
        if device != "cpu":
            raise ValueError("Expected cpu or mlx")
        return (points - self.target) @ self.axes().T * (size[0] / self.width) + np.array(size) / 2


class TurnCamera(View):
    """A registered video crop. Width is measured at the rotation axis."""

    axis_x: float
    focal_px: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    def inverse_depth(self, points, size):
        depth = (points - self.target) @ np.cross(*self.axes())
        distance = self.focal_px * self.width / size[0]
        if np.any(depth <= -distance):
            raise ValueError("Turntable surface crosses the camera plane")
        return distance / (distance + depth)

    def project(self, points, size, *, device="cpu"):
        if device != "cpu":
            raise ValueError("Turntable cameras require CPU projection")
        xy = (points - self.target) @ self.axes().T * (size[0] / self.width)
        if self.focal_px is not None:
            xy *= self.inverse_depth(points, size)[:, None]
        return xy + [self.axis_x, size[1] / 2]


def foreground(view, art):
    pixels = np.asarray(art)
    if view.background is None:
        alpha = pixels[:, :, 3].astype(float) / 255
        if alpha.min() == 1:
            raise ValueError("Opaque artwork requires its registered background RGB")
    else:
        if not all(0 <= x <= 255 for x in view.background) or pixels[:, :, 3].min() != 255:
            raise ValueError("Expected opaque artwork and an 8-bit RGB background")
        delta = np.max(abs(pixels[:, :, :3].astype(float) - view.background), axis=2)
        alpha = (delta > 8).astype(float)
    if not (alpha > 0.5).any():
        raise ValueError("No visible foreground in artwork")
    return alpha


def _sample(field, xy, outside=0.0):
    """Bilinear sampling. Pixels outside a crop give no constraint."""
    native = mesh_scan.sample(field, xy, outside)
    if native is not None:
        return native
    h, w = field.shape
    x, y = xy.T
    inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    x, y = (x[inside] - 0.5).clip(0, w - 1), (y[inside] - 0.5).clip(0, h - 1)
    i, j = x.astype(int), y.astype(int)
    u, v = (i + 1).clip(max=w - 1), (j + 1).clip(max=h - 1)
    fx, fy = x - i, y - j
    val = (1 - fy) * ((1 - fx) * field[j, i] + fx * field[j, u]) + fy * (
        (1 - fx) * field[v, i] + fx * field[v, u]
    )
    result = np.full(len(xy), outside, dtype=float)
    result[inside] = val
    return result


@lru_cache(maxsize=256)
def _patches(case):
    """Connect crossing edges on each cube face into separate surface loops."""
    # Corners are xyz bits. On checkerboard faces, join crossings around
    # each solid corner so both adjacent cells resolve the ambiguity identically.
    edges = [
        (a, a | bit)
        for a in range(8)
        for bit in (1, 2, 4)
        if not a & bit and ((case >> a) ^ (case >> (a | bit))) & 1
    ]
    groups = {edge: i for i, edge in enumerate(edges)}
    for axis in (1, 2, 4):
        for side in (0, axis):
            face = [(a, b) for a, b in edges if a & axis == b & axis == side]
            if len(face) == 4:
                pairs = [
                    [edge for edge in face if corner in edge]
                    for corner in range(8)
                    if corner & axis == side and case & (1 << corner)
                ]
            elif face:
                pairs = [face]
            else:
                continue
            for a, b in pairs:
                old, new = groups[a], groups[b]
                groups = {edge: new if g == old else g for edge, g in groups.items()}
    return groups if len(set(groups.values())) > 1 else {}


def _split_patches(signs, counts, ids, faces, vertices, samples, origin, step):
    # Each loop needs at least three crossings. Leave ordinary cells bit-identical.
    cells = np.argwhere(counts >= 6)
    if not len(cells):
        return vertices
    corners = np.array(list(np.ndindex(2, 2, 2)))
    cases = np.zeros(len(cells), dtype=np.uint8)
    for bit, offset in enumerate(corners):
        cases |= signs[tuple((cells + offset).T)].astype(np.uint8) << bit
    split = np.flatnonzero(np.isin(cases, [c for c in np.unique(cases) if _patches(int(c))]))
    if not len(split):
        return vertices
    lookup = np.full(len(vertices), -1, dtype=np.int32)
    lookup[ids[tuple(cells[split].T)]] = split
    rows, cols = np.nonzero(lookup[faces] >= 0)
    points = np.concatenate(samples)[rows]
    indices = lookup[faces[rows, cols]]
    # Intersections are strictly inside unit grid edges, so floor and ceil
    # identify the original two endpoints without a floating point tolerance.
    local = points - cells[indices]
    low = np.floor(local).astype(int) @ [4, 2, 1]
    high = np.ceil(local).astype(int) @ [4, 2, 1]
    patches = {}
    for i, index in enumerate(indices):
        group = _patches(int(cases[index]))[low[i], high[i]]
        patches.setdefault(index, {}).setdefault(group, []).append(i)
    extra = []
    for index, loops in patches.items():
        for j, selection in enumerate(loops.values()):
            position = origin + step * points[selection].mean(axis=0)
            if j == 0:
                vertices[ids[tuple(cells[index])]] = position
            else:
                faces[rows[selection], cols[selection]] = len(vertices) + len(extra)
                extra.append(position)
    return np.vstack((vertices, extra))


def _separate_arcs(signs, faces, vertices, samples, origin, step):
    """Neighboring loops can each visit the same shared face twice."""
    # A loop visiting one side twice has at least six crossings in both cells.
    flagged = np.bincount(faces.ravel(), minlength=len(vertices)) >= 6
    high = flagged[faces]
    rows, cols = np.nonzero(high & np.roll(high, -1, axis=1))
    if not len(rows):
        return vertices.tolist(), faces.tolist()
    a, b = faces[rows, cols], faces[rows, (cols + 1) % 4]
    keys = np.minimum(a, b).astype(np.int64) * len(vertices) + np.maximum(a, b)
    _, index, counts = np.unique(keys, return_inverse=True, return_counts=True)
    repeated = np.flatnonzero(counts[index] > 2)
    if not len(repeated):
        return vertices.tolist(), faces.tolist()

    # Keep the two arcs distinct with a midpoint per solid corner. Only
    # incident quads need to be triangulated around their own grid crossing.
    points = np.concatenate(samples)
    arcs = {}
    for i in repeated:
        point = points[rows[i]]
        corner = tuple(np.floor(point).astype(int))
        if not signs[corner]:
            corner = tuple(np.ceil(point).astype(int))
        arcs.setdefault((keys[i], corner), []).append((rows[i], cols[i]))
    result = vertices.tolist()
    cuts = {}
    for pair in arcs.values():
        if len(pair) != 2:
            raise ValueError("Unresolved surface crossing")
        midpoint = points[[r for r, _ in pair]].mean(axis=0)
        for r, c in pair:
            cuts.setdefault(r, {})[c] = len(result)
        result.append((origin + step * midpoint).tolist())
    polygons = []
    for r, face in enumerate(faces.tolist()):
        if r not in cuts:
            polygons.append(face)
            continue
        center = len(result)
        result.append((origin + step * points[r]).tolist())
        for c, start in enumerate(face):
            end = face[(c + 1) % 4]
            if c in cuts[r]:
                middle = cuts[r][c]
                polygons.extend([[start, middle, center], [middle, end, center]])
            else:
                polygons.append([start, end, center])
    return result, polygons


def _surface(field, origin, step):
    """Surface nets with one shared vertex per local surface loop and outward quads."""
    signs = field >= 0.5
    crossings = []
    samples = []
    totals = np.zeros((*field.shape, 3), dtype=np.float32)
    counts = np.zeros(field.shape, dtype=np.uint8)
    axes = np.eye(3, dtype=int)
    for axis, d in enumerate(axes):
        near = [slice(None)] * 3
        near[axis] = slice(0, -1)
        far = near.copy()
        far[axis] = slice(1, None)
        p = np.argwhere(signs[tuple(near)] != signs[tuple(far)])
        a, b = field[tuple(p.T)], field[tuple((p + d).T)]
        q = p + ((0.5 - a) / (b - a)).clip(0.01, 0.99)[:, None] * d
        samples.append(q)
        r, s = axes[(axis + 1) % 3], axes[(axis + 2) % 3]
        cells = np.stack([p - r - s, p - s, p, p - r], axis=1)
        for cell in cells.transpose(1, 0, 2):
            totals[tuple(cell.T)] += q
            counts[tuple(cell.T)] += 1
        reverse = ~signs[tuple(p.T)]
        cells[reverse] = cells[reverse, ::-1]
        crossings.append(cells)
    active = counts > 0
    if not active.any():
        raise EmptyVolumeError("Empty volume: check camera registration, bounds and silhouettes")
    ids = np.zeros(counts.shape, dtype=np.int32)
    ids[active] = np.arange(active.sum())
    vertices = origin + step * totals[active] / counts[active, None]
    faces = ids[tuple(np.concatenate(crossings).transpose(2, 0, 1))]
    vertices = _split_patches(signs, counts, ids, faces, vertices, samples, origin, step)
    vertices, faces = _separate_arcs(signs, faces, vertices, samples, origin, step)
    return dict(version="astrally.world-mesh/1", vertices=vertices, faces=faces)


def _classify(constraints, origin, step, n, device):
    """Certify flat silhouette regions, leaving a conservative border for the CPU."""
    if not constraints or n > 256 or sum(mask.size for _, mask in constraints) > 128_000_000:
        return None
    cameras = bytearray()
    labels = []
    offset = 0
    nonnegative = True
    for view, mask in constraints:
        h, w = mask.shape
        scale = w / view.width
        axes = view.axes()
        projection = np.column_stack(
            (
                axes * (step * scale),
                (origin - view.target) @ axes.T * scale + np.array([w, h]) / 2,
            )
        )
        # Keep the float32 dot-product error well below the half-pixel margin.
        # Extremely narrow crops or large coordinates use the reference path.
        bound = np.abs(projection) @ [n, n, n, 1]
        if not np.all(bound < 100000) or scale > 1e8:
            return None
        cameras.extend(struct.pack("8f4I", *projection.ravel(), w, h, offset, view.crop))
        label = np.full(mask.shape, 2, dtype=np.uint8)
        label[mask == 0] = 0
        label[mask == 1] = 1
        labels.append(label.ravel())
        nonnegative = nonnegative and bool(np.all(mask >= 0))
        offset += mask.size
    return dispatch(
        "silhouette",
        np.concatenate(labels),
        np.frombuffer(cameras, np.uint8),
        struct.pack("4I", n, len(constraints), nonnegative, 0),
        (n, n, n),
        np.uint8,
        n**3,
        device=device,
    )


def fuse(views, masks, center, span, resolution, corrections, *, device="auto"):
    """Intersect all observed cones, applying signed silhouette residuals in each camera."""
    step = span / resolution
    origin = np.array(center) - span / 2 - step / 2
    n = resolution + 2
    field = np.zeros((n, n, n), dtype=np.float32)
    constraints = []
    for name, view in views.items():
        mask = masks[name]
        # Interior stays solid, excess shrinks and missed coverage expands at the boundary.
        constraints.append((view, mask + corrections.get(name, 0)))
    if device not in ("cpu", "metal", "mlx", "auto"):
        raise ValueError("Expected auto, cpu, metal or mlx")
    labels = None
    if device in ("metal", "mlx") or (device == "auto" and resolution >= 40 and available()):
        labels = _classify(constraints, origin, step, resolution, device)
        if labels is None and device in ("metal", "mlx"):
            raise ValueError("Silhouette projection exceeds Metal precision or size limits")
    for start in range(1, n - 1, 8):
        end = min(start + 8, n - 1)
        block = field[start:end, 1:-1, 1:-1]
        if labels is None:
            grid = np.mgrid[start:end, 1 : n - 1, 1 : n - 1].reshape(3, -1).T
        else:
            block[:] = labels[start - 1 : end - 1]
            pending = np.nonzero(block == 2)
            if not len(pending[0]):
                continue
            grid = np.column_stack(pending) + [start, 1, 1]
        points = origin + grid * step
        value = np.ones(len(grid))
        for view, mask in constraints:
            xy = view.project(points, mask.shape[::-1])
            value = np.minimum(value, _sample(mask, xy, float(view.crop)))
        if labels is None:
            block[:] = value.reshape(block.shape)
        else:
            block[pending] = value
    return _surface(field, origin, step)


def _triangles(faces):
    """Expand homogeneous surface nets in native NumPy, preserving fan order."""
    try:
        table = np.asarray(faces)
    except ValueError:  # Mixed polygon sizes.
        table = None
    if table is not None and table.ndim == 2 and table.dtype.kind in "iu":
        if table.shape[1] == 3:
            return table
        if table.shape[1] == 4:
            return table[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    return np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])


def _buffers(mesh, view, size, ownership):
    w, h = size
    vertices = np.asarray(mesh["vertices"])
    xy = view.project(vertices, size) * 2
    triangles = _triangles(mesh["faces"])
    perspective = isinstance(view, TurnCamera) and view.focal_px is not None
    # Both rasterizers minimize depth. Reciprocal distance is affine on screen.
    z = -view.inverse_depth(vertices, size) if perspective else vertices @ np.cross(*view.axes())
    tri = xy[triangles]
    result = mesh_scan.surface(tri, z, triangles, 2 * w, 2 * h, ownership)
    if result is None:
        result = _numpy_visibility(tri, z, triangles, w, h)
    if perspective and not ownership:
        owner, weights = result
        visible = np.flatnonzero(owner >= 0)
        corrected = weights[visible] * -z[triangles[owner[visible]]]
        weights[visible] = corrected / corrected.sum(axis=1, keepdims=True)
    return triangles, result[0], result[1]


def _sample_indices(w, owner):
    indices = np.flatnonzero(owner >= 0)
    return indices, (indices // (4 * w)) * w + (indices % (2 * w)) // 2


def _visible(mesh, view, size, *, ownership=False):
    """Return the visible triangle vertices and weights at 2x2 subpixel samples."""
    w, h = size
    triangles, owner, weights = _buffers(mesh, view, size, ownership)
    if ownership:
        return owner.reshape(2 * h, 2 * w)
    indices, pixels = _sample_indices(w, owner)
    return pixels, triangles[owner[indices]], weights[indices]


def _numpy_visibility(tri, z, triangles, w, h):
    depth = np.full(4 * h * w, np.inf)
    owner = np.full(4 * h * w, -1, dtype=np.int32)
    weights = np.zeros((4 * h * w, 3), dtype=np.float32)
    lo = np.floor(tri.min(axis=1)).clip(0, [2 * w, 2 * h]).astype(int)
    hi = np.ceil(tri.max(axis=1)).clip(0, [2 * w, 2 * h]).astype(int)
    area = np.prod(hi - lo, axis=1)
    ends = area.cumsum()
    for first in range(0, int(ends[-1]), 250000):
        samples = np.arange(first, min(first + 250000, ends[-1]))
        idx = np.searchsorted(ends, samples, side="right")
        offset = samples - (ends[idx] - area[idx])
        width = hi[idx, 0] - lo[idx, 0]
        x = lo[idx, 0] + offset % width
        y = lo[idx, 1] + offset // width
        a, b, c = tri[idx].transpose(1, 0, 2)

        def side(p, q, x=x, y=y):
            return (q[:, 0] - p[:, 0]) * (y + 0.5 - p[:, 1]) - (q[:, 1] - p[:, 1]) * (
                x + 0.5 - p[:, 0]
            )

        u, v, t = side(a, b), side(b, c), side(c, a)
        inside = (((u >= 0) & (v >= 0) & (t >= 0)) | ((u <= 0) & (v <= 0) & (t <= 0))) & (
            abs(u + v + t) > 1e-10
        )
        ids = idx[inside]
        bary = np.stack((v[inside], t[inside], u[inside]), axis=1)
        bary /= bary.sum(axis=1, keepdims=True)
        distance = (z[triangles[ids]] * bary).sum(axis=1)
        pixels = y[inside] * (2 * w) + x[inside]
        np.minimum.at(depth, pixels, distance)
        visible = distance == depth[pixels]
        owner[pixels[visible]] = ids[visible]
        weights[pixels[visible]] = bary[visible]
    return owner, weights


def calibrate(mesh, views, masks, artwork, color, *, confidence=None):
    """Fit a single diffuse RGB attribute per vertex by pooling visible residuals."""
    n = len(mesh["vertices"])
    total = np.zeros((n, 3))
    weight = np.zeros(n)
    for key, view in views.items():
        alpha = masks[key].ravel()
        pixels, vertices, weights = _visible(mesh, view, artwork[key].size)
        rgb = np.asarray(artwork[key].convert("RGB")).reshape(-1, 3)
        for i in range(3):
            coeff = weights[:, i] * alpha[pixels]
            ids = vertices[:, i]
            if confidence is not None:
                coeff *= confidence[key][ids]
            weight += np.bincount(ids, weights=coeff, minlength=n)
            for c in range(3):
                total[:, c] += np.bincount(ids, weights=coeff * rgb[pixels, c], minlength=n)
    estimate = (total + np.array(color) * 0.01) / (weight[:, None] + 0.01)
    return dict(mesh, colors_srgb=np.rint(estimate).astype(int).tolist())


def _numpy_resolve(size, owner, weights, triangles, colors):
    w, h = size
    indices, pixels = _sample_indices(w, owner)
    counts = np.bincount(pixels, minlength=w * h)
    alpha = counts.reshape(h, w) / 4
    if colors is None:
        return None, alpha
    vertices = triangles[owner[indices]]
    weights = weights[indices]
    rgb = np.zeros((h * w, 3))
    for c in range(3):
        values = (colors[vertices, c] * weights).sum(axis=1)
        rgb[:, c] = np.bincount(pixels, weights=values, minlength=h * w) / np.maximum(counts, 1)
    return np.rint(rgb).astype("uint8").reshape(h, w, 3), alpha


def render(mesh, view, size, color):
    """Render only the saved 3D surface, with no access to the reference images."""
    colors = np.asarray(mesh["colors_srgb"]) if "colors_srgb" in mesh else None
    triangles, owner, weights = _buffers(mesh, view, size, colors is None)
    result = mesh_scan.resolve(size, owner, weights, triangles, colors)
    if result is None:
        result = _numpy_resolve(size, owner, weights, triangles, colors)
    rgb, alpha = result
    image = Image.fromarray(rgb) if rgb is not None else Image.new("RGBA", size, tuple(color))
    image.putalpha(Image.fromarray(np.rint(alpha * 255).astype("uint8")))
    if view.background is not None:
        image = Image.alpha_composite(Image.new("RGBA", size, tuple(view.background)), image)
    return image, alpha


def deform(mesh, views, masks, rendered, gain, radius, *, contour_backend="cpu"):
    """Back-project signed contour errors, retaining vertex indices and UVs."""
    from PIL import ImageFilter

    vertices = np.asarray(mesh["vertices"], dtype=float)
    offsets = np.zeros_like(vertices)
    weights = np.zeros(len(vertices))
    for key, view in views.items():
        h, w = masks[key].shape
        xy = view.project(vertices, (w, h))

        def blur(alpha, r=radius):
            im = Image.fromarray(np.rint(alpha * 255).astype("uint8"))
            return np.asarray(im.filter(ImageFilter.GaussianBlur(r)), dtype=float) / 255

        actual = blur(rendered[key])
        residual = blur(masks[key]) - actual
        gy, gx = np.gradient(actual)
        grad = np.stack([_sample(gx, xy), _sample(gy, xy)], axis=1)
        strength = np.linalg.norm(grad, axis=1)
        weight = np.clip(strength * radius * 4, 0, 1)
        displacement = -_sample(residual, xy) / (strength**2 + 0.005 / radius**2)
        if contour_backend == "opencv-metal":
            reference = masks[key] >= 0.5
            capture = rendered[key] >= 0.5
            active = (weight > 0.1) & ((xy >= 0) & (xy < (w, h))).all(axis=1)
            if (
                active.any()
                and reference.any()
                and not reference.all()
                and capture.any()
                and not capture.all()
            ):
                x, y = xy[active].astype(int).T
                target = opencv_accel.signed_distances(reference, y, x)
                current = opencv_accel.signed_distances(capture, y, x)
                # Retain the subpixel coverage cue while adding a bounded
                # correction from the actual distance between the outlines.
                shift = target - current - 0.5 * (np.sign(target) - np.sign(current))
                normal = shift.clip(-3 * radius, 3 * radius) / strength[active]
                displacement[active] = 0.5 * (displacement[active] + normal)
        # Undo the local perspective magnification for screen-plane updates.
        if isinstance(view, TurnCamera) and view.focal_px is not None:
            displacement /= view.inverse_depth(vertices, (w, h))
        offsets += weight[:, None] * displacement[:, None] * (grad @ view.axes()) * (view.width / w)
        weights += weight
    offsets /= np.maximum(weights[:, None], 1)
    # Share part of each update with adjacent vertices across camera boundaries.
    edges = np.array([(f[i - 1], j) for f in mesh["faces"] for i, j in enumerate(f)])
    src, dst = edges.T
    neighbors = np.zeros_like(vertices)
    np.add.at(neighbors, src, offsets[dst])
    neighbors /= np.bincount(src, minlength=len(vertices)).clip(min=1)[:, None]
    return dict(mesh, vertices=(vertices + gain * (0.75 * offsets + 0.25 * neighbors)).tolist())
