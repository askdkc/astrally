"""Stateful position-based cloth on the existing open U/V simulation grid.

No Blender dependency. Positions are metres, time is seconds, and damage
is stored on *material edges*, independent of the render tessellation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

if __package__:
    from . import fiber_native, fibers
else:  # standalone Blender worker
    import fiber_native
    import fibers

FULL = 1_000_000


@dataclass(frozen=True)
class Response:
    """Artist controls, not measurements or Blender Cloth coefficients."""

    warp_limit: float = 0.55
    weft_limit: float = 0.45
    fatigue_per_s: float = 0.35
    tension: float = 0.78
    shear: float = 0.32
    bend: float = 0.09
    drag_per_s: float = 6.0
    iterations: int = 5

    def __post_init__(self):
        for key, x in vars(self).items():
            if type(x) not in (int, float) or not 0 <= x <= 100:
                raise ValueError(f"invalid fabric response {key}")
        if min(self.warp_limit, self.weft_limit) < 0.001:
            raise ValueError("positive strain limits required")
        if max(self.tension, self.shear, self.bend) > 1:
            raise ValueError("constraint gains must be in [0,1]")
        if type(self.iterations) is not int or not 1 <= self.iterations <= 32:
            raise ValueError("expected 1 to 32 iterations")


def _vector(value, size=3):
    a = np.asarray(value, float)
    if a.shape != (size,) or not np.isfinite(a).all() or np.abs(a).max() > 1e4:
        raise ValueError("invalid fabric vector")
    return a


def _uv(value):
    uv = _vector(value, 2)
    if np.any((uv < 0) | (uv > 1)):
        raise ValueError("UV outside the panel")
    return uv


def _length(v):
    return np.sqrt(np.einsum("...i,...i->...", v, v))


class Fabric:
    def __init__(self, job, response=Response(), backend="numpy"):
        if backend not in ("numpy", "lispect"):
            raise ValueError("unknown fabric backend")
        self.native = fiber_native.library() if backend == "lispect" else None
        self.response = response
        panel = job["panel"]
        control = np.asarray(panel["control_grid_m"], float)
        self.uv = fibers.uv_grid(control.shape, panel["simulation_refine"])
        self.rest = fibers.position(control, self.uv, True)
        self.rows, self.cols = self.uv.shape[:2]
        edge = panel["pinned_edge"]
        self.pins = self.uv[..., "uv".index(edge[0])] == int(edge[1])
        a, b = self.rest[:-1, :-1], self.rest[:-1, 1:]
        c, d = self.rest[1:, 1:], self.rest[1:, :-1]
        areas = np.array([_length(np.cross(b - a, c - a)), _length(np.cross(c - a, d - a))]) / 2
        if not np.isfinite(areas).all() or areas.min() <= 1e-14:
            raise ValueError("degenerate rest panel")
        self.mass_kg = float(areas.sum() * job["properties"]["areal_density"])
        self.weights = (~self.pins).astype(float).ravel() * self.pins.size / self.mass_kg
        self.contact = None
        self._links()
        self.reset()

    def _links(self):
        # Structural links, two shear diagonals, then second-neighbour bending.
        index = np.arange(self.pins.size, dtype=np.int32).reshape(self.pins.shape)
        groups = [
            (index[:, :-1], index[:, 1:]),
            (index[:-1], index[1:]),
            (index[:-1, :-1], index[1:, 1:]),
            (index[:-1, 1:], index[1:, :-1]),
            (index[:, :-2], index[:, 2:]),
            (index[:-2], index[2:]),
        ]
        self.nu = groups[0][0].size
        self.count = self.nu + groups[1][0].size
        pairs = []
        colors = []
        for k, (a, b) in enumerate(groups):
            pairs.append(np.column_stack((a.ravel(), b.ravel())))
            # Constraints in one colour never share a particle.
            axis = 1 if k in (0, 4) else 0
            colors.append((np.indices(a.shape)[axis] // (2 if k >= 4 else 1) % 2 + 2 * k).ravel())
        pairs = np.concatenate(pairs)
        colors = np.concatenate(colors)
        self.order = np.argsort(colors, kind="stable")
        self.blocks = [
            s
            for s in np.split(self.order, np.searchsorted(colors[self.order], np.arange(1, 12)))
            if s.size
        ]
        self.pairs = pairs[self.order]
        p, q = self.pairs.T
        xyz = self.rest.reshape(-1, 3)
        self.length = _length(xyz[p] - xyz[q])
        self.structural = pairs[: self.count]
        self.edges = self.structural.T
        a, b = self.edges
        self.rest_length = _length(xyz[a] - xyz[b])
        uv = self.uv.reshape(-1, 2)
        self.edge_uv = (uv[a] + uv[b]) / 2
        self.limit = np.full(self.count, self.response.weft_limit, float)
        self.limit[: self.nu] = self.response.warp_limit

    def reset(self):
        self.steps = 0
        if self.contact is not None:
            self.contact.reset()
        self.xyz = self.rest.copy(order="C")
        self.velocity = np.zeros_like(self.xyz)
        self.damage = np.zeros(self.count, np.int64)
        self.strain = np.zeros(self.count)

    def vertex(self, uv):
        u, v = np.rint(_uv(uv) * [self.cols - 1, self.rows - 1]).astype(int)
        return int(v), int(u)

    def _split(self, values):
        return (values[: self.nu].reshape(self.rows, -1), values[self.nu :].reshape(-1, self.cols))

    def cell_fields(self):
        """Warp/weft failure, normalized wear, stretch and compression per cell."""
        u, v = self._split(self.damage)
        warp = np.maximum(u[:-1], u[1:])
        weft = np.maximum(v[:, :-1], v[:, 1:])
        a, b = self._split(self.strain)
        strains = np.stack((a[:-1], a[1:], b[:, :-1], b[:, 1:]))
        return dict(
            warp=warp == FULL,
            weft=weft == FULL,
            wear=np.maximum(warp, weft) / FULL,
            strain=np.maximum(strains.max(axis=0), 0),
            compression=np.maximum(-strains.min(axis=0), 0),
        )

    def split_cells(self):
        """Identify cells whose UV interpolation would bridge disconnected pieces."""
        if not np.any(self.damage == FULL):
            return np.zeros((self.rows - 1, self.cols - 1), dtype=bool)
        a, b = self.edges[:, self.damage != FULL]
        labels = np.arange(self.pins.size, dtype=np.int32)
        # Hook each higher component to its lowest neighbour, then compress paths.
        while True:
            left, right = labels[a], labels[b]
            changed = left != right
            if not changed.any():
                break
            left, right = left[changed], right[changed]
            np.minimum.at(labels, np.maximum(left, right), np.minimum(left, right))
            while not np.array_equal(labels, labels[labels]):
                labels = labels[labels]
        grid = labels.reshape(self.pins.shape)
        corner = grid[:-1, :-1]
        return (corner != grid[1:, :-1]) | (corner != grid[:-1, 1:]) | (corner != grid[1:, 1:])

    def _measure(self, x):
        a, b = self.edges
        return _length(x[a] - x[b]) / self.rest_length - 1

    def _damage(self, strain, dt, abrasion):
        load = np.clip(strain / self.limit, 0, 1)
        # Below 25% of the tensile limit the material recovers elastically.
        fatigue = self.response.fatigue_per_s * dt * (np.maximum(load - 0.25, 0) / 0.75) ** 2
        load = np.rint(load * FULL).astype(np.int64)
        fatigue = np.rint(np.minimum(fatigue, 1) * FULL).astype(np.int64)
        if self.native:
            if self.native.update_damage(self.count, self.damage, load, fatigue, abrasion):
                raise RuntimeError("Lispect rejected the damage transition")
        else:
            snapped = self.damage + load >= FULL
            self.damage[:] = np.minimum(FULL, self.damage + fatigue + abrasion)
            self.damage[snapped] = FULL

    def _accumulate(self, x, dt, abrasion, prior, peak, before=None):
        """Update once per step from peak strain, returning newly failed links."""
        if self.native:
            count = self.native.evaluate_edges(
                self.count,
                x,
                self.structural,
                self.rest_length,
                self.limit,
                self.response.fatigue_per_s * dt,
                abrasion,
                prior,
                self.damage,
                peak,
                x if before is None else before,
                before is not None,
            )
            if count < 0:
                raise RuntimeError("Lispect rejected the contact damage transition")
            return count
        previously = np.count_nonzero(self.damage == FULL)
        strain = self._measure(x)
        if before is not None:
            strain[strain <= self._measure(before)] = 0
        np.maximum(peak, strain, out=peak)
        self.damage[:] = prior
        self._damage(peak, dt, abrasion)
        return int(np.count_nonzero(self.damage == FULL) - previously)

    def _gains(self):
        u, v = self._split(1 - self.damage / FULL)
        # Neither shear nor bend may provide a hidden spring across a cut.
        shear = np.minimum(np.minimum(u[:-1], u[1:]), np.minimum(v[:, :-1], v[:, 1:]))
        bend_u = np.minimum(u[:, :-1], u[:, 1:])
        bend_v = np.minimum(v[:-1], v[1:])
        r = self.response
        gains = (
            u * r.tension,
            v * r.tension,
            shear * r.shear,
            shear * r.shear,
            bend_u * r.bend,
            bend_v * r.bend,
        )
        return np.concatenate([g.ravel() for g in gains])[self.order]

    def _solve(self, x, weights):
        gain = self._gains()
        if self.native:
            self.native.project_links(
                len(gain), self.response.iterations, x, self.pairs, self.length, gain, weights
            )
            return
        for _ in range(self.response.iterations):
            start = 0
            for block in self.blocks:
                s = slice(start, start + len(block))
                start = s.stop
                a, b = self.pairs[s].T
                delta = x[b] - x[a]
                dist = _length(delta)
                w = weights[a] + weights[b]
                scale = (
                    (dist - self.length[s])
                    * gain[s]
                    / (np.maximum(dist, 1e-15) * np.where(w, w, 1))
                )
                delta *= scale[:, None]
                x[a] += weights[a, None] * delta
                x[b] -= weights[b, None] * delta

    def step(
        self,
        dt,
        *,
        acceleration=(0, 0, 0),
        grip_uv=None,
        offset_m=(0, 0, 0),
        brush_uv=None,
        radius_uv=0.05,
        abrasion_per_s=0.0,
        cut=False,
        axis="both",
        inner_offset_m=None,
    ):
        """Advance one fixed step. Grip offsets are absolute relative to rest."""
        if not 0 < dt <= 1 / 30 or not 0 < radius_uv <= 2 or not 0 <= abrasion_per_s <= 1e4:
            raise ValueError("invalid time step or brush settings")
        if axis not in ("warp", "weft", "both") or ((cut or abrasion_per_s) and brush_uv is None):
            raise ValueError("invalid brush axis or missing brush position")
        acceleration = _vector(acceleration)
        if inner_offset_m is not None:
            if self.contact is None:
                raise ValueError("inner_offset_m needs ThreadFit contact")
            inner_offset_m = _vector(inner_offset_m).astype(np.float32)
        abrasion = np.zeros(self.count, np.int64)
        if brush_uv is not None:
            dist = _length(self.edge_uv - _uv(brush_uv)) / radius_uv
            if cut:
                abrasion[dist <= 1] = FULL
            else:
                rate = abrasion_per_s * dt * np.maximum(1 - dist**2, 0)
                abrasion[:] = np.rint(FULL * np.minimum(1, rate))
            if axis == "warp":
                abrasion[self.nu :] = 0
            elif axis == "weft":
                abrasion[: self.nu] = 0
        weights = self.weights.copy()
        x = self.xyz + self.velocity * (dt * np.exp(-self.response.drag_per_s * dt))
        x += acceleration * dt**2
        x[self.pins] = self.rest[self.pins]
        if grip_uv is not None:
            pin = self.vertex(grip_uv)
            if self.pins[pin]:
                raise ValueError("cannot grab a pinned vertex")
            weights.reshape(self.pins.shape)[pin] = 0
            x[pin] = self.rest[pin] + _vector(offset_m)
        flat = x.reshape(-1, 3)
        if self.contact is None:
            self._damage(self._measure(flat), dt, abrasion)
            self._solve(flat, weights)
        else:
            self.contact.solve(self, flat, weights, dt, abrasion, self.steps, inner_offset_m)
        self.steps += 1
        self.strain = self._measure(flat)
        self.velocity = (x - self.xyz) / dt
        self.xyz = x
        return self.xyz


class ThreadCuts:
    """Precompute segment/cell intersections once, including long stitches."""

    def __init__(self, batch, shape):
        self.batch = batch
        h, w = shape
        uv = batch.uv * [w, h]
        n, m = uv.shape[:2]
        # Split the parameter interval of every segment at U and V grid lines.
        # Only store the traversed cells. Clipping removes whole control spans.
        a = uv[:, :-1].reshape(-1, 2)
        b = uv[:, 1:].reshape(-1, 2)
        delta = b - a
        events = [np.arange(len(a), dtype=float)]
        budget = fibers.MAX_POINTS * 4 - len(a)
        for axis in (0, 1):
            lo = np.floor(np.minimum(a[:, axis], b[:, axis])).astype(int)
            hi = np.ceil(np.maximum(a[:, axis], b[:, axis])).astype(int)
            count = np.maximum(hi - lo - 1, 0)
            budget -= int(count.sum())
            if budget < 0:
                raise ValueError("too many thread/cell crossings")
            seg = np.repeat(np.arange(len(a)), count)
            line = lo[seg] + 1 + np.arange(len(seg)) - (count.cumsum() - count)[seg]
            events.append(seg + (line - a[seg, axis]) / delta[seg, axis])
        start = np.sort(np.concatenate(events))
        end = np.r_[start[1:], len(a)]
        mid = (start + end)[end - start > 1e-10] / 2
        self.segments = mid.astype(int)
        xy = a[self.segments] + (mid - self.segments)[:, None] * delta[self.segments]
        i, j = np.minimum(xy.astype(int), [w - 1, h - 1]).T
        self.cells = j * w + i
        self.shape = n, m

    def fragments(self, fields):
        """Return lengths, parent IDs, original point indices and frayed tip lift."""
        b = self.batch
        n, m = self.shape
        mask = fields.get(b.role.lower())
        if mask is None:
            mask = fields["warp"] | fields["weft"]
        elif "split" in fields:
            mask = mask | fields["split"]
        live = np.ones(n * (m - 1), bool)
        live[self.segments[mask.ravel()[self.cells]]] = False
        live = live.reshape(n, m - 1)
        if b.role == "Fuzz":
            # A severed hair has no anchored second half.
            live = np.logical_and.accumulate(live, axis=1)
        starts = np.flatnonzero(live & ~np.pad(live[:, :-1], ((0, 0), (1, 0))))
        ends = np.flatnonzero(live & ~np.pad(live[:, 1:], ((0, 0), (0, 1))))
        if b.role in ("Warp", "Weft", "Loops"):
            # Stable per-ply recoil in control spans. Short remnants stay attached.
            rows = starts // (m - 1)
            cap = np.minimum((ends - starts) // 3, 14)
            starts += np.where(starts % (m - 1) > 0, (rows * 37 + 7) % (cap + 1), 0)
            ends -= np.where(ends % (m - 1) < m - 2, (rows * 53 + 1) % (cap + 1), 0)
        parent, first = np.divmod(starts, m - 1)
        sizes = ends - starts + 2
        begin = parent * m + first
        idx = np.arange(sizes.sum()) + np.repeat(begin - (sizes.cumsum() - sizes), sizes)
        lift = b.lift_m.ravel()[idx].copy()
        tips = sizes.cumsum()
        # Raise only broken ends. Preserve the authored ply path and tip taper elsewhere.
        for at in ((tips - sizes)[first > 0], (tips - 1)[first + sizes < m]):
            lift[at] += b.radius_m.ravel()[idx[at]] * (2 + idx[at] % 5)
        return sizes, b.ids[parent], idx, lift


def controls(session):
    """Expand authored controls for both interactive playback and batch capture."""
    frames = np.arange(1, session["frames"] + 1)
    offsets = np.zeros((len(frames), 3))
    if session["grip"]:
        times = [k["frame"] for k in session["grip"]]
        for axis, values in enumerate(zip(*(k["offset_m"] for k in session["grip"]), strict=True)):
            offsets[:, axis] = np.interp(frames, times, values)
    brushes = [{} for _ in frames]
    for b in session["brushes"]:
        for frame in range(b["start"] - 1, b["end"]):
            brushes[frame] = dict(
                brush_uv=b["uv"],
                radius_uv=b["radius_uv"],
                axis=b["axis"],
                cut=b["cut"],
                abrasion_per_s=b["abrasion_per_s"],
            )
    for offset, brush in zip(offsets, brushes, strict=True):
        yield dict(
            grip_uv=session["grip_uv"],
            offset_m=offset,
            acceleration=session["acceleration"],
            **brush,
        )


def rim_uv(removed):
    """Relax only internal tear contours in material space, leaving seams fixed."""
    h, w = removed.shape
    uv = fibers.uv_grid((h + 1, w + 1), 1)
    # Each step is bounded relative to the original UV. At a diagonal
    # intersection there is no unique tangent, so keep that vertex fixed.
    horizontal = removed[1:] != removed[:-1]
    vertical = removed[:, 1:] != removed[:, :-1]
    sides = (horizontal[:, :-1], horizontal[:, 1:], vertical[:-1], vertical[1:])
    degree = np.sum(sides, axis=0)
    corners = np.nonzero(degree == 2)
    y, x = (axis + 1 for axis in corners)
    if not len(x):
        return uv
    dx = np.array([-1, 1, 0, 0])
    dy = np.array([0, 0, -1, 1])
    choices = np.nonzero(np.stack([s[corners] for s in sides], axis=1))[1].reshape(-1, 2)
    original = uv[y, x]
    # Less than a quarter cell per component keeps every grid triangle
    # positively oriented, including opposing one-cell-wide tear boundaries.
    limit = 0.24 / np.array([w, h])
    for _ in range(3):
        neighbors = uv[y[:, None] + dy[choices], x[:, None] + dx[choices]]
        relaxed = 0.4 * uv[y, x] + 0.6 * neighbors.mean(axis=1)
        uv[y, x] = original + np.clip(relaxed - original, -limit, limit)
    return uv
