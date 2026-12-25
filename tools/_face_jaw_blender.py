"""Blender worker for the pinned B jaw study. Run through rebuild_face_jaw.py."""

import json
import struct
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import delaunay_2d_cdt


def bridge(a):
    rim, rim2 = a["rim"], a["rim2"]
    ii = np.r_[rim, rim2]
    proj = a["plane"][ii]
    edges = []
    for ring in [np.arange(len(rim)), np.arange(len(rim), len(ii))]:
        edges += list(zip(ring.tolist(), np.roll(ring, -1).tolist(), strict=True))
    pts, _, tris, orig, *_ = delaunay_2d_cdt([Vector(tuple(x)) for x in proj], edges, [], 0, 1.0e-6)
    if len(pts) != len(ii):
        raise ValueError("Unexpected bridge vertex count")
    tri = np.array([o[0] for o in orig])[np.array(tris)]

    def inside(poly):
        x, y = proj[tri].mean(1).T
        odd = np.zeros(len(x), bool)
        for (x0, y0), (x1, y1) in zip(poly, np.roll(poly, 1, axis=0), strict=True):
            if y0 != y1:
                odd ^= ((y0 > y) != (y1 > y)) & (x < (x1 - x0) * (y - y0) / (y1 - y0) + x0)
        return odd

    add = ii[tri[inside(proj[: len(rim)]) & ~inside(proj[len(rim) :])]]
    if len(add) != len(ii):
        raise ValueError("Unexpected bridge faces")
    # +X cross +depth points down in head coordinates.
    return np.vstack([a["hf"], add])


def fair(a, hf, nf):
    head, neck = a["head"], a["neck"]
    pos = np.vstack([head, neck])
    xyz, inv = np.unique(pos, axis=0, return_inverse=True)
    inv = inv.ravel()
    f = inv[np.vstack([hf, nf + len(head)])]
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])

    def counts(e):
        return np.unique(e, axis=0, return_counts=True)[1]

    print(
        "winding, boundary",
        np.unique(counts(e), return_counts=True),
        np.unique(counts(np.sort(e, axis=1)), return_counts=True),
    )
    if not ((counts(e) == 1).all() and (counts(np.sort(e, axis=1)) == 2).all()):
        raise ValueError("Open seam or inconsistent face orientation")
    # Fair across actual welds, never across a UV cut between disjoint surfaces.
    strength = np.zeros(len(xyz))
    np.maximum.at(strength, inv, a["smooth"])
    xyz = xyz.astype(float)
    local = e[strength[e[:, 0]] > 0]
    i, j = local.T
    for _ in range(26):
        delta = xyz[j] - xyz[i]
        weights = 1 / np.maximum(1.0e-6, np.linalg.norm(delta, axis=1))
        total = np.bincount(i, weights, minlength=len(xyz)).clip(min=1.0)
        lap = (
            np.stack([np.bincount(i, weights * d, minlength=len(xyz)) for d in delta.T], axis=1)
            / total[:, None]
        )
        xyz += 0.43 * strength[:, None] * lap
    pos[:] = xyz[inv]
    head[:] = pos[: len(head)]
    neck[:] = pos[len(head) :]
    x, y, z = xyz[f].astype(float).transpose(1, 0, 2)
    normals = np.cross(y - x, z - x)
    acc = np.zeros_like(xyz, dtype=float)
    for j in range(3):
        np.add.at(acc, f[:, j], normals)
    acc /= np.linalg.norm(acc, axis=1)[:, None]
    norm = acc[inv].copy()
    raw = a["old_normals"]
    w = a["weight"][:, None]
    norm[: len(w)] = norm[: len(w)] * w + raw * (1 - w)
    norm /= np.linalg.norm(norm, axis=1)[:, None]
    # Weld normals of duplicates on the ID seam.
    norm[len(head) + 17 * 65 : len(head) + 18 * 65] = acc[
        inv[len(head) + 17 * 65 : len(head) + 18 * 65]
    ]

    if not np.isfinite(norm).all():
        raise ValueError("Invalid normals")
    return head, neck, norm


