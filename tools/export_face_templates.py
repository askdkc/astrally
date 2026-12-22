"""Run with Blender on saved copies of Astrally's CC0 templates."""

import hashlib
import sys
from pathlib import Path

import bpy
import numpy as np

root = Path(sys.argv[sys.argv.index("--") + 1])
out = Path(sys.argv[sys.argv.index("--") + 2])
sources = {
    "bob": (
        "Mint-Hair.blend",
        "Bob Haircut",
        "4dbe9f0b75184e15b591b94a8879d30cacf04ca91ea598c7b2aacd98217996b7",
    ),
    "female": (
        "master.blend",
        "Anatomy",
        "c0bbc0a161043ccd54fb68c58c5d6102c234b1c5b0825e2167d2f1ac650585ec",
    ),
}
for key, (file, name, digest) in sources.items():
    path = root / file
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Template revision mismatch")
    with bpy.data.libraries.load(str(path), link=False) as (src, dst):
        print(key, [n for n in src.objects if name in n])
        dst.objects = [name]
    obj = dst.objects[0]
    mesh = obj.data
    xyz = np.array(
        [v.co[:] if key == "bob" else (obj.matrix_world @ v.co)[:] for v in mesh.vertices],
        np.float32,
    )
    mesh.calc_loop_triangles()
    tri = np.array([t.vertices[:] for t in mesh.loop_triangles], np.int32)
    print(key, xyz.shape, tri.shape, xyz.min(0), xyz.max(0), obj.matrix_world)
    if key == "female":
        tri = tri[(xyz[tri, 2] > 1.15).all(axis=1)]
        ix, tri = np.unique(tri, return_inverse=True)
        xyz = xyz[ix]
        tri = tri.reshape(-1, 3)
    print("EXPORTED", key, xyz.shape, tri.shape, xyz.min(0), xyz.max(0))
    out.mkdir(exist_ok=True, parents=True)
    np.savez_compressed(out / f"{key}.npz", xyz=xyz, tri=tri, sha256=digest)
