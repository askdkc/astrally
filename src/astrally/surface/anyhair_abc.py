"""Read only the static Ogawa layout of AnyHair standalone's UE groom exporter.

Blender 5.3 imports the curve positions but drops the uniform groom attributes.
Keep the original lock IDs and root UVs instead of inferring either from proximity.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from .groom_ir import MAX_POINTS, _check

_DATA = 1 << 63


@dataclass(frozen=True)
class Curves:
    counts: np.ndarray
    xyz_m: np.ndarray
    radii_m: np.ndarray
    ids: np.ndarray
    groups: np.ndarray
    uv: np.ndarray


class _Archive:
    def __init__(self, data):
        self.data = memoryview(data)
        _check(data[:8] == b"Ogawa\xff\0\1", "expected a finalized Ogawa v1 archive")

    def word(self, address):
        _check(address + 8 <= len(self.data), "truncated Ogawa pointer")
        return struct.unpack_from("<Q", self.data, address)[0]

    def group(self, address, count):
        _check(16 <= address < _DATA and self.word(address) == count, "unexpected Ogawa group")
        return tuple(self.word(address + 8 * (i + 1)) for i in range(count))

    def block(self, pointer):
        address = pointer - _DATA
        _check(address >= 16, "expected Ogawa data")
        end = address + 8 + self.word(address)
        _check(end <= len(self.data), "truncated Ogawa block")
        return self.data[address + 8 : end]

    def properties(self, address, names):
        """Require the exact property order and single-sample headers of this writer."""
        *values, header = self.group(address, len(names) + 1)
        raw = self.block(header)
        i = 0
        for name in names:
            _check(i + 5 <= len(raw), "truncated Alembic header")
            flags = struct.unpack_from("<I", raw, i)[0]
            i += 4
            if flags & 3:
                _check(raw[i] == 1, "expected one static sample")
                i += 1
            n = len(name)
            _check(raw[i : i + n + 1] == bytes([n]) + name.encode(), f"expected {name}")
            i += n + 1
            if (flags >> 20) & 255:
                _check(i < len(raw), "truncated Alembic metadata")
                i += 1 + raw[i]
        _check(i == len(raw), "unexpected Alembic metadata")
        return values

    def sample(self, address, dtype, *, scalar=False):
        index = self.group(address, 1 if scalar else 2)
        _check(scalar or index[1] == _DATA, "expected implicit Alembic dimensions")
        block = self.block(index[0])
        _check(len(block) > 16, "empty Alembic sample")
        return np.frombuffer(block[16:], dtype=dtype)

    def curves(self, obj, guide):
        props, _ = self.group(obj, 2)
        (geom,) = self.properties(props, [".geom"])
        _, pos, size, basis, width, params = self.properties(
            geom, [".selfBnds", "P", "nVertices", "curveBasisAndType", "width", ".arbGeomParams"]
        )
        flag, group, identity, uv, diameter, _ = self.properties(
            params,
            [
                "groom_guide",
                "groom_group_id",
                "groom_id",
                "groom_root_uv",
                "groom_width",
                "groom_color",
            ],
        )
        _check(
            self.sample(basis, "u1", scalar=True).tobytes() == b"\1\0\0\0",
            "expected open linear curves",
        )
        counts = self.sample(size, "<i4")
        n, total = len(counts), int(counts.sum())
        flags = self.sample(flag, "<i4")
        ids = self.sample(identity, "<i4")
        groups = self.sample(group, "<i4")
        roots = self.sample(uv, "<f4").reshape(-1, 2)
        xyz = self.sample(pos, "<f4").reshape(-1, 3)
        widths = self.sample(diameter, "<f4")
        _check(
            np.all(counts >= 2)
            and total <= MAX_POINTS
            and len(xyz) == len(widths) == total
            and len(roots) == len(flags) == len(ids) == len(groups) == n
            and np.all(flags == int(guide))
            and np.all(groups >= 0)
            and np.all(ids >= 0)
            and np.isfinite(roots).all()
            and np.isfinite(xyz).all()
            and np.isfinite(widths).all()
            and np.all(widths >= 0)
            and np.all(widths[np.cumsum(counts) - counts] > 0)
            and np.array_equal(widths, self.sample(width, "<f4")),
            "invalid AnyHair curve attributes",
        )
        # UE (-y, -x, z) cm -> Astrally (x, z, -y) metres. Width is diameter.
        return Curves(
            counts, xyz[:, [1, 2, 0]] * [-0.01, 0.01, 0.01], widths * 0.005, ids, groups, roots
        )

    def read(self):
        _, _, top, meta, _, _ = self.group(self.word(8), 6)
        _check(
            self.block(meta) == b"_ai_Application=AnyHair;_ai_Description=Static UE Groom (cm)",
            "expected AnyHair static UE groom (cm)",
        )
        _, groom, _ = self.group(top, 3)
        props, guides, strands, _ = self.group(groom, 4)
        (xform,) = self.properties(props, [".xform"])
        _, ops, matrix, _ = self.properties(
            xform, [".inherits", ".ops", ".vals", ".userProperties"]
        )
        _check(
            self.sample(ops, "u1", scalar=True).tolist() == [48]
            and np.array_equal(self.sample(matrix, "<f8", scalar=True), np.eye(4).ravel()),
            "unexpected groom transform",
        )
        return self.curves(guides, True), self.curves(strands, False)


def read(path):
    _check(path.stat().st_size <= 1 << 30, "AnyHair archive exceeds 1 GiB")
    return _Archive(path.read_bytes()).read()
