"""File and mesh interchange for Sculta's centred box primitive."""

import re
import subprocess
from collections import Counter
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import numpy as np

from astrally import lispect
from astrally.export.scene_transfer import pack_glb

PROGRAM = Path(__file__).parent / "production" / "sculta_box.lisp"
ENGINE = "Lispect Sculta box"
_DIM = rb"[0-9]{1,2}(?:\.[0-9]{1,6})?"
_BOX = re.compile(
    rb"([A-Za-z][A-Za-z_0-9]{0,63}) *= *box\( *(" + _DIM + rb") *, *(" + _DIM
    + rb") *, *(" + _DIM + rb") *\) *"
)
_TRIANGLE = [0, 1, 2, 0, 2, 3]
_TAGS = dict.fromkeys(("top", "bottom", "front", "back", "left", "right"), 1)


def parse(source):
    """Recognise the portable box grammar, delegating all other Sculta syntax."""
    if len(source) > 64 * 1024:
        return None
    boxes = {}
    for line in source.splitlines():
        line = line.strip(b" ")
        if not line:
            continue
        row = _BOX.fullmatch(line)
        if row is None or len(boxes) >= 128:
            return None
        name = row[1].decode("ascii")
        dims = tuple(int(Decimal(value.decode("ascii")) * 1_000_000) for value in row.groups()[1:])
        if name in boxes or any(not 100 <= dim <= 10_000_000 for dim in dims):
            return None
        boxes[name] = dims
    return boxes or None


def executable():
    return lispect.native_policy(PROGRAM)


@lru_cache(maxsize=128)
def _box(binary, dims, timeout):
    result = subprocess.run(
        [binary, *(str(dim) for dim in dims)],
        env={"PATH": ""},
        capture_output=True,
        encoding="ascii",
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise ValueError("Lispect rejected the box: " + result.stderr[-1000:])
    rows = [list(map(int, line.split())) for line in result.stdout.splitlines()]
    if len(rows) != 14 or any(len(row) != (3 if i < 8 else 4) for i, row in enumerate(rows)):
        raise ValueError("Incomplete Lispect box")
    vertices = np.asarray(rows[:8], dtype=np.float64) / 2_000_000
    faces = np.asarray(rows[8:], dtype=np.int64)
    if np.any(faces < 0) or np.any(faces >= 8) or len(np.unique(vertices, axis=0)) != 8:
        raise ValueError("Invalid Lispect box indices or vertices")
    return vertices, faces


def _measure(vertices, faces):
    lo, hi = vertices.min(0), vertices.max(0)
    sides = Counter(
        (int(a), int(b))
        for face in faces
        for a, b in zip(face, np.roll(face, -1), strict=True)
    )
    points = vertices[faces[:, _TRIANGLE].reshape(-1, 3)]
    crosses = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    length = np.linalg.norm(crosses, axis=1)
    volume = float((np.einsum("ij,ij->i", points[:, 0], crosses)).sum() / 6)
    if len(sides) != 24 or any(n != 1 or sides[b, a] != 1 for (a, b), n in sides.items()):
        raise ValueError("Lispect box is not a watertight consistently wound solid")
    if volume <= 0 or np.any(length <= 0):
        raise ValueError("Lispect box has degenerate or inward faces")
    bounds = (hi - lo).tolist()
    return dict(
        verts=8, edges=12, faces=6, tris=12, euler=2, genus=0, watertight=True,
        consistent_winding=True, non_manifold_edges=0, non_manifold_verts=0,
        boundary_edges=0, degenerate_faces=0, nan_verts=0, components=1,
        signed_volume=volume, volume=volume, surface_area=float(length.sum() / 2),
        bbox_min=lo.tolist(), bbox_max=hi.tolist(), size=bounds, tags=_TAGS.copy(),
    )


def _obj(parts):
    rows = [f"# {ENGINE}"]
    for i, (name, (vertices, faces)) in enumerate(parts.items()):
        rows.append("o " + name)
        rows.extend("v " + " ".join(f"{value:.6f}" for value in vertex) for vertex in vertices)
        rows.extend("f " + " ".join(map(str, face + 8*i + 1)) for face in faces)
    return ("\n".join(rows) + "\n").encode("ascii")


def _glb(parts, measures):
    data = bytearray()
    views, accessors, nodes, meshes = [], [], [], []

    def append(values, shape, component, *, bounds=False):
        payload = values.tobytes()
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(payload)))
        data.extend(payload)
        accessor = dict(
            bufferView=len(views)-1, componentType=component, type=shape, count=len(values),
        )
        if bounds:
            accessor.update(min=values.min(0).tolist(), max=values.max(0).tolist())
        accessors.append(accessor)
        return len(accessors) - 1

    for name, (vertices, faces) in parts.items():
        # Sculta Z-up to glTF Y-up. Four break vertices per face retain
        # sharp normals and the same local triangle order during rig transfer.
        world = vertices[:, (0, 2, 1)] * [1, 1, -1]
        corners = world[faces]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        positions = append(corners.reshape(-1, 3).astype("<f4"), "VEC3", 5126, bounds=True)
        normal = append(np.repeat(normals, 4, axis=0).astype("<f4"), "VEC3", 5126)
        indices = append(np.arange(24, dtype="<u2").reshape(6, 4)[:, _TRIANGLE].ravel(),
                         "SCALAR", 5123)
        nodes.append(dict(name=name, mesh=len(meshes), extras={"sculta": {
            "components": 1, "non_manifold_edges": 0, "pivot": "origin",
            "size": measures[name]["size"], "tris": 12, "watertight": True,
        }}))
        meshes.append(dict(name=name, primitives=[dict(
            attributes={"POSITION": positions, "NORMAL": normal}, indices=indices, mode=4,
        )]))
    return pack_glb(dict(
        asset={"generator": ENGINE, "version": "2.0", "extras": {
            "sculta_unit": "m", "sculta_yup": True,
        }},
        buffers=[{}], bufferViews=views, accessors=accessors, nodes=nodes, meshes=meshes,
        scene=0, scenes=[dict(nodes=list(range(len(nodes))))],
    ), data)


def evaluate(source, output, timeout):
    binary, boxes = executable(), parse(source)
    if not binary or not boxes or output.suffix not in {".obj", ".glb"}:
        raise ValueError("Expected a supported Sculta box source and OBJ or GLB destination")
    parts = {}
    try:
        for name, dims in boxes.items():
            parts[name] = _box(binary, dims, timeout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Lispect box constructor timed out after {timeout}s") from exc
    measures = {name: _measure(*mesh) for name, mesh in parts.items()}
    payload = _obj(parts) if output.suffix == ".obj" else _glb(parts, measures)
    output.write_bytes(payload)
    return dict(ok=True, parts=measures, boolean_approximate=False, warnings=[])
