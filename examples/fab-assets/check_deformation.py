"""Measure reversible joint probes on the unmodified local Modern asset, without rendering."""

import json
import runpy
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[2]
assets = runpy.run_path(str(Path(__file__).with_name("inspect_meshes.py")))
worker = runpy.run_path(str(ROOT / "src/astrally/production/_studio_performance.py"))
manifest = json.loads((Path(__file__).with_name("sources.json")).read_text())
item = next(row for row in manifest["assets"] if row["id"] == "modern")
source = next(file for file in item["files"] if file["path"].endswith("girl.blend"))
path = assets["verified"](source)
if not bpy.app.background:
    raise ValueError("Run in a disposable Blender process")
bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
scene = bpy.context.scene


def control(bone, amount):
    return dict(bone=bone, axis="X", degrees=[0, amount, 0])


test = dict(
    rig="root",
    views={},
    smile=[control("lip_up_2_l", 10), control("lip_up_2_r", -10)],
    run=[
        control("thigh_l", 18),
        control("thigh_r", -18),
        control("calf_l", 24),
        control("calf_r", 8),
    ],
    wave=[control("lowerarm_l", 18), control("hand_l", 15)],
)
report = worker["exercise"](scene, dict(probes={"modern": test}, scratch=False), None)
print(
    "ASTRALLY_FAB_DEFORMATION",
    json.dumps(
        dict(
            sha256=source["sha256"],
            measurements=report,
            topology=worker["topology"](scene),
            scope="vertex response and return only",
            art_approved=False,
        )
    ),
)
