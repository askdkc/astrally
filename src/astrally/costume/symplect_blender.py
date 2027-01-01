"""Blender -P adapter. Only the new copy gets a final overwrite cache modifier."""

import argparse
import hashlib
import json
import runpy
import struct
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def topology(mesh):
    return len(mesh.vertices), [list(p.vertices) for p in mesh.polygons]


def binding(obj):
    mesh = obj.data
    data = [
        topology(mesh),
        [[uv.name, [list(v.uv) for v in uv.data]] for uv in mesh.uv_layers],
        [s.material.name if s.material else None for s in obj.material_slots],
        [p.material_index for p in mesh.polygons],
        [g.name for g in obj.vertex_groups],
        [[(g.group, g.weight) for g in v.groups] for v in mesh.vertices],
        [
            (m.name, m.object.name if m.object else None)
            for m in obj.modifiers
            if m.type == "ARMATURE"
        ],
    ]
    return hashlib.sha256(encoded(data)).hexdigest()


def evaluated(obj, scale):
    target = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = target.to_mesh()
    try:
        if topology(mesh) != topology(obj.data):
            raise ValueError(f"evaluated topology differs: {obj.name}")
        return [
            list((target.matrix_world @ v.co) * scale) for v in mesh.vertices
        ], target.matrix_world.copy()
    finally:
        target.to_mesh_clear()


