"""Train full-covariance 3D Gaussians with depth-sorted differentiable compositing."""

from __future__ import annotations

import ctypes as ct
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np


class Raster:
    def __init__(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "raster.so"
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-O3",
                    "-shared",
                    "-fPIC",
                    Path(__file__).with_name("splat.cpp"),
                    "-o",
                    path,
                ],
                check=True,
            )
            self.lib = ct.CDLL(str(path))
        array = np.ctypeslib.ndpointer(dtype=np.float32, flags="C_CONTIGUOUS")
        self.lib.raster.argtypes = [ct.c_int] * 3 + [array, array, ct.c_void_p, array, array, array]
        self.lib.raster.restype = ct.c_double
        self.lib.step.argtypes = [ct.c_int] + [array] * 5 + [ct.c_float]
        self.lib.step.restype = None

    def render(self, model, view, backward=False):
        if model.ndim != 2 or model.shape[1] != 25 or not np.isfinite(model).all():
            raise ValueError("Invalid Gaussian parameters")
        h, w = view.rgba.shape[:2]
        camera = np.r_[view.projection().ravel(), view.centre].astype(np.float32)
        if camera.shape != (15,) or not np.isfinite(camera).all():
            raise ValueError("Invalid camera")
        image = np.zeros((h, w, 4), np.float32)
        grad = np.zeros_like(model)
        activity = np.zeros(len(model), np.float32)
        truth = np.ascontiguousarray(view.rgba, np.float32)
        if backward and view.occlusion is not None:
            truth = truth.copy()
            truth[view.occlusion, 3] = -1
        if truth.shape != image.shape:
            raise ValueError("Invalid training target")
        loss = self.lib.raster(
            len(model),
            w,
            h,
            model,
            camera,
            truth.ctypes.data if backward else None,
            image,
            grad,
            activity,
        )
        return image, loss, grad, activity


def initialize(cloud):
    import cv2

    model = np.zeros((len(cloud), 25), np.float32)
    model[:, :3] = cloud[:, :3]
    xyz = np.ascontiguousarray(cloud[:, :3])
    tree = cv2.flann_Index(xyz, dict(algorithm=1, trees=4))
    _, dist = tree.knnSearch(xyz, 4, params={"checks": 32})
    sigma = np.clip(np.sqrt(dist[:, 1:].mean(1)) * 0.75, 0.0006, 0.009)
    model[:, [3, 7, 11]] = sigma[:, None]
    model[:, 12] = -1.0
    model[:, 13:16] = cloud[:, 3:]
    return model


def densify(model, m, v, activity, limit):
    # Split high-gradient Gaussians along their longest covariance axis.
    keep = model[:, 12] > -4.5
    model, m, v, activity = [a[keep] for a in (model, m, v, activity)]
    count = min(limit - len(model), len(model) // 5, np.count_nonzero(activity))
    if count <= 0:
        return model, m, v
    idx = np.argsort(activity)[-count:]
    b = model[idx, 3:12].reshape(-1, 3, 3)
    _, _, vt = np.linalg.svd(b)
    offset = (b @ vt[:, 0, :, None])[:, :, 0] * 0.52
    model[idx, 3:12] *= 0.78
    model[idx, 12] -= 0.25
    children = model[idx].copy()
    children[:, :3] += offset
    model[idx, :3] -= offset
    zeros = np.zeros_like(children)
    return np.vstack((model, children)), np.vstack((m, zeros)), np.vstack((v, zeros))


def supported(xyz, views):
    """Remove floaters outside the training silhouettes, ignoring cropped edges."""
    import cv2

    visible = np.zeros(len(xyz), int)
    outside = np.zeros(len(xyz), int)
    for view in views:
        h, w = view.rgba.shape[:2]
        silhouette = cv2.dilate(
            (view.rgba[:, :, 3] > 0.25).astype("uint8"), np.ones((7, 7), "uint8")
        )
        p = (xyz - view.centre) @ view.R.T @ view.K.T
        x, y = np.rint(p[:, :2] / p[:, 2:]).astype(int).T
        valid = (p[:, 2] > 0) & (x >= 0) & (x < w) & (y >= 0) & (y < h)
        if view.occlusion is not None:
            valid[valid] &= ~view.occlusion[y[valid], x[valid]]
        visible += valid
        outside[valid] += silhouette[y[valid], x[valid]] == 0
    return (visible >= 3) & (outside == 0)


def fit(raster, cloud, views, steps, maximum, seed, progress):
    rng = np.random.default_rng(seed)
    model = initialize(cloud)
    m = np.zeros_like(model)
    v = np.zeros_like(model)
    activity = np.zeros(len(model), np.float32)
    order = []
    initial = model.copy()
    # Limit the largest footprint in world units using the median focal length.
    bound = max(0.003, 4.0 / np.median([v.K[0, 0] for v in views]))
    losses = []
    width = views[0].rgba.shape[1]
    last_width = None
    for iteration in range(1, steps + 1):
        fraction = iteration / steps
        size = min(width, 160 if fraction < 0.20 else 288 if fraction < 0.55 else width)
        if size != last_width:
            training = [view.resized(size) for view in views]
            last_width = size
        if not order:
            order = rng.permutation(len(views)).tolist()
        view = training[order.pop()]
        _, loss, grad, active = raster.render(model, view, True)
        if not math.isfinite(loss) or not np.isfinite(grad).all():
            raise ValueError("Non-finite optimization state")
        losses.append(loss / view.rgba.size)
        activity += active
        decay = 0.06**fraction
        rates = np.array(
            [0.00032 * decay] * 3 + [0.00017 * decay] * 9 + [0.047] + [0.008] * 3 + [0.0016] * 9,
            np.float32,
        )
        rates[12:] *= 1 - 0.85 * fraction**3
        correction = math.sqrt(1 - 0.999**iteration) / (1 - 0.9**iteration)
        raster.lib.step(len(model), model, grad, m, v, rates, correction)
        if iteration % 10 == 0:
            factors = model[:, 3:12]
            factors *= np.minimum(
                1.0, bound / np.maximum(np.linalg.norm(factors, axis=1, keepdims=True), 1e-9)
            )
        if iteration % 100 == 0 and 0.07 <= fraction <= 0.72:
            mask = supported(model[:, :3], views)
            model, m, v, activity = [a[mask] for a in (model, m, v, activity)]
            model, m, v = densify(model, m, v, activity, maximum)
            if not len(model):
                raise ValueError("No supported Gaussians remain")
            activity = np.zeros(len(model), np.float32)
        if iteration % 100 == 0 or iteration == steps:
            progress(
                dict(
                    iteration=iteration,
                    points=len(model),
                    width=size,
                    mean_loss=float(np.mean(losses[-100:])),
                )
            )
    return initial, model[supported(model[:, :3], views)]
