"""Matched Blender Cloth baseline for the bundled scarf. Never save over the source."""

import hashlib
import json
import sys
import time
from pathlib import Path

import bpy

if not bpy.app.background or "--" not in sys.argv:
    raise ValueError("use a disposable Blender background session")
D = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
out = D / "classic"
s = bpy.context.scene
before = json.loads((D / "scarf.json").read_bytes())
with Path(bpy.data.filepath).open("rb") as source:
    if hashlib.file_digest(source, "sha256").hexdigest() != before["source_sha256"]:
        raise ValueError("fixture differs from exported source")
out.mkdir()
rate = before.pop("samples_per_frame", 1)
for m in before["layers"] + [before["body"]]:
    m["samples"] = m["samples"][::rate]
if before.get("body"):
    o = s.objects[before["body"]["name"]]
    o.modifiers.new("Collision", "COLLISION")
    o.collision.thickness_outer = 0.002
for m in before["layers"]:
    o = s.objects[m["name"]]
    g = o.vertex_groups.new(name="Pins")
    g.add(m["pins"], 1, "REPLACE")
    c = o.modifiers.new("Classic cloth", "CLOTH")
    c.settings.vertex_group_mass = g.name
    c.settings.quality = 12
    c.settings.mass = 0.14 * sum(p.area for p in o.data.polygons) / len(o.data.vertices)
    c.collision_settings.use_self_collision = True
    c.collision_settings.self_distance_min = 0.0005
    c.collision_settings.distance_min = 0.001
    c.point_cache.frame_start = 1
    c.point_cache.frame_end = 60
    m["targets"] = [[row[j] for j in m["pins"]] for row in m["samples"]]
    m["rest"] = m["samples"][0]
    m["samples"] = []
elapsed = 0
for f in range(1, 61):
    start = time.perf_counter()
    s.frame_set(f)
    for m in before["layers"]:
        o = s.objects[m["name"]].evaluated_get(bpy.context.evaluated_depsgraph_get())
        m["samples"].append([list(o.matrix_world @ v.co) for v in o.data.vertices])
    elapsed += time.perf_counter() - start
    s.render.filepath = str(out / f"{f:04d}.png")
    bpy.ops.render.render(write_still=True)
(out / "samples.json").write_text(json.dumps(before))
(out / "timing.json").write_text(json.dumps(dict(evaluate_and_capture_s=elapsed)))
