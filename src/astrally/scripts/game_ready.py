"""Background Blender worker for an isolated, static game asset."""

import json
import sys
from pathlib import Path

import bmesh
import bpy

from astrally.production import model_guard
from astrally.scripts.creation import finished, inspect, master_signature
from astrally.surface.game_mesh_blender import layout


def stats(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        invalid = sum(not edge.is_manifold or not edge.is_contiguous for edge in bm.edges)
        invalid += sum(not vert.is_manifold for vert in bm.verts)
    finally:
        bm.free()
    return dict(
        triangles=len(mesh.loop_triangles),
        flat_faces=sum(not f.use_smooth for f in mesh.polygons),
        quads=sum(len(f.vertices) == 4 for f in mesh.polygons),
        defects=invalid + sum(t.area <= 0 for t in mesh.loop_triangles),
        uv=list(mesh.uv_layers.keys()),
        materials=[slot.name for slot in obj.material_slots],
        matrix=[list(row) for row in obj.matrix_world],
    )


def reduce(obj, job):
    sys.path.insert(0, job["tools"])
    import curiomesh
    from curiomesh import bridge, gamelod, turbo

    if curiomesh.bl_info["version"] != (1, 1, 0):
        raise ValueError("Expected CurioMesh 1.1.0")
    limit = job["max_triangles"]
    if job["method"] == "quads":
        config = bridge.RemeshConfig(
            engine="TRIAD_Q_LITE",
            target_faces=limit // 2,
            require_quads=True,
            voxel_repair=False,
            output_mode="NEW",
        )
        result = bridge.run_curiomesh(obj, config)
        if not result.success or result.engine != "TRIAD_Q_LITE":
            raise ValueError(f"CurioMesh failed: {result.engine} {result.message}")
        return result.output_object, result.engine, [result.message]
    if not hasattr(turbo.native(), "Reducer"):
        raise ValueError("CurioMesh native reducer unavailable")
    report = gamelod.make_lods(obj, [limit], engine="NATIVE")
    if report["engine"] != "NATIVE":
        raise ValueError("CurioMesh substituted a different reducer")
    return report["levels"][0]["object"], report["engine"], report["notes"]


def main():
    work = Path(sys.argv[-1])
    job = json.loads((work / "job.json").read_text())
    finished(bpy.ops.wm.open_mainfile(filepath=job["master"], load_ui=False, use_scripts=False))
    name = job["object"]
    scene = bpy.context.scene
    obj = scene.objects.get(name)
    if (
        not obj
        or obj.type != "MESH"
        or obj.parent
        or obj.children
        or obj.constraints
        or obj.modifiers
        or obj.animation_data
        or obj.data.animation_data
        or obj.data.shape_keys
        or obj.library
        or obj.data.library
        or obj.hide_render
        or not obj.visible_get()
        or not obj.visible_camera
        or scene.unit_settings.scale_length != 1
    ):
        raise ValueError("Select a visible, static, unparented metre-scale mesh without modifiers")
    signature = master_signature(job["parts"])
    before = stats(obj)
    bpy.context.view_layer.objects.active = obj
    for selected in bpy.context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    if job["method"] == "keep":
        low, engine, notes = obj, "keep", []
    else:
        low, engine, notes = reduce(obj, job)
        if low == obj or low is None:
            raise ValueError("Expected a separate CurioMesh object")
        bpy.data.objects.remove(obj, do_unlink=True)
        low.name = name
        if job["smooth"]:
            for polygon in low.data.polygons:
                polygon.use_smooth = True
            low.data.update()
    bpy.context.view_layer.update()
    draft = str(work / "asset.blend")
    finished(bpy.ops.wm.save_as_mainfile(filepath=draft, relative_remap=True))
    finished(bpy.ops.wm.open_mainfile(filepath=draft, load_ui=False, use_scripts=False))
    low = bpy.context.scene.objects[name]
    if low.hide_render or not low.visible_get() or not low.visible_camera:
        raise ValueError("Missing visible output mesh")
    after = stats(low)
    after["layouts"] = [layout(low.data, layer) for layer in after["uv"]]
    for key in ("matrix", "materials", "uv"):
        if before[key] != after[key]:
            raise ValueError(f"Lost or changed {key} on reopen")
    parts = job["parts"]
    report = dict(
        before=before,
        after=after,
        engine=engine,
        notes=notes,
        **inspect(parts, {}, signature),
        geometry=model_guard.measure(model_guard.triangles(low)),
    )
    for selected in bpy.context.selected_objects:
        selected.select_set(False)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    finished(
        bpy.ops.export_scene.gltf(
            filepath=str(work / "raw.glb"),
            export_format="GLB",
            use_selection=True,
            export_animations=False,
            export_skins=False,
            export_morph=False,
        )
    )
    (work / "measured.json").write_text(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
