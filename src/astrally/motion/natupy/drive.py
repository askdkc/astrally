"""Turn an animated thorax into the input of SwayModel."""

import math

from .model import GRAVITY

ARM_SWING_DEG = 62.0  # difference between the two upper arms that counts as 1


def arm_swing(left_deg, right_deg):
    """Input from upper-arm angles relative to the thorax (degrees, hanging = 0, forward = +)."""
    return max(-1.0, min(1.0, (left_deg - right_deg) / ARM_SWING_DEG))


def drive_from_poses(positions, rotations, fps, loop=False):
    """Return one nine-number drive per frame.

    positions  world position of the thorax origin (m, y up): on the midline of the trunk,
               placed so that the standing point N3 falls at SwayModel.rest["N3"]
    rotations  3x3 matrices whose columns are the body's left, up and forward axes in the world
    loop       the frame after the last one is the first one again (in-place cycle)

    Accelerations are second derivatives, so smooth captured data before calling this.
    """
    n = len(positions)
    if n != len(rotations) or n < 3 or not fps > 0:
        raise ValueError("need at least 3 frames, as many rotations as positions, and fps > 0")
    if loop:
        pad = 12
        index = [i % n for i in range(-pad, n + pad)]
        full = drive_from_poses([positions[i] for i in index], [rotations[i] for i in index], fps)
        return full[pad : pad + n]
    h = 1.0 / fps
    acc = list(
        zip(
            *(_spline_second_derivative([p[i] for p in positions], h) for i in range(3)),
            strict=False,
        )
    )
    turn = [
        [x / h for x in _rotation_vector(_relative(a, b))]
        for a, b in zip(rotations, rotations[1:], strict=False)
    ]
    omega = (
        [turn[0]]
        + [
            [(a + b) / 2 for a, b in zip(s, t, strict=False)]
            for s, t in zip(turn, turn[1:], strict=False)
        ]
        + [turn[-1]]
    )
    alpha = [
        [(b - a) / h for a, b in zip(s, t, strict=False)]
        for s, t in zip(turn, turn[1:], strict=False)
    ]
    alpha = [alpha[0]] + alpha + [alpha[-1]]
    out = []
    for a, r, w, dw in zip(acc, rotations, omega, alpha, strict=False):
        world = (-a[0], -a[1] - GRAVITY, -a[2])
        out.append([sum(r[j][i] * world[j] for j in range(3)) for i in range(3)] + w + dw)
    return out


def _relative(a, b):
    """a^T b: the rotation from frame a to frame b, seen from the body."""
    return [[sum(a[k][i] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _rotation_vector(r):
    axis = (r[2][1] - r[1][2], r[0][2] - r[2][0], r[1][0] - r[0][1])
    sine = math.sqrt(sum(t * t for t in axis)) / 2
    angle = math.atan2(sine, (r[0][0] + r[1][1] + r[2][2] - 1) / 2)
    k = 0.5 if angle < 1e-6 else angle / (2 * sine)
    return [k * t for t in axis]


def _spline_second_derivative(y, h):
    """Second derivatives of the cubic spline through y; the end frames repeat their neighbours."""
    n = len(y)
    c, d = [0.0] * n, [0.0] * n
    for i in range(1, n - 1):
        m = 4 - c[i - 1]
        c[i] = 1 / m
        d[i] = (6 * (y[i + 1] - 2 * y[i] + y[i - 1]) / (h * h) - d[i - 1]) / m
    s = [0.0] * n
    for i in range(n - 2, 0, -1):
        s[i] = d[i] - c[i] * s[i + 1]
    s[0], s[-1] = s[1], s[-2]
    return s
