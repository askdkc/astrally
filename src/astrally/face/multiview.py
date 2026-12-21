"""Calibrated plane-sweep stereo and multi-view depth consistency for static heads."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import numpy as np
from PIL import Image

from astrally.movie.project import read_json


@dataclass
class View:
    name: str
    rgba: np.ndarray
    K: np.ndarray
    R: np.ndarray
    centre: np.ndarray
    digest: str
    occlusion: np.ndarray | None = None

    def observed(self):
        if self.occlusion is None:
            return np.ones(self.rgba.shape[:2], bool)
        return ~self.occlusion

    def projection(self):
        return self.K @ np.column_stack((self.R, -self.R @ self.centre))

    def resized(self, width):
        import cv2

        h, w = self.rgba.shape[:2]
        size = (width, round(h * width / w))
        if not 1 <= size[1] <= 2048:
            raise ValueError("Unsupported image aspect ratio")
        if size == (w, h):
            return self
        sx, sy = width / w, size[1] / h
        k = np.array([[sx, 0, (sx - 1) / 2], [0, sy, (sy - 1) / 2], [0, 0, 1]]) @ self.K
        return View(
            self.name,
            cv2.resize(self.rgba, size, interpolation=cv2.INTER_AREA),
            k,
            self.R,
            self.centre,
            self.digest,
            None
            if self.occlusion is None
            else cv2.resize(
                self.occlusion.astype("uint8"), size, interpolation=cv2.INTER_NEAREST
            ).astype(bool),
        )


def read_view(root, name, width):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Invalid camera name")
    path = root / "color_image" / f"{name}.png"
    camera = read_json(root / "cameras_json" / f"{name}.json")
    k = np.asarray(camera["K"], float)
    rt = np.asarray(camera["world2cam"], float)
    if (
        k.shape != (3, 3)
        or rt.shape not in ((3, 4), (4, 4))
        or not np.isfinite(k).all()
        or not np.isfinite(rt).all()
    ):
        raise ValueError("Expected finite K and world2cam matrices")
    r = rt[:3, :3]
    if (
        not np.allclose(r @ r.T, np.eye(3), atol=1e-4)
        or np.linalg.det(r) < 0
        or not np.allclose(k[2], [0, 0, 1])
        or min(k[0, 0], k[1, 1]) <= 0
        or abs(np.linalg.det(k)) < 1e-6
    ):
        raise ValueError("Invalid pinhole camera")
    if any(
        camera.get(f"{type_}_distortion{i}", 0)
        for type_ in ["radial", "tangential"]
        for i in range(1, 4)
    ):
        raise ValueError("Undistort photographs before fitting")
    with Image.open(path) as im:
        if (camera.get("image_size_x", im.width), camera.get("image_size_y", im.height)) != im.size:
            raise ValueError("Camera calibration does not match image dimensions")
        digest = hashlib.sha256(im.convert("RGB").tobytes()).hexdigest()
        rgba = np.array(im.convert("RGBA"), np.float32) / 255
    matte = root / "foreground_mask" / f"{name}.png"
    if matte.exists():
        with Image.open(matte) as im:
            if im.size != rgba.shape[1::-1]:
                raise ValueError("Mismatched foreground mask")
            rgba[:, :, 3] *= np.asarray(im.convert("L")) / 255
    rgba[:, :, :3] *= rgba[:, :, 3:]
    occlusion = None
    obstruction = root / "occlusion_mask" / f"{name}.png"
    if obstruction.exists():
        with Image.open(obstruction) as im:
            if im.size != rgba.shape[1::-1]:
                raise ValueError("Mismatched occlusion mask")
            occlusion = np.asarray(im.convert("L")) >= 128
            if occlusion.all():
                raise ValueError("Fully occluded camera")
    return View(name, rgba, k, r, -r.T @ rt[:3, 3], digest, occlusion).resized(width)


def load_views(root, holdout, width):
    names = sorted(p.stem for p in (root / "color_image").glob("*.png"))
    if not holdout or not set(holdout) <= set(names) or len(names) - len(set(holdout)) < 3:
        raise ValueError("Require at least three training cameras and named held-out cameras")
    train = [read_view(root, n, width) for n in names if n not in holdout]
    test = [read_view(root, n, width) for n in names if n in holdout]
    views = train + test
    if len({v.digest for v in views}) != len(views):
        raise ValueError("Duplicate image across views")
    axes = np.stack([v.R[2] for v in train])
    perp = np.eye(3) - axes[:, :, None] * axes[:, None, :]
    if np.linalg.cond(perp.sum(0)) > 1e5:
        raise ValueError("Need converging cameras with parallax")
    centre = np.linalg.solve(
        perp.sum(0), sum(m @ v.centre for m, v in zip(perp, train, strict=True))
    )
    scale = np.median([np.linalg.norm(v.centre - centre) for v in train])
    if scale < 1e-8:
        raise ValueError("Degenerate camera baseline")
    for i, v in enumerate(views):
        v.centre = (v.centre - centre) / scale
        if -v.R[2] @ v.centre < 0.3 or any(
            np.linalg.norm(v.centre - u.centre) < 0.002 for u in views[:i]
        ):
            raise ValueError("Check camera orientation and distinct baselines")
    return train, test, dict(origin=centre.tolist(), scale=float(scale))


def neighbors(views, ref):
    angles = [(np.linalg.norm(v.centre - ref.centre), i) for i, v in enumerate(views)]
    return [i for distance, i in sorted(angles) if 0.045 < distance < 0.95][:4]


def depth_map(views, features, index, planes):
    """Warp each source onto frontoparallel depth hypotheses in the reference."""
    import cv2

    ref = views[index]
    h, w = ref.rgba.shape[:2]
    best = np.full((h, w), np.inf, np.float32)
    depth = np.zeros_like(best)
    homographies = []
    for i in neighbors(views, ref):
        v = views[i]
        base = v.K @ v.R @ ref.R.T @ np.linalg.inv(ref.K)
        shift = v.K @ v.R @ (ref.centre - v.centre)
        homographies.append((base, shift, i))
    if len(homographies) < 2:
        return depth
    for z in np.linspace(-ref.R[2] @ ref.centre - 0.22, -ref.R[2] @ ref.centre + 0.22, planes):
        costs = []
        for base, shift, i in homographies:
            homography = base.copy()
            homography[:, 2] += shift / z
            warped = cv2.warpPerspective(
                features[i],
                homography,
                (w, h),
                flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                borderValue=(2000, 2000, 2000),
            )
            error = cv2.absdiff(features[index], warped)
            cost = cv2.blur(error[:, :, 0] + error[:, :, 1] + error[:, :, 2], (7, 7))
            costs.append(cost)
        # Two independent supporting views are required, even near occlusions.
        costs = np.sort(np.stack(costs), axis=0)
        score = costs[0] + costs[1]
        improve = score < best
        best[improve] = score[improve]
        depth[improve] = z
    # Uniform patches can tie across all planes. Choosing the first tie would
    # invent a flat surface that also passes a neighboring depth test.
    luminance = features[index][:, :, 0]
    variance = cv2.blur(luminance**2, (7, 7)) - cv2.blur(luminance, (7, 7)) ** 2
    depth[(ref.rgba[:, :, 3] < 0.8) | (best > 110) | (variance < 0.25) | ~ref.observed()] = 0
    return depth


def stereo(train, planes, seed_count, seed):
    import cv2

    features = []
    for v in train:
        gray = cv2.cvtColor(v.rgba[:, :, :3], cv2.COLOR_RGB2GRAY) * 255
        detail = gray - cv2.GaussianBlur(gray, (0, 0), 2)
        feat = cv2.merge([gray * 0.55, detail * 2, (1 - v.rgba[:, :, 3]) * 200])
        feat[~v.observed()] = 2000
        features.append(feat)
    maps = [depth_map(train, features, i, planes) for i in range(len(train))]
    clouds = []
    evidence = {}
    for v, depth in zip(train, maps, strict=True):
        y, x = np.nonzero(depth)
        rays = np.column_stack((x, y, np.ones(len(x)))) @ np.linalg.inv(v.K).T @ v.R
        xyz = v.centre + rays * depth[y, x, None]
        votes = np.zeros(len(x), np.int32)
        for j in neighbors(train, v):
            other = train[j]
            q = (xyz - other.centre) @ other.R.T @ other.K.T
            uv = (q[:, :2] / q[:, 2:]).astype(np.float32)
            if not len(uv):
                continue
            # Index directly, avoiding OpenCV's 32767-pixel remap limit.
            u, t = np.rint(uv).astype(int).T
            h, w = maps[j].shape
            valid = (q[:, 2] > 0.01) & (u >= 0) & (t >= 0) & (u < w) & (t < h)
            votes[valid] += abs(maps[j][t[valid], u[valid]] - q[valid, 2]) < 1.8 * 0.44 / (
                planes - 1
            )
        keep = (votes >= 2) & (np.linalg.norm(xyz, axis=1) < 0.32)
        evidence[v.name] = int(keep.sum())
        clouds.append(np.column_stack((xyz[keep], v.rgba[y[keep], x[keep], :3])))
    cloud = np.concatenate(clouds)
    if len(cloud) < 100 or sum(c > 0 for c in evidence.values()) < 3:
        raise ValueError(f"Too little cross-view depth agreement: {evidence}")
    rng = np.random.default_rng(seed)
    return cloud[rng.choice(len(cloud), min(seed_count, len(cloud)), replace=False)].astype(
        np.float32
    ), evidence


def hull_seeds(views, limit, seed, stereo_cloud):
    """Carve a visual hull for regions without reliable stereo texture.

    Each accepted voxel must project into three or more training masks and
    contradict none. Cropped pixels provide no constraint. Keep only samples
    that win a depth test from at least one camera.
    """
    import cv2

    if sum(np.any(v.rgba[:, :, 3] < 0.5) for v in views) < 3:
        raise ValueError("Visual hull needs at least three foreground masks")
    small = [v.resized(120) for v in views]
    projectors = [v.projection().astype("f") for v in small]
    masks = [
        cv2.dilate((v.rgba[:, :, 3] > 0.5).astype("uint8"), np.ones((3, 3), "uint8")) for v in small
    ]
    for view, mask in zip(small, masks, strict=True):
        mask[~view.observed()] = 2

    def project(points, proj, mask):
        q = points @ proj[:, :3].T + proj[:, 3]
        u, t = np.rint(q[:, :2] / q[:, 2:]).astype(int).T
        valid = (q[:, 2] > 0.01) & (u >= 0) & (t >= 0) & (u < mask.shape[1]) & (t < mask.shape[0])
        indices = np.flatnonzero(valid)
        return indices, u[valid], t[valid], q[valid, 2]

    step = 0.003
    axis = np.arange(-0.24, 0.24, step, dtype=np.float32)
    # Cropped frusta can intersect again far from the measured surface.
    # Bound the volume using the stereo cloud, with margin for missing texture.
    low, high = np.percentile(stereo_cloud[:, :3], [0.1, 99.9], axis=0)
    margin = 0.2 * np.linalg.norm(high - low)
    slabs = []
    for z in np.array_split(axis, 20):
        xyz = np.stack(np.meshgrid(axis, axis, z), axis=-1).reshape(-1, 3)
        xyz = xyz[((xyz > low - margin) & (xyz < high + margin)).all(axis=1)]
        counts = np.zeros(len(xyz), int)
        for proj, mask in zip(projectors, masks, strict=True):
            ids, x, y, _ = project(xyz, proj, mask)
            counts[ids] += mask[y, x] != 2
            if len(ids):
                keep = np.ones(len(xyz), bool)
                keep[ids[mask[y, x] == 0]] = False
                xyz, counts = xyz[keep], counts[keep]
        slabs.append(xyz[counts >= max(3, len(views) // 5)])
    xyz = np.vstack(slabs)
    seeds = []
    for v, proj, mask in zip(small, projectors, masks, strict=True):
        ids, x, y, z = project(xyz, proj, mask)
        order = np.argsort(z)
        _, first = np.unique(y[order] * mask.shape[1] + x[order], return_index=True)
        chosen = order[first]
        chosen = chosen[(v.rgba[y[chosen], x[chosen], 3] > 0.9) & (mask[y[chosen], x[chosen]] == 1)]
        seeds.append(np.column_stack((xyz[ids[chosen]], v.rgba[y[chosen], x[chosen], :3])))
    points = np.vstack(seeds)
    if not len(points):
        raise ValueError("Empty silhouette intersection")
    indices = np.random.default_rng(seed).choice(
        len(points), min(limit, len(points)), replace=False
    )
    return points[indices]
