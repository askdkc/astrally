"""Blender worker for repeatable captures from one self-contained scene."""

import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def frame_numbers(start, end, sequence, at):
    if end < start or end - start >= 1_000_000:
        raise ValueError("Invalid scene frame range")
    if sequence:
        return range(start, end + 1)
    if at:
        if at != sorted(set(at)) or at[0] < start or at[-1] > end:
            raise ValueError("Choose increasing, distinct --at frames within the saved scene")
        return at
    return sorted({start + round((end - start) * i / 4) for i in range(5)})


def sample_count(options, saved, limit):
    return options["samples"] or (saved if options["sequence"] else min(saved, limit))


def capture(folder):
    import bpy

    package = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(package / "procedural"), str(package / "scripts")]
    from checkpoints import Checkpoints, digest, publish
    from cycles_device import configure, require_metal

    options = json.loads((folder / "request.json").read_bytes())
    if Path(bpy.data.filepath) != folder / "world.blend":
        raise ValueError("Wrong Blender snapshot")
    scene = bpy.context.scene
    render = scene.render
    if not scene.camera or render.use_border or render.use_multiview or scene.frame_step != 1:
        raise ValueError("Expected a camera, full frames, single view and frame step 1")
    # Factory files can have an empty sequencer and a standard brush asset path.
    if (
        (scene.sequence_editor and scene.sequence_editor.strips_all)
        or getattr(scene, "compositing_node_group", None)
        or bpy.data.libraries
        or any(bpy.data.file_path_map().values())
    ):
        raise ValueError("Use packed resources without external paths, compositor or sequencer")
    if render.fps_base != 1 or render.pixel_aspect_x != render.pixel_aspect_y:
        raise ValueError("Expected integer fps and square pixels")
    frames = frame_numbers(scene.frame_start, scene.frame_end, options["sequence"], options["at"])
    render.resolution_percentage = options["percent"]
    size = [n * options["percent"] // 100 for n in (render.resolution_x, render.resolution_y)]
    if min(size) < 1 or (options["sequence"] and any(n % 2 for n in size)):
        raise ValueError("Expected positive dimensions and even dimensions for MP4")
    backend = options["backend"]
    if backend == "eevee":
        render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = sample_count(options, scene.eevee.taa_render_samples, 16)
        samples = scene.eevee.taa_render_samples
        devices = [render.engine]
    else:
        devices = require_metal(scene) if backend == "cycles-metal" else [configure(scene, "cpu")]
        scene.cycles.samples = sample_count(options, scene.cycles.samples, 32)
        samples = scene.cycles.samples
    if options["samples"] and options["samples"] != samples:
        raise ValueError("Renderer cannot use the requested sample count")
    render.image_settings.media_type = "IMAGE"
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGBA" if render.film_transparent else "RGB"
    render.use_file_extension = True
    plan = dict(
        request=digest(folder / "request.json"),
        fps=render.fps,
        size=size,
        samples=samples,
        view=scene.view_settings.view_transform,
        hybrid=False,
        jobs=[dict(frame=f, name=f"frame-{i:06d}") for i, f in enumerate(frames)],
    )
    path = folder / "plan.json"
    if path.is_symlink() or (path.exists() and json.loads(path.read_bytes()) != plan):
        raise ValueError("Changed capture plan")
    if not path.exists():
        publish(path, plan)
    checkpoints = Checkpoints(path, plan)
    done, _ = checkpoints.prefix()
    checkpoints.bind(bpy.app.version_string, devices)
    publish(folder / "progress.json", dict(reused_frames=len(done)))
    with TemporaryDirectory(dir=folder) as temp:
        for index in range(len(done), len(frames)):
            job = plan["jobs"][index]
            start = time.monotonic()
            scene.frame_set(job["frame"])
            camera = scene.camera.name
            target = folder / (job["name"] + ".png")
            image = Path(temp) / target.name
            render.filepath = str(image)
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise ValueError("Incomplete Blender render")
            if scene.frame_current != job["frame"] or scene.camera.name != camera:
                raise ValueError("Camera or clock changed while rendering")
            if target.is_symlink():
                raise ValueError("Linked frame output")
            if target.exists():
                # Preserve a PNG left between publication and receipt on interruption.
                target.rename(folder / f"unfinished-{time.time_ns()}-{target.name}")
            image.rename(target)
            checkpoints.commit(
                index,
                dict(
                    **job,
                    camera=camera,
                    seconds=time.monotonic() - start,
                    lens_mm=scene.camera.data.lens,
                    camera_world=[list(row) for row in scene.camera.matrix_world],
                    exposure_ev=scene.view_settings.exposure,
                ),
            )


if __name__ == "__main__":
    capture(Path(sys.argv[-1]))