def export(source, a, glb):
    hf = bridge(a)
    nf = a["nf"]
    head, neck, norm = fair(a, hf, nf)
    buf = source.read_bytes()
    end = 20 + struct.unpack_from("<I", buf, 12)[0]
    doc = json.loads(buf[20:end])
    data = bytearray(buf[end + 8 :])
    prim = {n["name"]: doc["meshes"][n["mesh"]]["primitives"][0] for n in doc["nodes"]}
    name = next(k for k in prim if k.startswith("Head"))
    for n, positions, uv, faces, no in [
        (name, head, a["huv"], hf, norm[: len(head)]),
        ("Neck", neck, a["nuv"], nf, norm[len(head) :]),
    ]:
        for key, value in [
            ("POSITION", positions),
            ("NORMAL", no),
            ("TEXCOORD_0", uv),
            ("indices", faces.ravel()),
        ]:
            p = prim[n]
            i = p[key] if key == "indices" else p["attributes"][key]
            ac = doc["accessors"][i]
            view = doc["bufferViews"][ac["bufferView"]]
            buf = value.astype(
                {5126: "<f4", 5123: "<u2", 5125: "<u4"}[ac["componentType"]]
            ).tobytes()
            view.update(byteOffset=len(data), byteLength=len(buf))
            data += buf
            data += b"\0" * (-len(data) % 4)
            ac["count"] = len(value)
            if key == "POSITION":
                ac.update(min=value.min(0).tolist(), max=value.max(0).tolist())
    doc["buffers"][0]["byteLength"] = len(data)
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    glb.write_bytes(
        struct.pack("<5I", 0x46546C67, 2, 28 + len(js) + len(data), len(js), 0x4E4F534A)
        + js
        + struct.pack("<II", len(data), 0x004E4942)
        + data
    )
    return name


def scene(glb):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb), merge_vertices=False)
    sc = bpy.context.scene
    sc.world = bpy.data.worlds.new("Face studio")
    sc.world.color = (0.8, 0.8, 0.8)
    sc.view_settings.view_transform = "Standard"
    bpy.ops.file.pack_all()


def save(dst):
    bpy.ops.wm.save_as_mainfile(filepath=str(dst))
    bpy.ops.wm.open_mainfile(filepath=str(dst), load_ui=False, use_scripts=False)


def weld(name, output):
    bpy.ops.object.select_all(action="DESELECT")
    o = bpy.data.objects[name]
    neck = bpy.data.objects["Neck"]
    for obj in (o, neck):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.join()
    mesh = o.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-8)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    save(output / "B-edit.blend")
    mesh = bpy.data.objects[name].data
    bm = bmesh.new()
    bm.from_mesh(mesh)

    tree = BVHTree.FromBMesh(bm)
    bm.faces.ensure_lookup_table()
    cross = [
        (i, j)
        for i, j in tree.overlap(tree)
        if i < j and not set(bm.faces[i].verts) & set(bm.faces[j].verts)
    ]
    seam = [
        e
        for e in bm.edges
        if len(e.link_faces) == 2
        and e.link_faces[0].material_index != e.link_faces[1].material_index
    ]
    stats = {
        "vertices": len(bm.verts),
        "triangles": len(bm.faces),
        "seam": len(seam),
        "nonmanifold": sum(not e.is_manifold for e in bm.edges),
        "winding": sum(not e.is_contiguous for e in bm.edges),
        "zero": sum(f.calc_area() < 1e-15 for f in bm.faces),
        "volume": bm.calc_volume(signed=True),
        "intersections": len(cross),
        "first": cross[:10],
        "over90": sum(e.calc_face_angle(0) > 1.5708 for e in bm.edges),
        "seam_max_deg": max(e.calc_face_angle(0) for e in seam) * 57.29578,
    }
    print(stats)
    (output / "geometry.json").write_text(json.dumps(stats, indent=2))
    bm.free()

    if (
        stats["seam"] != 64
        or stats["volume"] <= 0
        or any(stats[k] for k in ("nonmanifold", "winding", "zero", "intersections", "over90"))
    ):
        raise ValueError("Invalid reopened jaw geometry")


if __name__ == "__main__":
    source, surface, output = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    glb = output / "B/look.glb"
    with np.load(surface, allow_pickle=False) as arrays:
        obj_name = export(source, arrays, glb)
    scene(glb)
    save(output / "cycles/B.blend")
    weld(obj_name, output)
