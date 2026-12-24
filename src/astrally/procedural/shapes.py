"""Metric mesh construction helpers. Faces wind outward, Z points up."""

from math import cos, hypot, sin, tau

from astrally.direct import mesh_check


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def _unit(vector):
    length = hypot(*vector)
    if length < 1e-8:
        raise ValueError("coincident path endpoints")
    return tuple(value / length for value in vector)


class Mesh:
    def __init__(self):
        self.vertices = []
        self.faces = []

    def geometry(self):
        return self.vertices, self.faces

    def register(self, g, name, color, **kwargs):
        g.mesh(name, self.vertices, self.faces, color, **kwargs)
        return name

    def loft(self, rings):
        """Join convex cross sections, each CCW as seen from the end."""
        if mesh_check.loft(self.vertices, self.faces, rings):
            return
        offset = len(self.vertices)
        n = len(rings[0])
        self.faces.append(list(reversed(range(offset, offset + n))))
        for i, ring in enumerate(rings):
            base = len(self.vertices)
            self.vertices.extend(list(p) for p in ring)
            if not i:
                continue
            for j in range(n):
                a = base + j
                b = base + (j + 1) % n
                self.faces.append([a - n, b - n, b, a])
        self.faces.append(list(range(base, base + n)))

    def box(self, center, size):
        x, y, z = center
        w, d, h = (v * 0.5 for v in size)
        self.loft(
            [
                [(x - w, y - d, t), (x + w, y - d, t), (x + w, y + d, t), (x - w, y + d, t)]
                for t in (z - h, z + h)
            ]
        )

    def chamfered_box(self, center, size, bevel):
        """Cut all twelve edges inside the specified envelope, in metres."""
        if not 0 < bevel < min(size) / 2:
            raise ValueError("bevel must fit inside the smallest dimension")
        x, y, z = center
        w, d, h = (v / 2 for v in size)

        def ring(t, inset):
            a, b = w - inset, d - inset
            # Leave a small diagonal at each end so every ring has eight
            # distinct points, including the caps after fan triangulation.
            c = bevel - inset * 0.75
            return [
                (x + u, y + v, z + t)
                for u, v in (
                    (-a + c, -b),
                    (a - c, -b),
                    (a, -b + c),
                    (a, b - c),
                    (a - c, b),
                    (-a + c, b),
                    (-a, b - c),
                    (-a, -b + c),
                )
            ]

        self.loft([ring(-h, bevel), ring(-h + bevel, 0), ring(h - bevel, 0), ring(h, bevel)])

    def stem(self, a, b, r, s=None, n=8):
        axis = _unit(tuple(y - x for x, y in zip(a, b, strict=True)))
        u = _unit(_cross(axis, (0, 0, 1) if abs(axis[2]) < 0.95 else (0, 1, 0)))
        v = _cross(axis, u)
        self.loft(
            [
                [
                    [
                        center[k] + radius * (cos(tau * j / n) * u[k] + sin(tau * j / n) * v[k])
                        for k in range(3)
                    ]
                    for j in range(n)
                ]
                for center, radius in ((a, r), (b, r if s is None else s))
            ]
        )

    def crown(self, center, radius, n=6):
        x, y, z = center
        w, d, h = radius
        self.loft(
            [
                [
                    (x + w * q * cos(tau * j / n), y + d * q * sin(tau * j / n), z + t * h)
                    for j in range(n)
                ]
                for t, q in ((-0.92, 0.32), (-0.2, 1), (0.5, 0.84), (1, 0.21))
            ]
        )


def grid(xy, height, n):
    m = Mesh()
    m.vertices = [
        [x, y, height(x, y)]
        for i in range(n + 1)
        for j in range(n + 1)
        for x, y in [xy(i / n - 0.5, j / n - 0.5)]
    ]
    for i in range(n):
        for j in range(n):
            k = i * (n + 1) + j
            m.faces.extend(([k, k + n + 1, k + n + 2], [k, k + n + 2, k + 1]))
    return m
