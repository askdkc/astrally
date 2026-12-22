"""Blender background bridge for the ThreadFit 3D contact workflow.

Run via Blender -P, never import in the Astrally CLI. One panel pair per shot.
"""

import argparse
import hashlib
import sys
from pathlib import Path

import bpy
import numpy as np


def sample_object(scene, obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        xyz = np.array(
            [evaluated.matrix_world @ vert.co for vert in mesh.vertices], dtype=np.float64
        )
        triangles = np.array([list(face.vertices) for face in mesh.loop_triangles])
        return xyz * scene.unit_settings.scale_length, triangles
    finally:
        evaluated.to_mesh_clear()


def sample_shot(scene, args):
    if args.last < args.first or args.last - args.first >= 1000:
        raise ValueError("expected an ordered shot of at most 1000 frames")
    frames = np.arange(args.first, args.last + 1)
    topology = {}
    positions = {"inner": [], "outer": []}
    if args.inner == args.outer:
        raise ValueError("select two distinct authored panels")
    for frame in frames:
        scene.frame_set(int(frame))
        for layer, obj in (("inner", args.inner), ("outer", args.outer)):
            xyz, tri = sample_object(scene, scene.objects[obj])
            if xyz.shape != (len(xyz), 3) or tri.shape != (len(tri), 3):
                raise ValueError(f"empty panel {obj} at frame {frame}")
            if layer in topology and (
                not np.array_equal(topology[layer], tri) or xyz.shape != positions[layer][0].shape
            ):
                raise ValueError(f"evaluated topology changed for {obj} at frame {frame}")
            topology[layer] = tri
            positions[layer].append(xyz)
    return dict(
        frame_ids=frames,
        inner_tri=topology["inner"],
        outer_tri=topology["outer"],
        inner_xyz=np.array(positions["inner"]),
        outer_xyz=np.array(positions["outer"]),
    )


def export_shot(scene, args):
    shot = sample_shot(scene, args)
    escape = np.array(args.escape)
    if not np.isfinite(escape).all() or np.linalg.norm(escape) == 0:
        raise ValueError("escape must be finite and nonzero")
    shot["escape_xyz"] = np.broadcast_to(escape / np.linalg.norm(escape), shot["outer_xyz"].shape)
    with args.output.open("xb") as file:
        np.savez(file, **shot)


def make_candidate(scene, args, frames, points):
    """Copy a display mesh, retain UV/material data, and key exactly the baked samples."""
    scene.frame_set(int(frames[0]))
    graph = bpy.context.evaluated_depsgraph_get()
    orig = scene.objects[args.outer].evaluated_get(graph)
    mesh = bpy.data.meshes.new_from_object(orig, preserve_all_data_layers=True, depsgraph=graph)
    candidate = bpy.data.objects.new(f"{args.outer}.ThreadFit-candidate", mesh)
    scene.collection.objects.link(candidate)
    candidate.matrix_world = orig.matrix_world.copy()
    inverse = np.asarray(candidate.matrix_world.inverted(), dtype=np.float64)
    local = (points / scene.unit_settings.scale_length) @ inverse[:3, :3].T + inverse[:3, 3]
    candidate.shape_key_add(name="Basis")
    for i, frame in enumerate(frames):
        key = candidate.shape_key_add(name=f"Frame_{frame}")
        key.data.foreach_set("co", np.ascontiguousarray(local[i], dtype=np.float32).ravel())
        driver = key.driver_add("value").driver
        driver.type = "SCRIPTED"
        driver.expression = f"floor(frame) == {int(frame)}"
    return candidate


def import_shot(scene, args):
    if args.output.exists() or args.output.is_symlink() or args.output.suffix != ".blend":
        raise ValueError("output must be a new .blend, not the production master")
    shot = sample_shot(scene, args)
    with (
        np.load(args.before, allow_pickle=False) as before,
        np.load(args.bake, allow_pickle=False) as bake,
    ):
        with args.before.open("rb") as source:
            digest = hashlib.sha256()
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if bake["source_sha256"].item() != digest.hexdigest():
            raise ValueError("bake belongs to a different input receipt")
        for name, original in shot.items():
            if not np.array_equal(before[name], original):
                raise ValueError(f"original scene has changed since export: {name}")
        for name in ("frame_ids", "outer_tri"):
            if not np.array_equal(bake[name], shot[name]):
                raise ValueError(f"bake doesn't match scene: {name}")
        vertices = bake["outer_xyz"]
        if vertices.shape != shot["outer_xyz"].shape or not np.isfinite(vertices).all():
            raise ValueError("invalid baked positions")
        make_candidate(scene, args, shot["frame_ids"], vertices)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output.absolute()))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["export", "import"])
    cli.add_argument("--inner", required=True)
    cli.add_argument("--outer", required=True)
    cli.add_argument("--first", type=int, required=True)
    cli.add_argument("--last", type=int, required=True)
    cli.add_argument("--escape", nargs=3, type=float)
    cli.add_argument("--before", type=Path)
    cli.add_argument("--bake", type=Path)
    cli.add_argument("-o", "--output", type=Path, required=True)
    args = cli.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    if args.action == "export":
        if args.escape is None:
            cli.error("--escape is required for export")
        export_shot(bpy.context.scene, args)
    else:
        if args.before is None or args.bake is None:
            cli.error("--before and --bake are required for import")
        import_shot(bpy.context.scene, args)


if __name__ == "__main__":
    main()
