"""Read-only evaluated geometry probe for registered portrait turn controls."""

import json
import math
import sys
from pathlib import Path


def probe(folder):
    import bpy
    import numpy as np
    from mathutils import Matrix, Vector
    from mathutils.bvhtree import BVHTree

    data = json.loads((folder / "registration.json").read_text())
    bpy.ops.wm.open_mainfile(
        filepath=str(folder / data["source"]["file"]), load_ui=False, use_scripts=False
    )
    s = bpy.context.scene
    dest = folder / "geometry"
    dest.mkdir()
    anchors = json.loads(sys.argv[-2])
    cam = s.objects["reserve"]
    s.camera = cam
    checks = {}
    for i in range(64):
        yaw = i * 5.625
        rotation = Matrix.Rotation(math.radians(yaw), 3, "Z") @ Matrix.Rotation(math.pi / 2, 3, "X")
        cam.matrix_world = rotation.to_4x4()
        cam.location = Vector(data["center"]) + rotation @ Vector((0, -cam.data.ortho_scale / 2, 5))
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        skin = BVHTree.FromObject(s.objects["Cranium"], graph)
        row = {"clearance_mm": {}, "lash_gap_mm": {}}
        if anchors:
            row["wire_gap_mm"] = {}
            for side, idx in zip("lr", anchors, strict=True):
                ear = s.objects["Helix " + side].evaluated_get(graph)
                wire = s.objects["Wire" + (".001" if side == "r" else "")].evaluated_get(graph)
                if len(wire.data.vertices) != 78 or idx >= len(ear.data.vertices):
                    raise ValueError("Unexpected earring topology")
                anchor = ear.matrix_world @ ear.data.vertices[idx].co
                ring = (
                    sum(
                        (wire.matrix_world @ wire.data.vertices[j].co for j in range(6, 12)),
                        Vector((0, 0, 0)),
                    )
                    / 6
                )
                row["wire_gap_mm"][side] = (ring - anchor).length * 1000
        for obj in s.objects:
            if obj.name.startswith(("Mio.Under", "Mio.Feather", "Mio.LeftArc", "Mio.flyDetail.")):
                points = obj.evaluated_get(graph).data.vertices

                def clearance(p, tree=skin):
                    v, n, _, _ = tree.find_nearest(p.co)
                    return (p.co - v).dot(n) * 1000

                row["clearance_mm"][obj.name] = min(map(clearance, points))
        if i % 4 == 0:
            for side in "lr":
                tree = BVHTree.FromObject(s.objects["Sclera " + side], graph)
                for lid in ("lower", "upper"):
                    name = f"Lashes.{side}.{lid}"
                    ob = s.objects[name].evaluated_get(graph)
                    pts = np.array([v.co[:] for v in ob.data.vertices]).reshape(-1, 12, 8, 3)
                    roots = pts[:, 0].mean(axis=1)
                    row["lash_gap_mm"][name] = max(
                        tree.find_nearest(Vector(p))[3] * 1000 for p in roots
                    )
        if i % 8 == 0:
            key = next(k for k, v in data["views"].items() if v["camera"]["yaw"] % 360 == yaw)
            arrays = {}
            for name in data["objects"]:
                original = s.objects[name]
                if original.type != "MESH":
                    continue
                mesh = original.evaluated_get(graph).data
                coords = np.empty((len(mesh.vertices), 3), np.float32)
                mesh.vertices.foreach_get("co", coords.ravel())
                arrays[name] = coords
                if i == 0:
                    mesh.calc_loop_triangles()
                    triangles = np.empty((len(mesh.loop_triangles), 3), np.int32)
                    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
                    arrays["faces/" + name] = triangles
                if name.startswith(("Sclera ", "Helix ")):
                    attr = mesh.color_attributes.get("Pigment")
                    if attr and attr.domain == "POINT":
                        rgb = np.empty((len(attr.data), 4), np.float32)
                        attr.data.foreach_get("color", rgb.ravel())
                        arrays["color/" + name] = rgb[:, :3]
            np.savez(dest / (key + ".npz"), **arrays)
        if i % 2 == 0 and i % 8 != 0:
            s.render.resolution_percentage = 50
            s.render.filepath = str(dest / f"{i:02}.png")
            bpy.ops.render.render(write_still=True)
        checks[yaw] = row
    (dest / "contacts.json").write_text(json.dumps(checks, allow_nan=False))


if __name__ == "__main__":
    probe(Path(sys.argv[-1]))