def capture(config):
    scene = bpy.context.scene
    first, last = config["first"], config["last"]
    if not 0 <= first <= last < first + 1000:
        raise ValueError("invalid frame range")
    shot = dict(config)
    del shot["last"]
    shot.update(
        version="astrally.garment/1",
        source_sha256=sha(Path(bpy.data.filepath)),
        fps=scene.render.fps / scene.render.fps_base,
    )
    if config.get("body"):
        shot["body"] = {"name": config["body"]}
    meshes = shot["layers"] + ([shot["body"]] if shot.get("body") else [])
    if len({m["name"] for m in meshes}) != len(meshes):
        raise ValueError("duplicate mesh")
    for m in meshes:
        obj = scene.objects[m["name"]]
        if obj.type != "MESH" or obj.library or obj.data.library:
            raise ValueError("expected local mesh")
        m["binding_sha256"] = binding(obj)
        obj.data.calc_loop_triangles()
        m["triangles"] = [list(t.vertices) for t in obj.data.loop_triangles]
        m["samples"] = []
    drivers = {}
    for layer in shot["layers"]:
        name = layer.pop("pin_object", None)
        if name:
            driver = scene.objects[name]
            if name == layer["name"] or topology(driver.data) != topology(
                scene.objects[layer["name"]].data
            ):
                raise ValueError("pin_object must be a separate, corresponding rigged mesh")
            drivers[layer["name"]] = driver
            layer["targets"] = []
    rate = shot.get("samples_per_frame", 1)
    if type(rate) is not int or rate not in (1, 2, 4, 8, 16) or (last - first) * rate >= 1000:
        raise ValueError("invalid cache sampling rate")
    for i in range((last - first) * rate + 1):
        scene.frame_set(first + i // rate, subframe=(i % rate) / rate)
        for m in meshes:
            xyz, _ = evaluated(scene.objects[m["name"]], scene.unit_settings.scale_length)
            m["samples"].append(xyz)
            if m["name"] in drivers:
                driver, _ = evaluated(drivers[m["name"]], scene.unit_settings.scale_length)
                m["targets"].append([driver[k] for k in m["pins"]])
    return shot


def playback_engine():
    # Locate the companion of this adapter, never an executable named by a cache.
    script = Path(__file__).resolve()
    if script.parents[2].name == "src":
        root = script.parents[3]
    else:
        root = script.parents[5] / "share/astrally"
    return root / "native/symplect-garment/target/release/symplect-garment"


def apply(args):
    scene = bpy.context.scene
    source = json.loads(args.shot.read_bytes())
    summary, rows = json.loads((args.cache / "cache.json").read_bytes())
    report = json.loads((args.cache / "report.json").read_bytes())
    engine = playback_engine()
    if (
        sha(args.shot) != summary["input_sha256"]
        or sha(Path(bpy.data.filepath)) != source["source_sha256"]
        or sha(engine) != summary["engine_sha256"]
        or report.get("playback_contact") != summary["contact"]
        or not summary["technical_pass"]
        or summary["solver"] == "audit"
        or summary.get("contact", {}).get("intervals") != len(rows) - 1
        or summary["contact"]["thickness"] != [0, 0, 0]
        or summary["contact"]["thickness_swept"] != [0, 0, 0]
        or any(report.get(k) != v for k, v in summary.items())
        or report["lispect"]["status"] != "proved"
        or report["cache_sha256"] != sha(args.cache / "cache.json")
        or len(rows) != len(source["layers"][0]["samples"])
    ):
        raise ValueError("unverified cache or changed source")
    rate = source.get("samples_per_frame", 1)
    layers = source["layers"]
    meshes = layers + ([source["body"]] if source.get("body") else [])
    scale = scene.unit_settings.scale_length
    local = [[] for m in layers]
    for i, row in enumerate(rows):
        if not row["ok"] or row["frame"] != source["first"] + i / rate:
            raise ValueError("incomplete garment sequence")
        scene.frame_set(source["first"] + i // rate, subframe=(i % rate) / rate)
        for k, m in enumerate(meshes):
            obj = scene.objects[m["name"]]
            xyz, matrix = evaluated(obj, scale)
            if xyz != m["samples"][i] or (i == 0 and binding(obj) != m["binding_sha256"]):
                raise ValueError(f"source changed: {obj.name}")
            if k < len(layers):
                inverse = matrix.inverted()
                local[k].append([inverse @ (Vector(v) / scale) for v in row["xyz"][k]])
    args.out.mkdir()
    for k, m in enumerate(layers):
        obj = scene.objects[m["name"]]
        path = (args.out / f"layer-{k}.pc2").resolve()
        with path.open("xb") as f:
            f.write(
                struct.pack(
                    "<12siiffi", b"POINTCACHE2", 1, len(obj.data.vertices), 0.0, 1.0, len(rows)
                )
            )
            for sample in local[k]:
                for v in sample:
                    f.write(struct.pack("<3f", *v))
        mod = obj.modifiers.new("Symplect3D review", "MESH_CACHE")
        mod.cache_format = "PC2"
        mod.filepath = str(path)
        # SCENE playback evaluates frame * frame_scale - frame_start.
        mod.frame_start = source["first"] * rate
        mod.frame_scale = rate
        mod.deform_mode = "OVERWRITE"
        mod.interpolation = "LINEAR"
        mod.forward_axis = "POS_Y"
        mod.up_axis = "POS_Z"
    scene.frame_set(source["first"])
    path = args.out.resolve() / "review.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    worst = 0.0
    playback = []
    for i, row in enumerate(rows):
        playback.append([])
        scene.frame_set(source["first"] + i // rate, subframe=(i % rate) / rate)
        for k, m in enumerate(meshes):
            obj = scene.objects[m["name"]]
            if i == 0 and binding(obj) != m["binding_sha256"]:
                raise ValueError("binding changed on reload")
            xyz, _ = evaluated(obj, scale)
            playback[-1].append(xyz)
            expected = row["xyz"][k] if k < len(layers) else m["samples"][i]
            worst = max(
                worst,
                max((Vector(a) - Vector(b)).length for a, b in zip(xyz, expected, strict=True)),
            )
    if worst > 1e-6:
        raise ValueError(f"cache playback differs by {worst} m")
    # Even a sub-micron cache difference can put a contact below its floor.
    protocol = runpy.run_path(str(Path(__file__).with_name("garment_protocol.py")))
    contact = protocol["replay"](
        engine,
        summary["settings"],
        layers,
        source.get("body"),
        playback,
        expected=rows if worst == 0 else None,
    )
    with (args.out / "reopened.json").open("xb") as f:
        f.write(
            encoded(
                dict(
                    blend_sha256=sha(path),
                    cache_sha256=report["cache_sha256"],
                    frames=len(rows),
                    max_error_m=worst,
                    playback_contact=contact,
                    art_review="pending",
                )
            )
        )


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export")
    export.add_argument("config", type=Path)
    restore = actions.add_parser("apply")
    restore.add_argument("shot", type=Path)
    restore.add_argument("cache", type=Path)
    for action in (export, restore):
        action.add_argument("out", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    if args.action == "export":
        shot = capture(json.loads(args.config.read_bytes()))
        with args.out.open("xb") as f:
            f.write(encoded(shot))
    else:
        apply(args)


if __name__ == "__main__":
    main()
