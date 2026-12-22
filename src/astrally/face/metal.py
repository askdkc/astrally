"""Tile the projected ellipses once and composite front-to-back on Apple GPUs."""

import ctypes as ct
import time
from pathlib import Path

import numpy as np


class MetalViews:
    def __init__(self, raster):
        import mlx.core as mx

        if not mx.metal.is_available():
            raise RuntimeError("Requested Metal renderer unavailable")
        self.mx = mx
        self.tile = raster.lib.tile_lists
        f32 = np.ctypeslib.ndpointer(dtype=np.float32, flags="C_CONTIGUOUS")
        i32 = np.ctypeslib.ndpointer(dtype=np.int32, flags="C_CONTIGUOUS")
        self.tile.argtypes = [ct.c_int] * 3 + [f32] * 3 + [i32] * 2 + [ct.c_int]
        self.tile.restype = ct.c_int
        self.lift = raster.lib.lift
        self.lift.argtypes = [ct.c_int] * 3 + [f32] * 4
        self.lift.restype = None
        self.adjoint = None
        self.kernel = mx.fast.metal_kernel(
            name="actor_composite",
            input_names=["ellipse", "ranges", "order", "sizes"],
            output_names=["output"],
            source=Path(__file__).with_name("actor.metal").read_text(),
        )
        self.timings = []

    def render(self, model, view, backward=False, background=0.0):
        start = time.perf_counter()
        h, w = view.rgba.shape[:2]
        if not (
            1 <= w <= 2048
            and 1 <= h <= 2048
            and model.ndim == 2
            and model.shape[1] == 25
            and 0 < len(model) <= 500000
            and np.isfinite(model).all()
        ):
            raise ValueError("Invalid actor raster inputs")
        camera = np.r_[view.projection().ravel(), view.centre].astype("f")
        if camera.shape != (15,) or not np.isfinite(camera).all():
            raise ValueError("Invalid camera")
        ranges = np.empty(((w + 7) // 8) * ((h + 7) // 8) + 1, np.int32)
        ellipse = np.zeros((len(model), 9), "f")
        order = np.empty(len(model) * 24, np.int32)
        count = self.tile(len(model), w, h, model, camera, ellipse, ranges, order, len(order))
        if count > len(order):
            order = np.empty(count, np.int32)
            count = self.tile(len(model), w, h, model, camera, ellipse, ranges, order, len(order))
        if not 0 <= count <= len(order):
            raise ValueError("Metal tile list exceeds memory limit")
        if not count:
            if backward:
                raise ValueError("No visible training points")
            return (np.zeros((h, w, 4), "f"),)
        mx = self.mx
        packed = time.perf_counter()
        buffers = [
            mx.array(ellipse),
            mx.array(ranges),
            mx.array(order[:count]),
            mx.array([w, h], mx.uint32),
        ]
        (output,) = self.kernel(
            inputs=buffers,
            grid=(w, h, 1),
            threadgroup=(8, 8, 1),
            output_shapes=[(h, w, 4)],
            output_dtypes=[mx.float32],
        )
        if backward:
            if w % 8 or h % 8:
                raise ValueError("Metal gradient tiles require dimensions divisible by eight")
            if self.adjoint is None:
                self.adjoint = mx.fast.metal_kernel(
                    name="actor_adjoint",
                    input_names=[
                        "ellipse",
                        "ranges",
                        "order",
                        "sizes",
                        "image",
                        "truth",
                        "background",
                    ],
                    output_names=["grad"],
                    atomic_outputs=True,
                    source=Path(__file__).with_name("adjoint.metal").read_text(),
                )
            target = np.ascontiguousarray(view.rgba, dtype=np.float32)
            if target.shape != (h, w, 4):
                raise ValueError("Expected RGBA target")
            if view.occlusion is not None:
                target = target.copy()
                target[view.occlusion, 3] = -1
            (screen,) = self.adjoint(
                inputs=[*buffers, output, mx.array(target), mx.array([background], mx.float32)],
                grid=(w, h, 1),
                threadgroup=(8, 8, 1),
                output_shapes=[ellipse.shape],
                output_dtypes=[mx.float32],
                init_value=0,
            )
            gradient = np.zeros_like(model)
            self.lift(len(model), w, h, model, camera, np.array(screen), gradient)
            if not np.isfinite(gradient).all():
                raise ValueError("Non-finite gradient")
            return np.array(output), gradient
        pixels = np.array(output)
        if not np.isfinite(pixels).all():
            raise ValueError("Non-finite Metal pixels")
        self.timings.append(
            dict(
                view=view.name,
                entries=count,
                bin_ms=(packed - start) * 1000,
                total_ms=(time.perf_counter() - start) * 1000,
            )
        )
        return (pixels,)
