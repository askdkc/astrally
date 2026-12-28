"""Run in background Blender with the bundled gym-fitness-ladies master."""

from statistics import median
from time import perf_counter

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def compare(name, old, new):
    a, b = old(), new()
    if isinstance(a, set):
        assert a == b
    else:
        np.testing.assert_allclose(a, b, atol=1e-6)
    results = []
    for fn in (old, new):
        times = []
        for _ in range(7):
            start = perf_counter()
            fn()
            times.append(1000 * (perf_counter() - start))
        results.append(median(times))
    print(name, *[round(t, 5) for t in results], round(results[0] / results[1], 2))


obj = bpy.data.objects["Anatomy"]
obj.modifiers[-1].show_viewport = False
dg = bpy.context.evaluated_depsgraph_get()
ev = obj.evaluated_get(dg)
mesh = ev.data
print(bpy.app.version_string, len(mesh.vertices))


def copied():
    temp = ev.to_mesh()
    try:
        return len(temp.vertices)
    finally:
        ev.to_mesh_clear()


def bulk(collection, prop, dtype):
    data = np.empty((len(collection), 3), dtype)
    collection.foreach_get(prop, data.ravel())
    return data


compare("evaluated data", copied, lambda: len(ev.data.vertices))
compare(
    "coordinates",
    lambda: [tuple(v.co) for v in mesh.vertices],
    lambda: bulk(mesh.vertices, "co", np.float32),
)
p = bulk(mesh.vertices, "co", np.float32)
matrix = np.array(ev.matrix_world, dtype=np.float64)
compare(
    "world",
    lambda: [tuple(ev.matrix_world @ v.co) for v in mesh.vertices],
    lambda: p @ matrix[:3, :3].T + matrix[:3, 3],
)
compare(
    "triangles",
    lambda: [tuple(f.vertices) for f in mesh.loop_triangles],
    lambda: bulk(mesh.loop_triangles, "vertices", np.int32),
)
faces = bulk(mesh.loop_triangles, "vertices", np.int32).tolist()
points = p.tolist()


def tree():
    return BVHTree.FromPolygons(points, faces, all_triangles=True)


index = tree()
compare(
    "reuse body BVH",
    lambda: tree().find_nearest(points[0])[3],
    lambda: index.find_nearest(points[0])[3],
)
p = p.astype(np.float64)
ids = np.asarray(faces)
compare(
    "normals",
    lambda: [np.cross(p[j] - p[i], p[k] - p[i]) for i, j, k in faces],
    lambda: np.cross(p[ids[:, 1]] - p[ids[:, 0]], p[ids[:, 2]] - p[ids[:, 0]]),
)
q = p.copy()
q[1, 0] += 0.001
compare(
    "protected drift",
    lambda: max(np.linalg.norm(x - y) for x, y in zip(p, q, strict=True)),
    lambda: np.linalg.norm(p - q, axis=1).max(),
)


# Cumulative swaps on the same evaluated frame. Include the first BVH build,
# both queries, array conversion and validation, excluding I/O and Blender startup.
def pipeline(step):
    source = ev.data if step >= 1 else ev.to_mesh()
    try:
        coords = (
            bulk(source.vertices, "co", np.float32)
            if step >= 2
            else np.array([tuple(v.co) for v in source.vertices], dtype=np.float32)
        )
        world = (
            coords @ matrix[:3, :3].T + matrix[:3, 3]
            if step >= 3
            else np.array([matrix[:3, :3] @ v + matrix[:3, 3] for v in coords])
        )
        triangles = (
            bulk(source.loop_triangles, "vertices", np.int32)
            if step >= 4
            else np.array([tuple(f.vertices) for f in source.loop_triangles], dtype=np.int32)
        )
        a, b = world.tolist(), triangles.tolist()
        first = BVHTree.FromPolygons(a, b, all_triangles=True)
        second = first if step >= 5 else BVHTree.FromPolygons(a, b, all_triangles=True)
        distances = [first.find_nearest(a[0])[3], second.find_nearest(a[-1])[3]]
        i, j, k = triangles.T
        normal = (
            np.cross(world[j] - world[i], world[k] - world[i])
            if step >= 6
            else np.array(
                [np.cross(world[y] - world[x], world[z] - world[x]) for x, y, z in triangles]
            )
        )
        drift = (
            np.linalg.norm(world - q, axis=1).max()
            if step >= 7
            else max(np.linalg.norm(x - y) for x, y in zip(world, q, strict=True))
        )
        return world, triangles, distances, normal, drift
    finally:
        if step == 0:
            ev.to_mesh_clear()


reference = pipeline(0)
for step in range(8):
    times = []
    for _ in range(7):
        start = perf_counter()
        result = pipeline(step)
        times.append(1000 * (perf_counter() - start))
        for a, b in zip(reference, result, strict=True):
            np.testing.assert_allclose(a, b, atol=1e-6)
    print("stage", step, round(median(times), 3))
