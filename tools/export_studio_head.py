"""Bake the CC0 multires bust from Blender's Human Base Meshes v1.4.1.

Run in Blender with --factory-startup --disable-autoexec -P this.py -- SOURCE.blend OUT.npz
"""

import hashlib
import sys
from pathlib import Path

import bpy
import numpy as np

SOURCE = "3c121505651140ceb4d69fd1d8923f7788ffadd81672f5be14845a5f2c75c137"


def export(src, dest):
    if hashlib.sha256(src.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected Human Base Meshes v1.4.1")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(src), link=False) as (_, data):
        data.collections = ["Body Female - Realistic"]
    collection = data.collections[0]
    if (collection.asset_data.author, collection.asset_data.license) != ("Dan Ulrich", "CC0"):
        raise ValueError("Unexpected source")
    bpy.context.scene.collection.children.link(collection)
    bpy.context.view_layer.update()
    root = collection.objects["GEO-body_female_realistic"]
    eyes = [collection.objects[root.name + ".eye." + k] for k in ("L", "R")]
    centre = np.mean([np.array(e.matrix_world.translation) for e in eyes], axis=0)
    modifier = next(m for m in root.modifiers if m.type == "MULTIRES")
    if modifier.total_levels != 3:
        raise ValueError("Missing multires sculpture")
    modifier.levels = 3
    bpy.context.view_layer.update()
    result = {}
    for key, obj in zip(("Head", "Eye.L", "Eye.R"), (root, *eyes), strict=True):
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.data
        mat = np.asarray(evaluated.matrix_world)
        pts = np.empty(len(mesh.vertices) * 3, "f")
        mesh.vertices.foreach_get("co", pts)
        v = (pts.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3] - centre) * [1000, -1000, -1000]
        q = np.empty(len(mesh.loops), "i")
        mesh.loops.foreach_get("vertex_index", q)
        if len(q) != 4 * len(mesh.polygons):
            raise ValueError("Expected a quad surface")
        q = q.reshape(-1, 4)
        keep = v[q, 2].max(1) < 231
        used = np.unique(q[keep])
        if np.abs(v[used]).max() >= 327:
            raise ValueError("Unexpected scale")
        result[key + "V"] = np.rint(v[used] * 100).astype("int16")
        faces = np.searchsorted(used, q[keep]).astype("i")
        result[key + "Q"] = np.diff(faces, axis=0, prepend=np.zeros((1, 4), "i"))
    with dest.open("xb") as stream:
        np.savez_compressed(stream, **result)


if __name__ == "__main__":
    export(*(Path(a).resolve() for a in sys.argv[sys.argv.index("--") + 1 :]))
