"""Orthographic depth, segmentation, X-ray guides and line underdrawings."""

import math
from hashlib import sha256

import numpy as np
from PIL import Image, ImageFilter

from astrally.direct import mesh_scan

from . import ANGLES, DIGITS, LABELS, names
from .geometry import hand_region, unit


def axes(hand):
    wrist = np.asarray(hand["wrist"])

    def root(digit):
        return np.array(hand["bones"][f"{digit}_01_{hand['side']}"]["head"])

    up = unit(root("middle") - wrist)
    normal = unit(np.cross(root("index") - root("pinky"), up))
    return wrist + 0.075 * up, up, normal if hand["side"] == "r" else -normal


def landmarks(hand):
    bones = hand["bones"]
    keys = names(hand["side"])
    return np.array(
        [hand["wrist"]] + [bones[n]["head"] for n in keys] + [bones[n]["tail"] for n in keys[2::3]]
    )


def skeleton(points, size):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}">']
    for i, color in enumerate(("#c24b32", "#c68c0a", "#208265", "#3565ad", "#914892")):
        indexes = [0, 1 + 3 * i, 2 + 3 * i, 3 + 3 * i, 16 + i]
        xy = " ".join(f"{points[j, 0]:.3f},{points[j, 1]:.3f}" for j in indexes)
        svg.append(
            f'<polyline id="{DIGITS[i]}" points="{xy}" fill="none" stroke="{color}"'
            ' stroke-width="2"/>'
        )
        for j in indexes:
            svg.append(f'<circle cx="{points[j, 0]}" cy="{points[j, 1]}" r="3" fill="{color}"/>')
    return "".join(svg) + "</svg>"


def raster(points, faces, labels, n, owners=None, face_ids=None, *, perspective=False):
    """Keep the union of each digit's projections independent of depth sorting."""
    height, width = (n, n) if isinstance(n, int) else n
    tris = points[faces]
    if perspective:
        # Reciprocal depth interpolates linearly after perspective projection.
        if np.any(tris[:, :, 2] <= 0):
            raise ValueError("Hand guide behind camera")
        tris[:, :, 2] = 1 / tris[:, :, 2]
    depth = np.full((height, width), np.inf)
    ids = np.full((height, width), 255, np.uint8)
    masks = np.zeros_like(ids)
    if not mesh_scan.hand(tris, labels, depth, ids, masks, owners, face_ids, perspective):
        _raster_numpy(tris, labels, depth, ids, masks, owners, face_ids, perspective)
    depth[ids == 255] = np.nan
    return depth.astype(np.float32), ids, masks


def _raster_numpy(tris, labels, depth, ids, masks, owners, face_ids, perspective):
    height, width = depth.shape
    lo = np.maximum(np.floor(tris[:, :, :2].min(1)).astype(int), 0)
    hi = np.minimum(np.ceil(tris[:, :, :2].max(1)).astype(int), (width, height))
    for j in np.flatnonzero(np.all(hi > lo, axis=1)):
        a, b, c = tris[j]
        dx, dy, dz = b - a
        ex, ey, ez = c - a
        det = dx * ey - dy * ex
        if abs(det) < 1e-10:
            continue
        left, top = lo[j]
        right, bottom = hi[j]
        y, x = np.ogrid[top:bottom, left:right]
        x, y = x + 0.5 - a[0], y + 0.5 - a[1]
        f, g = (x * ey - y * ex) / det, (y * dx - x * dy) / det
        z = a[2] + f * dz + g * ez
        if perspective:
            z = np.divide(1, z, out=np.full_like(z, np.inf), where=z > 0)
        hit = (f >= -1e-8) & (g >= -1e-8) & (f + g <= 1.00000001) & (z > 0.001)
        region = np.s_[top:bottom, left:right]
        label = int(labels[j])
        if 2 <= label <= 6:
            masks[region][hit] |= 1 << (label - 2)
        hit &= z < depth[region]
        depth[region][hit] = z[hit]
        ids[region][hit] = label
        if owners is not None:
            owners[region][hit] = face_ids[j]


def visibility(ids, masks, labels):
    stats = {}
    for i, digit in enumerate(DIGITS, 2):
        mask = (masks & (1 << (i - 2))) != 0
        counts = np.bincount(ids[mask], minlength=len(labels))
        total = int(mask.sum())
        shown = int((ids == i).sum())
        if len(counts) > len(labels) or counts[i] != shown:
            raise ValueError("Invalid digit visibility mask")
        hidden = {labels[j]: int(c) for j, c in enumerate(counts) if j != i and c}
        stats[digit] = dict(
            projected=total,
            visible=shown,
            fraction=shown / total if total else None,
            blocked_by=hidden,
        )
    return stats


