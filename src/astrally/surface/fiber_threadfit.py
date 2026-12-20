"""Directional contact on the surviving simulation cells of a live textile."""

import sys
from contextlib import ExitStack
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

if __package__:
    from astrally.costume import threadfit
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "costume"))
    import threadfit


@cache
def engine(upstream):
    with TemporaryDirectory(prefix="astrally-contact-") as tmp:
        return threadfit.load_engine(threadfit.compile_engine(upstream, Path(tmp)))


def triangles(shape):
    """The fixed diagonal and vertex order used by the Blender Simulation object."""
    h, w = shape
    a = np.arange(h * w, dtype=np.int32).reshape(shape)[:-1, :-1].ravel()
    return np.stack((a, a + 1, a + w + 1, a, a + w + 1, a + w), axis=1).reshape(-1, 2, 3)


def read_binding(path, fabric, frames, gap, search):
    if not (0 < gap <= 0.25 and 0 < search <= 1):
        raise ValueError("expected ThreadFit gap in (0,0.25] and search in (0,1] metres")
    shot = threadfit.read_shot(path)
    if len(shot["frame_ids"]) not in (1, frames):
        raise ValueError("ThreadFit requires one static sample or one sample per live step")
    rest = fabric.rest.reshape(-1, 3)
    if shot["outer_xyz"][0].shape != rest.shape or not np.allclose(
        shot["outer_xyz"][0], rest.astype(np.float32), atol=2e-6, rtol=0
    ):
        raise ValueError("ThreadFit outer rest positions must match the simulation grid")

    def ordered(t):
        t = np.sort(t, axis=1)
        return t[np.lexsort(t.T)]

    expected = triangles(fabric.pins.shape).reshape(-1, 3)
    if not np.array_equal(ordered(shot["outer_tri"]), ordered(expected)):
        raise ValueError("ThreadFit outer triangles must match the panel diagonal and vertex IDs")
    # Subsequent outer positions come from the live solver. Drop the unused clip.
    shot["outer_xyz"] = shot["outer_xyz"][:1].copy()
    return shot


class Contact:
    """Keep one native pair until new damage changes the active triangle set."""

    def __init__(self, fabric, path, upstream, frames, gap, search):
        self.shot = read_binding(path, fabric, frames, gap, search)
        self.engine = engine(Path(upstream).resolve())
        self.settings = (gap, search, 1.0, 4, 4)
        self.grid = fabric.pins.shape
        self.cells = triangles(self.grid)
        self.keep = np.empty(len(self.cells), dtype=bool)
        self.previous = None
        self.mobility = np.empty_like(self.shot["mobility"])
        self.outer = np.empty_like(self.shot["outer_xyz"][0])
        self.out = np.empty_like(self.outer)
        self.residual = np.empty_like(self.outer)
        self.before = np.empty(self.outer.shape, dtype=np.float64)
        self.predicted = np.empty_like(self.before)
        self.prior = np.empty_like(fabric.damage)
        self.peak = np.empty_like(fabric.limit)
        self.stack = ExitStack()
        self.reset()

    def close(self):
        self.stack.close()
        self.previous = None
        self.handle = None
        self.dirty = True

    def reset(self):
        self.close()
        self.index = 0
        self.inner = self.shot["inner_xyz"][0]
        self.rebuilds = 0
        self.last = {}

    def _rebuild(self, fabric):
        if fabric.native:
            if fabric.native.contact_cells(fabric.rows, fabric.cols, fabric.damage, self.keep):
                raise RuntimeError("Lispect rejected the contact mask")
        else:
            u, v = fabric._split(fabric.damage == 1_000_000)
            self.keep[:] = ~(u[1:] | u[:-1] | v[:, 1:] | v[:, :-1]).ravel()
        if self.previous is not None and np.array_equal(self.keep, self.previous):
            self.dirty = False
            return
        self.close()
        self.previous = self.keep.copy()
        visible = self.cells[self.keep].reshape(-1, 3)
        self.active_faces = len(visible)
        if self.active_faces:
            config = dict(self.shot, outer_tri=visible)
            self.handle = self.stack.enter_context(threadfit.pair(self.engine, config))
        self.dirty = False
        self.rebuilds += 1

    def _project(self, xyz, out):
        stats = threadfit.project(
            self.engine,
            self.handle,
            self.inner,
            xyz,
            self.shot["escape_xyz"][self.index],
            self.mobility,
            self.settings,
            out,
        )
        if stats.degenerate or not np.isfinite(out).all():
            raise ValueError(f"degenerate ThreadFit contact at frame {self.frame}")
        return stats

    @property
    def frame(self):
        return int(self.shot["frame_ids"][self.index])

    def solve(self, fabric, x, weights, dt, abrasion, step, offset):
        """Re-solve the same prediction if contact ruptures a link. Never double-age it."""
        if x.shape != self.outer.shape or fabric.pins.shape != self.grid:
            raise ValueError("ThreadFit binding does not match the simulation grid")
        old_index, old_inner = self.index, self.inner
        self.index = min(step, len(self.shot["frame_ids"]) - 1)
        self.inner = self.shot["inner_xyz"][self.index]
        if offset is not None:
            self.inner = self.inner + offset
        np.multiply(self.shot["mobility"], weights != 0, out=self.mobility)
        self.predicted[:] = x
        self.prior[:] = fabric.damage
        self.peak.fill(0)
        try:
            breaks = fabric._accumulate(x, dt, abrasion, self.prior, self.peak)
            self.dirty |= bool(breaks)
            induced = 0
            for attempt in range(16):
                if self.dirty:
                    self._rebuild(fabric)
                if attempt:
                    x[:] = self.predicted
                fabric._solve(x, weights)
                moved = 0
                demand = push = 0.0
                if self.handle is not None:
                    self.outer[:] = x
                    stats = self._project(self.outer, self.out)
                    moved, push = stats.moved, float(stats.max_push)
                    after = stats
                    if moved:
                        # Apply the float32 correction only. Do not round unaffected points.
                        self.before[:] = x
                        x += self.out - self.outer
                        new = fabric._accumulate(
                            x, dt, abrasion, self.prior, self.peak, self.before
                        )
                        if new:
                            induced += new
                            self.dirty = True
                            continue
                        self.outer[:] = x
                        after = self._project(self.outer, self.residual)
                    demand = float(after.max_demand)
                    if after.blocked or demand > 2e-6:
                        raise ValueError(f"unresolved ThreadFit contact at frame {self.frame}")
                self.last = dict(
                    frame=self.frame,
                    moved=moved,
                    max_push_m=push,
                    residual_m=demand,
                    contact_breaks=induced,
                    active_triangles=self.active_faces,
                    solves=attempt + 1,
                )
                return
            raise ValueError(f"ThreadFit fracture did not settle at frame {self.frame}")
        except Exception:
            fabric.damage[:] = self.prior
            self.index, self.inner = old_index, old_inner
            self.close()
            raise
