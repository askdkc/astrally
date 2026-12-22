"""Compare two actual captures of a saved face with the pinned synthetic portrait."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

REFERENCE = Path(__file__).resolve().parents[1] / "examples/face-benchmark"
PINS = {
    "front": "13bf8ab2150d7a1b9265904c12dc8579ea30567863b5f553886d70b9c526b3d9",
    "oblique": "2cba94be63dc1c2a84acf3ed6fabae660613f41f96bf7590a0f6ed764c133e62",
}
ANGLES = {"front": 0, "oblique": -38}


def capture():
    import bpy
    from mathutils import Vector

    from astrally.scripts.cycles_device import require_metal

    output, *centre = sys.argv[sys.argv.index("--") + 1 :]
    target = Vector(tuple(map(float, centre)))
    scene = bpy.context.scene
    if scene.render.use_sequencer and scene.sequence_editor and scene.sequence_editor.strips:
        raise ValueError("Use a scene without sequencer substitutions")
    scene.render.use_compositing = False
    devices = require_metal(scene)
    scene.cycles.samples = 32
    scene.cycles.seed = 0
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 768, 1024
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.render.use_border = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    camera = bpy.data.cameras.new("Reference comparison")
    camera.sensor_fit = "VERTICAL"
    camera.sensor_height = 24
    camera.lens = 92
    obj = bpy.data.objects.new("Reference comparison", camera)
    scene.collection.objects.link(obj)
    scene.camera = obj
    scene.render.use_persistent_data = True
    for name, angle in ANGLES.items():
        yaw = math.radians(angle)
        obj.location = target + Vector((math.sin(yaw), -math.cos(yaw), 0)) * 1.45
        obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(Path(output) / f"{name}.png")
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise RuntimeError(f"Failed to render {name}")
    data = dict(
        devices=devices,
        blender=bpy.app.version_string,
        frame=scene.frame_current,
        target_m=list(target),
        yaw_degrees=ANGLES,
        distance_m=1.45,
        lens_mm=camera.lens,
        sensor_height_mm=camera.sensor_height,
        samples=scene.cycles.samples,
    )
    (Path(output) / "camera.json").write_text(json.dumps(data, indent=2))


def render(scene, folder, centre):
    from astrally.blender_bridge.runner import run_blender_script, verify_metal_traces

    result = run_blender_script(
        Path(__file__).resolve(),
        [str(folder), *map(str, centre)],
        blender_args=["--factory-startup", "--disable-autoexec", "--debug-cycles", str(scene)],
        render=True,
        cycles_device="metal",
    )
    log = folder / "blender.log"
    log.write_text(result.stdout + result.stderr)
    if not result.success:
        raise RuntimeError(log.read_text()[-1400:])
    verify_metal_traces(log, len(ANGLES))


def ratios(marks):
    """Report 2D spans as a percentage of eye-centre spacing in the same view."""
    left, right = marks["image_left"], marks["image_right"]
    scale = (right[0] - left[0]) * 768
    mid_y = (left[1] + right[1]) / 2
    if scale < 24 or abs(right[1] - left[1]) * 1024 > 0.18 * scale:
        raise ValueError("Expected two level, separated eyes")
    raw = {
        "left_eye_height": left[3] * 1024,
        "right_eye_height": right[3] * 1024,
        "nose_width": marks["nose"][2] * 768,
        "eye_to_nose_base": (marks["nose"][1] + marks["nose"][3] / 2 - mid_y) * 1024,
        "mouth_width": marks["mouth"][2] * 768,
        "lip_height": marks["lips"][3] * 1024,
        "eye_to_mouth": (marks["mouth"][1] - mid_y) * 1024,
        "eye_to_chin": (marks["contour"][1] + marks["contour"][3] / 2 - mid_y) * 1024,
    }
    if any(not math.isfinite(v) or v <= 0 for v in raw.values()):
        raise ValueError("Invalid landmark measurement")
    return {k: round(v * 100 / scale, 2) for k, v in raw.items()}


def compare(folder):
    from PIL import Image

    from astrally.face.avatar import HERE
    from astrally.movie.project import sha256
    from astrally.scripts.cel_law import verify_program

    views = {}
    seen = set()
    with TemporaryDirectory() as tmp:
        detector = Path(tmp) / "detect"
        subprocess.run(
            [
                "/usr/bin/clang",
                "-fobjc-arc",
                "-framework",
                "Foundation",
                "-framework",
                "Vision",
                "-framework",
                "CoreVideo",
                HERE / "landmarks.m",
                "-o",
                detector,
            ],
            check=True,
            timeout=60,
        )
        for name, digest in PINS.items():
            view = views[name] = {}
            for role, root in (("reference", REFERENCE), ("capture", folder)):
                path = root / f"{name}.png"
                pin = sha256(path)
                if role == "reference" and pin != digest:
                    raise ValueError(f"Changed face reference: {name}")
                with Image.open(path) as image:
                    pixels = (
                        image.convert("RGBa")
                        if image.mode == "RGBA"
                        else image.convert("RGBA").convert("RGBa")
                    )
                    if image.size != (768, 1024) or pixels.tobytes() in seen:
                        raise ValueError(f"Wrong size or reused face pixels: {path}")
                    seen.add(pixels.tobytes())
                marks = json.loads(
                    subprocess.check_output([detector, "--benchmark", path], timeout=40)
                )
                if sha256(path) != pin:
                    raise ValueError("Image changed during analysis")
                view[role] = dict(sha256=pin, marks=marks, ratios=ratios(marks))
            ref, actual = view["reference"]["ratios"], view["capture"]["ratios"]
            view["delta"] = {k: round(actual[k] - ref[k], 2) for k in ref}
    # A proof of coverage only. No claim of likeness or artistic acceptance.
    counts = [len(view["delta"]) for view in views.values()]
    program = (
        "(defthm portrait-coverage ((views i64)) (requires (= views 2)) "
        f"(and (= views {len(views)}) (= {len(seen)} 4) (= {min(counts)} 8) "
        f"(= {max(counts)} 8)))"
    )
    proof = verify_program(program, 1, subject="face benchmark coverage")
    return dict(views=views, coverage=dict(**proof, program=program))


def main():
    from astrally.movie.project import read_json, sha256

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, help="create-3d --json result")
    parser.add_argument("scene", type=Path, help="The corresponding staged .blend")
    parser.add_argument("folder", type=Path, help="Fresh measurement folder")
    parser.add_argument("--centre-m", nargs=3, type=float, required=True, metavar=("X", "Y", "Z"))
    args = parser.parse_args()
    scene, folder = args.scene.resolve(), args.folder.resolve()
    digest = sha256(scene)
    stage = read_json(args.stage)
    guard = stage["model_guard"]
    if (
        stage["success"] is not True
        or stage["sha256"] != digest
        or guard["source_sha256"] != digest
        or guard["status"] != "proved"
        or not any(stage["parts"][key]["kind"] == "face" for key in guard["required_parts"])
    ):
        raise ValueError("Use a measured face on the exact staged revision")
    for name, pin in PINS.items():
        if sha256(REFERENCE / f"{name}.png") != pin:
            raise ValueError(f"Changed face reference: {name}")
    folder.mkdir(parents=True, exist_ok=False)
    render(scene, folder, args.centre_m)
    result = compare(folder)
    if sha256(scene) != digest:
        raise ValueError("Changed staged revision during capture")
    result.update(
        source_sha256=digest,
        camera=read_json(folder / "camera.json"),
        certified=False,
        reference_origin="generated",
        units="eye-centre spacing = 100 in each view",
        review="pending",
        calibrated=False,
    )
    (folder / "report.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({name: row["delta"] for name, row in result["views"].items()}, indent=2))


if __name__ == "__main__":
    if "bpy" in sys.modules and "--" in sys.argv:
        capture()
    else:
        main()
