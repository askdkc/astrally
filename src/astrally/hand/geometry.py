"""Tests on world-space triangles, and rotations in parent-relative bind space."""

import math

import numpy as np

from . import SAMPLES, status


def unit(vector):
    length = np.linalg.norm(vector)
    if not np.isfinite(length) or length < 1e-8:
        raise ValueError("Degenerate hand axis or quaternion")
    return vector / length


def validate_profile(profile, keys):
    if not isinstance(profile, dict) or not profile or profile.keys() - keys:
        raise ValueError("Expected calibration keyed by selected finger bone names")
    for name, rule in profile.items():
        if not isinstance(rule, dict) or set(rule) != {"axis", "min", "max", "off_axis_max"}:
            raise ValueError(f"Invalid joint calibration for {name}")
        axis = rule["axis"]
        low, high, off = rule["min"], rule["max"], rule["off_axis_max"]
        if (
            not isinstance(axis, list)
            or len(axis) != 3
            or not all(
                type(v) in (float, int) and math.isfinite(v) for v in [*axis, low, high, off]
            )
            or not -180 <= low <= high <= 180
            or not 0 <= off <= 180
        ):
            raise ValueError(f"Invalid joint limits for {name}")
        unit(np.array(axis))


def joint_rotation(delta, rule):
    q = unit(np.asarray(delta, dtype=float))
    if q[0] < 0:
        q = -q
    row = dict(change_deg=math.degrees(2 * math.acos(min(1, q[0]))), status="uncalibrated")
    if rule:
        axis = unit(np.array(rule["axis"]))
        along = float(q[1:] @ axis)
        mag = math.hypot(q[0], along)
        if mag < 1e-7:
            return dict(row, status="singular")
        flex = math.degrees(2 * math.atan2(along, q[0]))
        off = math.degrees(2 * math.atan2(np.linalg.norm(q[1:] - along * axis), mag))
        # Blender stores float32 joint rotations. Report raw values and compare at 0.0001°.
        ok = rule["min"] <= round(flex, 4) <= rule["max"] and round(off, 4) <= rule["off_axis_max"]
        row.update(flex_deg=flex, off_axis_deg=off, status="within_profile" if ok else "flagged")
    return row


def topology(vertices, faces):
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    # Each edge needs exactly two opposite traversals for a reliable winding test.
    low, high = np.sort(edges, axis=1).T
    _, inverse, counts = np.unique(
        low * len(vertices) + high, return_inverse=True, return_counts=True
    )
    balance = np.bincount(inverse.ravel(), weights=np.sign(edges[:, 0] - edges[:, 1]))
    a, b, c = vertices[faces].transpose(1, 0, 2)
    areas = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    return dict(
        vertices=len(vertices),
        triangles=len(faces),
        edges=len(counts),
        bad_incidence=int((counts != 2).sum()),
        bad_orientation=int((balance != 0).sum()),
        degenerate=int((areas <= 1e-16).sum()),
    )


def winding(triangles, point):
    a, b, c = (triangles - point).transpose(1, 0, 2)

    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)

    x, y, z = (np.sqrt(dot(v, v)) for v in (a, b, c))
    numerator = dot(a, np.cross(b, c))
    denominator = x * y * z + dot(a, b) * z + dot(b, c) * x + dot(c, a) * y
    return float(np.arctan2(numerator, denominator).sum() / (2 * np.pi))


def containment(vertices, faces, bones, nearest, mesh):
    if any(mesh[k] for k in ("bad_incidence", "bad_orientation", "degenerate")):
        return dict(bone_containment_review="pending", reason="invalid_surface", samples=[])
    if any(not bone["deform"] for bone in bones.values()):
        return dict(bone_containment_review="pending", reason="non_deforming_chain", samples=[])
    triangles = vertices[faces]
    rows = []
    for name, bone in bones.items():
        start, end = np.array(bone["head"]), np.array(bone["tail"])
        for t in SAMPLES:
            point = start + t * (end - start)
            w = winding(triangles, point)
            distance = float(nearest(point)) * 1000
            location = "inside" if abs(w) >= 0.5 else "outside"
            if distance <= 1e-4 or abs(abs(w) - 1) > 1e-4 and abs(w) > 1e-4:
                location = "ambiguous"
            rows.append(dict(bone=name, t=t, winding=w, distance_mm=distance, location=location))
    return dict(
        bone_containment_review=status(any(r["location"] != "inside" for r in rows)), samples=rows
    )


def hand_region(vertices, faces, ids, wrist):
    """Include connected nearby forearm faces without cutting the containment mesh."""
    links = {}
    near = np.linalg.norm(vertices[faces].mean(1) - wrist, axis=1) < 0.215
    for j in np.flatnonzero(near):
        for k in faces[j]:
            links.setdefault(k, []).append(j)
    keep = ids > 0
    stack = list(np.flatnonzero(keep))
    while stack:
        for k in faces[stack.pop()]:
            for j in links.pop(k, ()):
                if not keep[j]:
                    keep[j] = True
                    stack.append(j)
    return keep
