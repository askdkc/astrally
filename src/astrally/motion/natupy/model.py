"""Reduced-order model of breast surface displacement driven by thorax motion.

Units are SI (m, s, rad). The frame is fixed to the thorax: x = body's left, y = up, z = forward.
See docs/MODEL.md for the equations. Only the Python standard library is used.
"""

import gzip
import json
import math
from functools import cache
from operator import mul
from pathlib import Path

GRAVITY = 9.80665
VOLUMES_ML = (100.0, 200.0, 300.0, 400.0, 534.21, 635.07, 743.54, 859.93, 984.55)
MAX_VOLUME_ML = VOLUMES_ML[-1]  # one breast; there are no coefficients above this
CONDITIONS = ("none", "bra", "sports", "bikini")
POINTS = (
    "T1",
    "T2",
    "U1",
    "U2",
    "U3",
    "U4",
    "U5",
    "M1",
    "M2",
    "M3",
    "M4",
    "M5",
    "N1",
    "N2",
    "N3",
    "N4",
    "N5",
    "B2",
    "B3",
)
AT_REST = (0.0, -GRAVITY, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
_ALIASES = {"なし": "none", "ブラ": "bra", "スポブラ": "sports", "ビキニ": "bikini"}
SOFTNESS_RANGE = (1.0, 2.0)
DAMPING_RANGE = (0.25, 1.0)
_DOF = 5
_MAX_STEP = 0.002  # s, longest integration step
_REFERENCE_ML = 743.54  # this volume was identified without velocity and force terms in the readout


class NotAdultError(ValueError):
    """Raised unless the caller states that the body is an adult."""


def _dot(a, b):
    if len(a) != len(b):
        raise ValueError(f"length mismatch: {len(a)} and {len(b)}")
    return sum(map(mul, a, b))


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _saturate(x):
    """Smooth limiter: x for small x, +-1 for large x."""
    return x / math.sqrt(1.0 + x * x)


def _hinge(x, w):
    """Smooth max(x, 0) with corner width w."""
    return 0.5 * (x + math.sqrt(x * x + w * w))


def _hinge_slope(x, w):
    return 0.5 * (1.0 + x / math.sqrt(x * x + w * w))


def _lag(y, u0, u1, dt, tau):
    """First-order lag, exact for an input that is linear from u0 to u1 during dt."""
    q = dt / tau
    e = math.exp(-q)
    m = -math.expm1(-q) / q
    return [e * a + (m - e) * b + (1.0 - m) * c for a, b, c in zip(y, u0, u1, strict=False)]


@cache
def _load(volume_ml, condition):
    path = Path(__file__).with_name("data") / f"{volume_ml:g}_{condition}.json.gz"
    return json.loads(gzip.decompress(path.read_bytes()))


class _Dynamics:
    """Five coupled oscillators with twelve one-sided straps, stepped semi-implicitly."""

    def __init__(self, c):
        self.c = c
        self.center = c["center"]
        self.force, self.spin, self.spin_squared = c["force"], c["spin"], c["spin_squared"]
        self.arm, self.corner = c["arm"], c["corner"]
        self.tune(1.0, 1.0)
        self.stop_radius, self.stop_stiffness = c["stop"]["radius"], c["stop"]["stiffness"]
        self.z = [0.0] * _DOF
        self.v = [0.0] * _DOF

    def tune(self, softness, damping):
        """Divide the stiffness of tissue and straps by softness, and scale all damping."""
        c, k = self.c, 1 / math.sqrt(softness)
        self.stiffness = [[x / softness for x in row] for row in c["stiffness"]]
        self.damping = [[x * damping for x in row] for row in c["damping"]]
        self.straps = [
            (
                [x * k for x in s["direction"]],
                s["slack"],
                s["damping"] * damping,
                _hinge(-s["slack"], self.corner),
            )
            for s in c["straps"]
        ]

    def step(self, dt, drive0, drive1, arm0, arm1):
        n = max(1, math.ceil(dt / _MAX_STEP - 1e-9))
        for i in range(n):
            q = (i + 0.5) / n
            self._substep(
                dt / n,
                [a + (b - a) * q for a, b in zip(drive0, drive1, strict=False)],
                arm0 + (arm1 - arm0) * q,
            )

    def _substep(self, h, drive, arm):
        dof = range(_DOF)
        z, v = self.z, self.v
        f, w, a = drive[:3], drive[3:6], drive[6:9]
        # Specific force at the moving centre of the tissue; zero when standing still.
        r = [self.center[i] + sum(self.force[k][i] * z[k] for k in dof) for i in range(3)]
        rv = [sum(self.force[k][i] * v[k] for k in dof) for i in range(3)]
        euler, centrifugal, coriolis = _cross(a, r), _cross(w, _cross(w, r)), _cross(w, rv)
        u = [f[i] - euler[i] - centrifugal[i] - 2 * coriolis[i] for i in range(3)]
        u[1] += GRAVITY
        ww = [w[0] * w[0], w[1] * w[1], w[2] * w[2], w[0] * w[1], w[1] * w[2], w[0] * w[2]]
        g = [
            self.arm[k] * arm
            + _dot(self.spin_squared[k], ww)
            + sum(self.force[k][i] * u[i] + self.spin[k][i] * a[i] for i in range(3))
            - _dot(self.stiffness[k], z)
            for k in dof
        ]
        m = [[(1.0 if k == j else 0.0) + h * self.damping[k][j] for j in dof] for k in dof]
        for direction, slack, damping, preload in self.straps:
            stretch = _dot(direction, z) - slack
            tension = _hinge(stretch, self.corner) - preload
            hd = h * damping * _hinge_slope(stretch, self.corner)
            for k in dof:
                g[k] -= direction[k] * tension
                for j in dof:
                    m[k][j] += hd * direction[k] * direction[j]
        size = math.sqrt(_dot(z, z))
        if size > self.stop_radius:
            for k in dof:
                g[k] -= self.stop_stiffness * (size - self.stop_radius) / size * z[k]
        self.v = _solve(m, [v[k] + h * g[k] for k in dof])
        self.z = [z[k] + h * self.v[k] for k in dof]


def _solve(m, y):
    """Gaussian elimination without pivoting (m is positive definite). Overwrites its arguments."""
    n = len(y)
    for k in range(n):
        for j in range(k + 1, n):
            q = m[j][k] / m[k][k]
            for i in range(k, n):
                m[j][i] -= q * m[k][i]
            y[j] -= q * y[k]
    x = [0.0] * n
    for k in reversed(range(n)):
        x[k] = (y[k] - sum(m[k][j] * x[j] for j in range(k + 1, n))) / m[k][k]
    return x


class _History:
    """49 input features passed through three single lags and one triple lag: 196 values."""

    LAGS = (0.018, 0.075, 0.24)
    CASCADE = 0.030

    def __init__(self):
        self.last = None

    @staticmethod
    def features(d, p):
        a, b, c = _saturate(d[0] / 5), _saturate((d[1] + GRAVITY) / 5), _saturate(d[2] / 5)
        u, v, w = (_saturate(t / 2.5) for t in d[3:6])
        x, y, z = (_saturate(t / 25) for t in d[6:9])
        return [
            a,
            b,
            c,
            p,
            p * abs(p),
            p * p,
            b * abs(b),
            a * a,
            c * c,
            b * p,
            u,
            v,
            w,
            x,
            y,
            z,
            v * v,
            v * w,
            u * v,
            u * u,
            w * w,
            y * y,
            y * v,
            v * p,
            y * p,
            u * p,
            w * p,
            v * a,
            v * b,
            v * c,
            y * a,
            y * b,
            y * c,
            abs(v) * v,
            abs(y) * y,
            y * z,
            v * z,
            y * w,
            x * v,
            v * v * v,
            v * v * y,
            y * y * v,
            b * b,
            b * c,
            a * c,
            a * b,
            p * a,
            p * c,
            p * y * y,
        ]

    def step(self, dt, d, p):
        f = self.features(d, p)
        if self.last is None:
            self.single = [f] * 3
            self.triple = [f] * 3
        else:
            self.single = [
                _lag(s, self.last, f, dt, t) for s, t in zip(self.single, self.LAGS, strict=False)
            ]
            before, now, new = self.last, f, []
            for stage in self.triple:
                now, before = _lag(stage, before, now, dt, self.CASCADE), stage
                new.append(now)
            self.triple = new
        self.last = f
        return self.single[0] + self.single[1] + self.single[2] + self.triple[2]


class _Readout400Bra:
    """Extra output terms that exist only for 400 mL with a bra (identified in an earlier stage)."""

    ENERGY_LAG = 0.13

    def __init__(self, c):
        self.tau, self.level = c["memory"]["tau"], c["memory"]["level"]
        self.arm_weight = c["memory"]["arm_weight"]
        self.memory_weights, self.state_weights = c["memory_weights"], c["state_weights"]
        self.vertical, self.vertical_level = c["vertical"], c["vertical_level"]
        self.soften = c["vertical_soften"]
        self.last = None

    def step(self, dt, d, p, z, v, xyz):
        x = [p, d[0], d[1] + GRAVITY, d[2], d[6] * 0.1, d[7] * 0.1, d[8] * 0.1]
        energy = _dot(x[1:], x[1:]) + self.arm_weight * p * p
        if self.last is None:
            self.energy, self.lags = energy, [x] * 3
        else:
            last_x, last_energy = self.last
            self.energy = _lag([self.energy], [last_energy], [energy], dt, self.ENERGY_LAG)[0]
            self.lags = [
                _lag(s, last_x, x, dt, t) for s, t in zip(self.lags, self.tau, strict=False)
            ]
        self.last = (x, energy)
        q, (a, b, c) = self.energy, self.lags

        # 1. Arm swing and slow inputs, faded out for vigorous motion.
        gate = 1 / (1 + max(0.0, q) / self.level**2)
        arm = [a[0], b[0], c[0], p - a[0]]
        f = arm + [s[0] * abs(s[0]) for s in self.lags] + [s[0] ** 2 for s in self.lags]
        f += [gate * t for t in arm] + [gate * t * 0.1 for s in (a, b) for t in s[1:]]
        out = [t + 0.001 * _dot(f, row) for t, row in zip(xyz, self.memory_weights, strict=False)]
        # 2. For gentle motion the vertical response becomes a scaled copy of the base model.
        weight = 1 / (1 + (max(0.0, q) / self.vertical_level**2) ** 2)
        for i, slope in enumerate(self.vertical):
            k = 3 * i + 1
            out[k] += weight * ((1 + slope) * xyz[k] - out[k])
        # 3. State-dependent terms.
        f = [_saturate(t / 0.009) for t in z] + [_saturate(t / 0.28) for t in v]
        f += [p, a[0], b[0], c[0], abs(p) * p, p * p] + [0.1 * t for s in (a, b) for t in s[1:]]
        out = [t + 0.001 * _dot(row, f) for t, row in zip(out, self.state_weights, strict=False)]
        ratio = 1 - self.soften / (1 + (q / 16) ** 2)
        return [t * ratio if i % 3 == 1 else t for i, t in enumerate(out)]


class SwayModel:
    """Displacement of 19 surface points on one breast of an adult body.

    volume_ml  volume of one breast in mL: one of VOLUMES_ML, at most 984.55
    condition  "none", "bra", "sports" or "bikini"
    adult      must be True. The model describes, and may only be attached to, adult bodies.
    side       "L" or "R". Everything was identified on the left; "R" is its exact mirror image.
    softness   1 (standard) to 2. Larger = softer tissue and looser support = stronger sway
    damping    1 (standard) down to 0.25. Smaller = the sway lasts longer

    softness and damping are for stronger, more expressive motion. Only the standard values were
    compared with finite element analysis.
    """

    def __init__(self, volume_ml, condition, *, adult=False, side="L", softness=1.0, damping=1.0):
        if adult is not True:
            raise NotAdultError("This model is for adult bodies only. Pass adult=True to confirm.")
        condition = _ALIASES.get(condition, condition)
        if condition not in CONDITIONS:
            raise ValueError(f"condition must be one of {CONDITIONS}: {condition!r}")
        if volume_ml not in VOLUMES_ML:
            raise ValueError(
                f"volume_ml must be one of {VOLUMES_ML} (one breast, largest {MAX_VOLUME_ML} mL): "
                f"{volume_ml!r}"
            )
        if side not in ("L", "R"):
            raise ValueError(f"side must be 'L' or 'R': {side!r}")
        self.volume_ml, self.condition, self.side = float(volume_ml), condition, side
        self._c = _load(self.volume_ml, condition)
        self._sign = 1.0 if side == "L" else -1.0
        self._points = [self._c["readout"]["points"][k] for k in POINTS]
        self.rest = {
            k: (self._sign * p["rest"][0], p["rest"][1], p["rest"][2])
            for k, p in zip(POINTS, self._points, strict=False)
        }
        self.tune(softness=softness, damping=damping)
        self.reset()

    def tune(self, *, softness=None, damping=None):
        """Change softness and/or damping. This may be done in the middle of a motion."""
        new = [
            self.softness if softness is None else softness,
            self.damping if damping is None else damping,
        ]
        for name, x, (low, high) in zip(
            ("softness", "damping"), new, (SOFTNESS_RANGE, DAMPING_RANGE), strict=False
        ):
            if not low <= x <= high:
                raise ValueError(f"{name} must be within {low:g} to {high:g}: {x!r}")
        self.softness, self.damping = map(float, new)
        if hasattr(self, "_dynamics"):
            self._dynamics.tune(self.softness, self.damping)

    def reset(self):
        """Return to standing still. Call this before an unrelated motion."""
        self._dynamics = _Dynamics(self._c["dynamics"])
        self._dynamics.tune(self.softness, self.damping)
        self._history = _History()
        self._extra = _Readout400Bra(self._c["readout400"]) if "readout400" in self._c else None
        self._force = [0.0] * 3
        self._last = None

    def step(self, dt, drive, arm=0.0):
        """Advance dt seconds and return {point: (x, y, z)}, displacement from rest, in metres.

        drive  nine numbers in the thorax frame: specific force = gravity - acceleration (m/s^2),
               angular velocity (rad/s), angular acceleration (rad/s^2). Standing still is AT_REST.
        arm    arm swing, -1 to 1 (see natupy.arm_swing)
        The input is taken as linear between calls. The first call only sets the starting input.
        """
        d = [float(x) for x in drive]
        p = float(arm)
        if len(d) != 9 or not dt > 0 or not all(map(math.isfinite, [dt, p, *d])):
            raise ValueError("step() needs dt > 0 and nine finite drive values")
        if abs(p) > 1.00001:
            raise ValueError(f"arm must be within -1 to 1: {arm!r}")
        if self.side == "R":
            d, p = [-d[0], d[1], d[2], d[3], -d[4], -d[5], d[6], -d[7], -d[8]], -p
        if self._last is not None:
            d0, p0 = self._last
            self._dynamics.step(dt, d0, d, p0, p)
            if self.volume_ml != _REFERENCE_ML:
                self._force = _lag(
                    self._force, self._force_at_rest(d0), self._force_at_rest(d), dt, 0.015
                )
        self._last = (d, p)
        out = self._read(p)
        if self._extra:
            out = self._extra.step(dt, d, p, self._dynamics.z, self._dynamics.v, out)
        history, cap = self._history.step(dt, d, p), self._c["history"]["cap_mm"]
        out = [
            x + 0.001 * max(-cap, min(cap, _dot(row, history)))
            for x, row in zip(out, self._c["history"]["weights"], strict=False)
        ]
        return {
            k: (self._sign * out[3 * i], out[3 * i + 1], out[3 * i + 2])
            for i, k in enumerate(POINTS)
        }

    def positions(self, displacement):
        """Add a displacement returned by step() to the standing shape."""
        return {
            k: tuple(a + b for a, b in zip(self.rest[k], displacement[k], strict=False))
            for k in POINTS
        }

    def _force_at_rest(self, d):
        r, w = self._dynamics.center, d[3:6]
        euler, centrifugal = _cross(d[6:9], r), _cross(w, _cross(w, r))
        return [d[i] - euler[i] - centrifugal[i] + (GRAVITY if i == 1 else 0.0) for i in range(3)]

    def _read(self, p):
        z, limit = self._dynamics.z, self._c["readout"]["bend_limit"]
        bent = [t / math.sqrt(1 + (t / limit) ** 2) for t in z]
        f = z + [p] + [bent[i] * bent[j] for i in range(_DOF) for j in range(i, _DOF)]
        if self.volume_ml != _REFERENCE_ML:
            f += [p * abs(p), p * p] + [t / math.sqrt(1 + (t / 0.9) ** 2) for t in self._dynamics.v]
            f += [t / math.sqrt(1 + (t / 23) ** 2) for t in self._force]
        out = []
        for point in self._points:
            d = [_dot(f, row) for row in point["weights"]]
            size, cap = math.sqrt(_dot(d, d)), point["limit"]
            if size > cap:  # smooth safety limit, never more than 1.5 * cap
                d = [
                    t * (cap + 0.5 * cap * (1 - math.exp(-(size - cap) / (0.5 * cap)))) / size
                    for t in d
                ]
            out += d
        return out
