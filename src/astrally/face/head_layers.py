"""Inspect the real Studio assembly in one camera frame, including hidden scalp."""

import json
import sys
from pathlib import Path


def inspect_layers(scene, dest):
    import numpy as np
    from mathutils.bvhtree import BVHTree

    from astrally.face import head_template, studio_head
    from astrally.face.head_blender import evaluated_points

    xyz = evaluated_points(scene, clay=True)
    studio = scene.get("head_template") == "studio"
    _, groups, _, *roles = (studio_head if studio else head_template).template()
    offset = 0
    parts = {}
    for name, (n, q) in groups.items():
        parts[name] = (xyz[offset : offset + n], q)
        offset += n
    head, q = parts["Head"]
    tree = BVHTree.FromPolygons(head.tolist(), q.tolist())
    if not studio:
        ears = [
            BVHTree.FromPolygons(parts[k][0].tolist(), parts[k][1].tolist())
            for k in ("Ear.R", "Ear.L")
        ]
    stats = {}
    for name in (
        ["Bob", "Lining", "Fringe.R", "Fringe.L", "Locks"]
        if studio
        else ["Bob", "Underhair", "Temple0", "Temple1", "Locks", "SideLocks"]
    ):
        v, faces = parts[name]
        other = BVHTree.FromPolygons(v.tolist(), faces.tolist())
        hits = tree.overlap(other)
        ids = np.unique([i for i, j in hits]).astype(int)
        stats[name] = dict(
            head_faces=len(ids),
            ear_r=int((roles[0][ids] == 3).sum())
            if studio
            else len({i for i, _ in ears[0].overlap(other)}),
            ear_l=int((roles[0][ids] == 4).sum())
            if studio
            else len({i for i, _ in ears[1].overlap(other)}),
        )
    # These are tube starts, not particle hair. Report the actual attachment surface separately.
    shell, q = parts["Bob"]
    bob = BVHTree.FromPolygons(shell.tolist(), q.tolist())
    roots = parts["Locks"][0].reshape(-1, 56, 12, 3)[:, 0].mean(axis=1)

    def distance(surface):
        a = np.array([surface.find_nearest(p)[-1] for p in roots])
        return dict(
            count=len(a),
            min_mm=float(a.min()),
            median_mm=float(np.median(a)),
            max_mm=float(a.max()),
        )

    result = dict(intersections=stats, locks_to_bob=distance(bob), locks_to_head=distance(tree))
    (dest / "contact.json").write_text(json.dumps(result, indent=2))


def capture(dest):
    import bpy
    from mathutils import Matrix, Vector

    from astrally.face import head_template, studio_head
    from astrally.face.head_template import frame
    from astrally.face.match_blender import inspect
    from astrally.scripts.cycles_device import require_metal

    scene = bpy.context.scene
    groups = (studio_head if scene.get("head_template") == "studio" else head_template).GROUPS
    inspect(scene, "Head")
    inspect_layers(scene, dest)
    require_metal(scene)
    cameras = json.loads((dest / "cameras.json").read_text())
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = True
    scene.render.use_persistent_data = True
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.use_border = False
    scene.render.use_compositing = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (1, 1, 1, 1)
    scene.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.46
    lamp = bpy.data.lights.new("Key", "AREA")
    lamp.energy = 1.27
    lamp.shape = "DISK"
    lamp.size = 0.4
    light = bpy.data.objects.new("Key", lamp)
    scene.collection.objects.link(light)
    light.location = (-0.22, -0.27, 0.25)
    light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
    hair = bpy.data.materials.new("Hair inspection")
    hair.use_nodes = True
    shader = hair.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (0.059, 0.052, 0.051, 1)
    shader.inputs["Roughness"].default_value = 0.63
    for name, code in groups.items():
        if code == 2:
            slot = scene.objects[name].material_slots[0]
            slot.link = "OBJECT"
            slot.material = hair
    camera = scene.camera
    camera.data.sensor_fit = "HORIZONTAL"
    for layer in ("head", "hair", "assembly"):
        for name, code in groups.items():
            scene.objects[name].hide_render = (layer == "head" and code == 2) or (
                layer == "hair" and code != 2
            )
        for name, c in cameras.items():
            w, h = c["width"], c["height"]
            scene.render.resolution_x = w
            scene.render.resolution_y = h
            camera.data.ortho_scale = w / c["px_m"]
            right, down, axis = map(Vector, frame(c["yaw"], c["pitch"], c["roll"]) * [1, -1, -1])
            camera.location = (
                axis * 2 + (right * (w / 2 - c["cx"]) + down * (h / 2 - c["cy"])) / c["px_m"]
            )
            camera.rotation_euler = Matrix((right, -down, axis)).transposed().to_euler()
            scene.render.filepath = str(dest / f"{name}-{layer}.png")
            if "FINISHED" not in bpy.ops.render.render(write_still=True):
                raise ValueError("Missing layer capture")


def run(scene, dest, cameras):
    import numpy as np
    from PIL import Image

    from astrally.blender_bridge.runner import run_blender_script, verify_metal_traces
    from astrally.movie.project import sha256

    from .head_check import VIEWS

    if cameras.keys() != VIEWS.keys():
        raise ValueError("Eight cameras required for head and hair")
    scene = scene.resolve(strict=True)
    digest = sha256(scene)
    dest = dest.resolve()
    dest.mkdir()
    (dest / "cameras.json").write_text(json.dumps(cameras, indent=2))
    result = run_blender_script(
        Path(__file__).resolve(),
        [str(dest)],
        blender_args=["--factory-startup", "--disable-autoexec", "--debug-cycles", str(scene)],
        render=True,
        cycles_device="metal",
        timeout=900,
    )
    log = dest / "blender.log"
    log.write_text(result.stdout + result.stderr)
    if not result.success:
        raise ValueError(log.read_text()[-1600:])
    verify_metal_traces(log, 24)
    hashes = {}
    rows = {}
    for key, c in cameras.items():
        masks = []
        for layer in ("head", "hair", "assembly"):
            f = dest / f"{key}-{layer}.png"
            with Image.open(f) as im:
                if im.mode != "RGBA" or im.size != (c["width"], c["height"]) or not im.getbbox():
                    raise ValueError(f"Invalid {f}")
                masks.append(np.array(im)[:, :, 3] >= 128)
            hashes[f.name] = sha256(f)
        head, hair, combined = masks
        union = head | hair
        rows[key] = dict(
            shared_pixels=int((hair & head).sum()),
            outside_head=int((hair & ~head).sum()),
            silhouette_delta=int((combined ^ union).sum()),
            union=int(union.sum()),
        )
    if sha256(scene) != digest or json.loads((dest / "cameras.json").read_text()) != cameras:
        raise ValueError("Scene or camera changed")
    report = dict(
        scene=digest,
        views=rows,
        hashes=hashes,
        contact=json.loads((dest / "contact.json").read_text()),
        visual_review="pending",
    )
    (dest / "layers.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    capture(Path(sys.argv[-1]))
