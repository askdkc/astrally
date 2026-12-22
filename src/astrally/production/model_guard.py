"""Geometry evidence shared by the Blender workers and the Lispect host.

Use only triangle data, never texture pixels, vertex normals or loose vertices.
The measurements are surface integrals, not renders or visibility estimates.
"""

from __future__ import annotations

import math

import numpy as np

VOLUME_KINDS = frozenset(
    {"mechanical", "architecture", "prop", "accessory", "vehicle", "character", "face"}
)
AXES = tuple((math.sin(i * math.pi / 8), -math.cos(i * math.pi / 8), 0) for i in range(8)) + (
    (0, 0, 1),
)
PPM = 1_000_000
PAIRS = [(i * 22.5, i * 22.5 + 180) for i in range(8)] + [("top", "bottom")]


def plan(parts) -> dict:
    return {
        "backend": "Lispect",
        "required_parts": [name for name, part in parts.items() if part.kind in VOLUME_KINDS],
        "opposing_pairs": PAIRS,
        "source": "Evaluated triangles after reopening the saved revision",
        "references": "Bind each observed attribute to its part and view. Generated or "
        "inferred views are hypotheses, never geometry evidence.",
        "review": "Inspect the neutral form, newly revealed surfaces and relighting. "
        "Keep independent artwork and geometry reviews pending.",
        "status": "pending",
    }


def triangles(obj, points=None):
    """Extract world-space triangles from an evaluated Blender mesh."""
    mesh = obj.data
    if points is None:
        coords = np.empty(3 * len(mesh.vertices), dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        matrix = np.asarray(obj.matrix_world)
        points = coords.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    indices = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", indices)
    # Mirrored instances reverse winding in world coordinates.
    order = indices.reshape(-1, 3)
    if obj.matrix_world.to_3x3().determinant() < 0:
        order = order[:, ::-1]
    return points[order]


def measure(faces: np.ndarray) -> dict:
    """Opposite projected areas and separation of their area-weighted centres."""
    if not len(faces) or not np.isfinite(faces).all():
        raise ValueError("Missing or non-finite mesh faces")
    edges = faces[:, 1:] - faces[:, :1]
    vectors = np.cross(edges[:, 0], edges[:, 1])
    weights = np.linalg.norm(vectors, axis=1)
    valid = weights > 0
    if not valid.any():
        raise ValueError("No non-degenerate mesh faces")
    if not valid.all():
        faces, vectors, weights = faces[valid], vectors[valid], weights[valid]
    # Centre before projection, so a distant placement cannot create relief.
    lo = faces.min(axis=(0, 1))
    extent = faces.max(axis=(0, 1)) - lo
    centres = (faces.mean(axis=1) - lo) / np.linalg.norm(extent)
    total = weights.sum()
    # An oblique two-sided card can have projected area in every view. Its
    # area-weighted normal tensor still lacks three independent directions.
    tensor = vectors.T @ (vectors / weights[:, None]) / total
    spread = max(0, int(np.linalg.eigvalsh(tensor)[0] * PPM))
    areas, separation = [], []
    for axis in AXES:
        projected = np.einsum("ij,j->i", vectors, axis)
        near = np.maximum(projected, 0)
        far = np.maximum(-projected, 0)
        a, b = near.sum(), far.sum()
        areas.extend([int(a / total * PPM), int(b / total * PPM)])
        depth = np.einsum("ij,j->i", centres, axis)
        delta = (near * depth).sum() / a - (far * depth).sum() / b if a and b else 0
        separation.append(int(delta * PPM))
    return dict(
        triangles=len(faces),
        normal_spread_ppm=spread,
        projected_area_ppm=areas,
        separation_ppm=separation,
    )


def minima(row: dict) -> tuple[int, int, int]:
    areas, separation = row["projected_area_ppm"], row["separation_ppm"]
    if (
        type(row["triangles"]) is not int
        or row["triangles"] < 1
        or len(areas) != 18
        or len(separation) != 9
        or any(
            type(n) is not int or abs(n) > PPM
            for n in [row["normal_spread_ppm"], *areas, *separation]
        )
    ):
        raise ValueError("Incomplete or invalid opposing view measurements")
    return row["normal_spread_ppm"], min(areas), min(separation)


def failure(row: dict) -> str:
    spread, area, separation = minima(row)
    issues = []
    if spread <= 0:
        issues.append("insufficient surface normal variation")
    if area <= 0:
        i = row["projected_area_ppm"].index(area)
        issues.append(f"missing facing area at {PAIRS[i // 2][i % 2]}")
    if separation <= 0:
        i = row["separation_ppm"].index(separation)
        issues.append(f"check winding or depth at {PAIRS[i]}")
    return ", ".join(issues)


def claims(rows: dict, expected: int) -> list[str]:
    """Only bounded integers cross into Lispect. No names, paths or user code."""
    if not rows or expected <= 0:
        raise ValueError("Missing 3D geometry measurements")
    worst = [min(values) for values in zip(*(minima(row) for row in rows.values()), strict=True)]
    return [f"(= {len(rows)} {expected})", *(f"(> {n} 0)" for n in worst)]


def production_claims(plan, stage, rows):
    required = {actor.body for actor in plan.cast.values()}
    required.update(binding.object for binding in plan.model_bindings.values())
    required = required or {"scene"}
    frames = plan.frames if stage >= 9 else 1
    if not isinstance(rows, dict) or rows.keys() != required:
        raise ValueError("Incomplete production model coverage")
    counts = [row["frames"] for row in rows.values()]
    if any(type(n) is not int or not 0 < n < 2**63 for n in counts):
        raise ValueError("Invalid production model frame count")
    return [
        *claims(rows, len(required)),
        f"(= {min(counts)} {frames})",
        f"(= {max(counts)} {frames})",
    ]


def verify(parts, saved: dict, digest: str) -> dict:
    from astrally.scripts.cel_law import verify_program

    required = set(plan(parts)["required_parts"])
    rows = saved.get("model_geometry")
    if not isinstance(rows, dict) or rows.keys() != required:
        raise ValueError("Missing or unexpected 3D part measurements")
    if not required:
        return dict(status="not_applicable", source_sha256=digest)
    checks = claims(rows, len(required))
    program = (
        "(defthm reopened-geometry ((views i64))\n"
        "  (requires (= views 18))\n"
        f"  (and (= views (* 2 {len(AXES)})) {' '.join(checks)}))"
    )
    failed = {
        name: (row.get("object", name), problem)
        for name, row in rows.items()
        if (problem := failure(row))
    }
    proof = verify_program(program, 1, subject=f"3D geometry {failed}")
    return dict(**proof, source_sha256=digest)