def edges(depth, width):
    valid = np.isfinite(depth)
    outline = np.zeros_like(valid)
    inner = np.zeros_like(valid)
    for a, b in ((np.s_[1:, :], np.s_[:-1, :]), (np.s_[:, 1:], np.s_[:, :-1])):
        outline[a] |= valid[a] ^ valid[b]
        inner[a] |= np.abs(depth[a] - depth[b]) > 0.002
    # Near tangencies can trigger one isolated depth jump on smooth skin.
    # Suppress the stray ink only. Preserve silhouettes, depth and ID buffers.
    outer_radius = max(0, round((width - 1) / 2))
    inner_radius = max(0, round((width * 0.8 - 1) / 2))
    native = mesh_scan.edges(outline, inner, outer_radius, inner_radius)
    if native is not None:
        return Image.fromarray(native)
    y, x = np.nonzero(inner)
    padded = np.pad(inner, 2)
    nearby = sum(padded[y + dy, x + dx].astype(np.uint8) for dy in range(5) for dx in range(5))
    inner[y, x] = nearby >= 3
    ink = Image.new("L", depth.shape[::-1], 255)
    for mask, radius in ((inner, inner_radius), (outline, outer_radius)):
        line = Image.fromarray(mask.astype(np.uint8) * 255)
        if radius:
            line = line.filter(ImageFilter.MaxFilter(2 * radius + 1))
        ink.paste(0, mask=line)
    return ink


def surface_lines(marks, vertices, faces, digest, hand):
    if marks is None:
        return []
    if marks.get("topology_sha256") != digest:
        raise ValueError("Surface topology changed. Rebind line control points")
    widths = {"web": 0.65, "nail": 0.5, "crease": 0.4, "thenar": 0.45, "palm": 0.3}
    curves = []
    for line in marks["lines"]:
        if line["side"] not in ("l", "r"):
            raise ValueError("Invalid hand side for surface line")
        if line["side"] != hand["side"]:
            continue
        weight = widths[line["kind"]]
        if "bone" in line:
            angle = hand["bones"][line["bone"]]["change_deg"]
            weight *= min(1, angle / 45)
        path = []
        for idx, bary in line["points"]:
            w = np.asarray(bary, dtype=float)
            if (
                type(idx) is not int
                or not 0 <= idx < len(faces)
                or w.shape != (3,)
                or not np.all(w >= 0)
                or abs(w.sum() - 1) > 1e-6
            ):
                raise ValueError("Invalid triangle index or barycentric coordinates")
            path.append(w @ vertices[faces[idx]])
        if len(path) < 2:
            raise ValueError("Each hand line needs at least two points")
        curves.append((np.array(path), weight, [p[0] for p in line["points"]]))
    return curves


def draw_visible(ink, depth, owners, curves, project, width):
    # Keep every brush sample on the frontmost supporting triangle. A nearby
    # finger or a thin occluder can lie inside the depth tolerance.
    n = len(depth)
    pixels = ink.load()
    for path, weight, faces in curves:
        if weight <= 0:
            continue
        points = project(path)
        radius = max(0.55, width * weight / 2)
        for i, (a, b) in enumerate(zip(points, points[1:], strict=False)):
            support = faces[i : i + 2]
            count = max(2, math.ceil(2 * np.linalg.norm((b - a)[:2])) + 1)
            for x, y, z in np.linspace(a, b, count):
                for v in range(max(0, int(y - radius)), min(n, int(y + radius) + 1)):
                    for u in range(max(0, int(x - radius)), min(n, int(x + radius) + 1)):
                        if (
                            owners[v, u] in support
                            and abs(depth[v, u] - z) <= 0.0005
                            and (u + 0.5 - x) ** 2 + (v + 0.5 - y) ** 2 <= radius**2
                        ):
                            pixels[u, v] = 0


