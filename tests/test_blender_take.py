"""Test Codex still review, an interrupted capture and a real decoded sequence."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from astrally.blender_bridge import take
from astrally.blender_bridge.runner import run_blender_script
from astrally.blender_bridge.take_worker import frame_numbers, sample_count
from astrally.movie.project import sha256
from astrally.procedural.checkpoints import Checkpoints, publish


def test_preview_uses_blender_clock():
    assert frame_numbers(11, 19, False, None) == [11, 13, 15, 17, 19]
    assert frame_numbers(0, 2, False, None) == [0, 1, 2]
    assert frame_numbers(8, 8, False, None) == [8]
    assert frame_numbers(1, 240, False, [53, 189]) == [53, 189]
    assert list(frame_numbers(11, 13, True, None)) == [11, 12, 13]
    for bad in ([9], [11, 11], [12, 11], [14]):
        with pytest.raises(ValueError, match="--at"):
            frame_numbers(11, 13, False, bad)


def test_only_implicit_preview_samples_are_capped():
    options = dict(samples=None, sequence=False)
    assert sample_count(options, 4096, 32) == 32
    assert sample_count(options, 4, 16) == 4
    assert sample_count(dict(options, samples=64), 4096, 32) == 64
    assert sample_count(dict(options, sequence=True), 4096, 32) == 4096


def test_resume_requires_same_scene_and_settings(tmp_path):
    source, out = tmp_path / "shot.blend", tmp_path / "take"
    source.write_bytes(b"saved")
    request = dict(scene=sha256(source), samples=16)
    take._prepare(out, source, request, False)
    with pytest.raises(FileExistsError):
        take._prepare(out, source, request, False)
    take._prepare(out, source, request, True)
    with pytest.raises(ValueError, match="same saved scene"):
        take._prepare(out, source, dict(request, samples=8), True)
    (out / "world.blend").write_bytes(b"revision")
    with pytest.raises(ValueError, match="same saved scene"):
        take._prepare(out, source, request, True)
    assert source.read_bytes() == b"saved"


def test_only_verified_frames_reach_review(tmp_path):
    source, out = tmp_path / "shot.blend", tmp_path / "take"
    source.write_bytes(b"saved")
    request = dict(scene=sha256(source), backend="cycles-cpu", sequence=False)
    take._prepare(out, source, request, False)
    jobs = [dict(frame=11 + i, name=f"frame-{i:06d}") for i in range(2)]
    plan = dict(
        request=sha256(out / "request.json"),
        size=[80, 48],
        fps=30,
        view="AgX",
        samples=1,
        hybrid=False,
        jobs=jobs,
    )
    publish(out / "plan.json", plan)
    publish(out / "progress.json", dict(reused_frames=0))
    checks = Checkpoints(out / "plan.json", plan)
    checks.bind("5.3.1", ["cpu"])
    for i, job in enumerate(jobs):
        image = out / (job["name"] + ".png")
        Image.new("RGB", plan["size"], (50 * i, 20, 70)).save(image)
        checks.commit(i, dict(**job, seconds=0.5))
        if i == 0:
            with pytest.raises(ValueError, match="Incomplete"):
                take._finish(out, request)
    original = image.read_bytes()
    image.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed completed frame"):
        take._finish(out, request)
    assert not (out / "report.json").exists()
    image.write_bytes(original)
    result = take._finish(out, request)
    assert result["visual_review"] == "pending" and not result["release"]
    assert result["seconds_per_frame"] == 0.5
    assert Path(result["output"]).is_file()
    with pytest.raises(ValueError, match="Already complete"):
        take._prepare(out, source, request, True)


@pytest.mark.blender
@pytest.mark.skipif(os.environ.get("RUN_BLENDER") != "1", reason="requires Blender")
def test_blender_take_and_resume(tmp_path):
    scene = tmp_path / "shot.blend"
    script = tmp_path / "scene.py"
    script.write_text("""import bpy, sys
s = bpy.context.scene
s.frame_start, s.frame_end = 11, 15
s.render.resolution_x, s.render.resolution_y, s.render.fps = 160, 96, 30
s.cycles.use_denoising = False
c = s.objects["Cube"]
c.keyframe_insert(data_path="rotation_euler", frame=11)
c.rotation_euler.z = 1
c.keyframe_insert(data_path="rotation_euler", frame=15)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
""")
    built = run_blender_script(script, [str(scene)], ["--factory-startup", "--disable-autoexec"])
    assert built.success, built.stderr
    digest = sha256(scene)

    def invoke(*args):
        command = [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "blender",
            "--blend",
            str(scene),
            "--backend",
            "cycles-cpu",
            "--samples",
            "1",
            *args,
        ]
        return json.loads(subprocess.check_output(command, timeout=90))

    stills = tmp_path / "stills"
    preview = invoke("--preview", str(stills), "--at", "11", "13", "15")
    assert preview["size"] == [80, 48] and preview["frame_count"] == 3
    assert [row["frame"] for row in json.loads((stills / "report.json").read_text())["frames"]] == [
        11,
        13,
        15,
    ]
    out, partial = tmp_path / "full", tmp_path / "partial"
    full = invoke("--sequence", str(out))
    assert full["decoded"]["frames"] == 5 and full["decoded"]["fps"] == 30
    assert full["decoded"]["unique_frames"] == 5
    # Recreate the on-disk state just before the third receipt was committed.
    (partial / "completed").mkdir(parents=True)
    for file in (
        "world.blend",
        "request.json",
        "plan.json",
        "completed/scene.json",
        "completed/000000.json",
        "completed/000001.json",
        "frame-000000.png",
        "frame-000001.png",
        "frame-000002.png",
    ):
        shutil.copyfile(out / file, partial / file)
    first = partial / "frame-000000.png"
    before = first.stat().st_mtime_ns
    result = invoke("--sequence", str(partial), "--resume")
    assert result["reused_frames"] == 2 and first.stat().st_mtime_ns == before
    assert result["decoded"]["frames"] == 5
    assert len(list(partial.glob("unfinished-*.png"))) == 1
    assert sha256(scene) == digest
