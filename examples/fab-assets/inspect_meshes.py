"""Read-only Fab interchange example. Run in a disposable Blender background process."""

import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]
sys.path.insert(0, str(PROJECT / ".agents/skills/blender-interchange-qa/scripts"))
import check_export  # noqa: E402


def topology(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()

    def field(collection, key):
        data = np.empty(len(collection), dtype=np.int32)
        collection.foreach_get(key, data)
        return data

    edges = np.bincount(field(mesh.loops, "edge_index"), minlength=len(mesh.edges))
    vertices = np.bincount(field(mesh.loops, "vertex_index"), minlength=len(mesh.vertices))
    area = np.empty(len(mesh.polygons), dtype=np.float32)
    mesh.polygons.foreach_get("area", area)
    return {
        "name": obj.name,
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "triangles": len(mesh.loop_triangles),
        "quads": int(np.count_nonzero(field(mesh.polygons, "loop_total") == 4)),
        "boundary_edges": int(np.count_nonzero(edges == 1)),
        "edges_over_two_faces": int(np.count_nonzero(edges > 2)),
        "loose_vertices": int(np.count_nonzero(vertices == 0)),
        "degenerate_faces": int(np.count_nonzero(area < 1e-12)),
        "uv_maps": len(mesh.uv_layers),
    }


def verified(item):
    base = {"example": ROOT, "local": PROJECT / "private/fab"}[item["scope"]]
    path = base / item["path"]
    if path.resolve() != path or not path.is_relative_to(base):
        raise ValueError("Expected an unlinked local asset")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != item["sha256"]:
        raise ValueError(f"Changed example: {path.name}")
    return path


def inspect(path):
    if path.suffix.lower() == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        bpy.context.view_layer.update()
        info = {**check_export._geometry(), **check_export._resources()}
        errors = []
        for key in ("empty_meshes", "missing_images", "missing_uv"):
            if info[key]:
                errors.append(f"{key}: {info[key]}")
        if not info["tris"]:
            errors.append("No imported triangles")
    else:
        result = check_export.run(file=str(path), require=["uv"])
        info, errors = result["imported"], result["errors"]
    return {
        "file": path.name,
        "import_and_uv": not errors,
        "issues": errors,
        "triangles": info["tris"],
        "dimensions_m": info["dimensions_m"],
        "armatures": info["armatures"],
        "bones": info["bones"],
        "skinned_meshes": info["skinned"],
        "shape_keys": info["morphs"],
        "actions": info["actions"],
        "action_names": info["clips"],
        "deform_bones": sum(b.use_deform for rig in bpy.data.armatures for b in rig.bones),
        "materials": info["materials"],
        "images": info["images"],
        "meshes": [
            topology(obj)
            for obj in sorted(bpy.context.scene.objects, key=lambda o: o.name)
            if obj.type == "MESH"
        ],
    }


def main():
    if not bpy.app.background:
        raise RuntimeError("Use --background in a disposable Blender process")
    options = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    manifest = json.loads((ROOT / "sources.json").read_text())
    report = {"blender": bpy.app.version_string, "assets": {}}
    for asset in manifest["assets"]:
        if "--id" in options and asset["id"] != options[options.index("--id") + 1]:
            continue
        results = []
        for item in asset["files"]:
            if item["scope"] == "local" and "--local" not in options:
                continue
            path = verified(item)
            if path.suffix.lower() in {".fbx", ".glb", ".obj", ".blend"}:
                try:
                    results.append(inspect(path))
                except RuntimeError as exc:
                    results.append(
                        dict(file=path.name, import_and_uv=False, issues=[str(exc).strip()])
                    )
        if not results:
            continue
        entry = {"imports": results}
        types = {Path(r["file"]).suffix.lower(): r for r in results if "triangles" in r}
        if ".fbx" in types and ".glb" in types:
            a, b = types[".fbx"], types[".glb"]
            entry["same_triangle_count"] = a["triangles"] == b["triangles"]
            entry["extent_difference_m"] = [
                round(abs(x - y), 7)
                for x, y in zip(a["dimensions_m"], b["dimensions_m"], strict=True)
            ]
        report["assets"][asset["id"]] = entry
    if not report["assets"]:
        raise ValueError("No matching assets. Check --id and --local")
    print("ASTRALLY_FAB_REPORT " + json.dumps(report, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