def capture(folder, arrays, hand, job, basis, digest):
    side = hand["side"]
    v, f, ids = arrays["vertices"], arrays["faces"], arrays[side]
    curves = surface_lines(job["marks"], v, f, digest, hand)
    face_ids = np.arange(len(f))
    if not job["scene"]:
        keep = hand_region(v, f, ids, hand["wrist"])
        f, ids, face_ids = f[keep], ids[keep], face_ids[keep]
    for k, prop in enumerate(job["props"], 7):
        if job["study"] and prop.startswith("Study.") and not prop.endswith("." + side):
            continue
        tris = arrays[f"f{k}"]
        f = np.vstack((f, tris + len(v)))
        face_ids = np.concatenate((face_ids, np.full(len(tris), -1)))
        v = np.vstack((v, arrays[f"v{k}"]))
        ids = np.concatenate((ids, np.full(len(tris), k, np.uint8)))
    center, up, normal = basis
    points = landmarks(hand)
    n, span = job["size"] * 2, job["span"]
    labels = [*LABELS, *job["props"]]
    guide = {}
    if job["guide_mesh"]:
        # Preserve metres and handedness. Camera and wrist travel are supplied
        # by the shot world. Never sample a rendered guide as an input.
        _, distal, palm = axes(hand)
        basis = np.stack((unit(np.cross(distal, palm)), distal, palm))
        used, inverse = np.unique(f, return_inverse=True)
        path = folder / "guide.npz"
        np.savez_compressed(
            path,
            vertices=(v[used] - hand["wrist"]) @ basis.T,
            faces=inverse.reshape(f.shape),
            ids=ids,
            joints=(points - hand["wrist"]) @ basis.T,
        )
        guide["guide_mesh_sha256"] = sha256(path.read_bytes()).hexdigest()
    views = {}
    for angle in ANGLES:
        dest = folder / f"{angle:03}"
        dest.mkdir()
        t = math.radians(angle)
        eye = normal * math.cos(t) + np.cross(up, normal) * math.sin(t)
        rows = np.stack((unit(np.cross(up, eye)), -up, -eye))
        origin = center + job["distance"] * eye

        def project(x, origin=origin, rows=rows):
            projected = (x - origin) @ rows.T
            projected[:, :2] = projected[:, :2] * n / span + n / 2
            return projected

        projected = project(v)
        owners = np.full((n, n), -1, np.int32) if curves else None
        depth, visible, masks = raster(projected, f, ids, n, owners, face_ids)
        np.save(dest / "depth_m.npy", depth)
        np.save(dest / "id.npy", visible)
        np.save(dest / "digit_masks.npy", masks)
        joints = project(points)
        joints[:, :2] /= 2
        (dest / "skeleton.svg").write_text(skeleton(joints, n // 2))
        shade = np.where(
            np.isfinite(depth), np.clip(128 + (job["distance"] - depth) * 1150, 10, 245), 255
        )
        width = max(3, n / 320)
        ink = edges(depth, width)
        draw_visible(ink, depth, owners, curves, project, width)
        for image, name in ((ink, "line"), (Image.fromarray(shade.astype(np.uint8)), "depth")):
            image.resize((n // 2, n // 2), Image.Resampling.LANCZOS).save(dest / f"{name}.png")
        tips = projected[f[(ids >= 2) & (ids <= 6)]]
        clipped = np.any((tips[..., :2] < 0) | (tips[..., :2] > n)) or np.any(tips[..., 2] <= 0.001)
        corners = projected[f]
        crosses_near = (corners[:, :, 2].min(1) <= 0.001) & (corners[:, :, 2].max(1) > 0.001)
        in_frame = (corners[:, :, :2].max(1) >= 0).all(1) & (corners[:, :, :2].min(1) < n).all(1)
        # Check the saved buffers, including independently recoverable per-digit masks.
        z = np.load(dest / "depth_m.npy")
        assigned = np.load(dest / "id.npy")
        masks = np.load(dest / "digit_masks.npy")
        if not np.array_equal(np.isfinite(z), assigned != 255) or not np.array_equal(
            assigned, visible
        ):
            raise ValueError("Saved depth and ID mismatch")
        views[str(angle)] = dict(
            origin=origin.tolist(),
            world_to_camera_rows=rows.tolist(),
            span_m=span,
            joints_xy_depth=joints.tolist(),
            finger_clipped=bool(clipped),
            near_clip_candidates=int((crosses_near & in_frame).sum()),
            visibility=visibility(assigned, masks, labels),
            depth_pixels=int(np.isfinite(z).sum()),
            id_pixels=int((assigned != 255).sum()),
        )
    return dict(views=views, labels=labels, surface_lines=len(curves), **guide)
