"""Technical turntable diagnostics on small, independently controlled inputs."""

import asyncio
import json
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.production import turntable, volume


def pin(path):
    return dict(file=path.name, sha256=sha256(path))


def plan_dict():
    empty = dict(file="missing", sha256="0" * 64)
    return dict(
        version="astrally.turntable/1",
        original_video=empty,
        first_frame=1,
        crop=dict(x=3, y=1, width=48, height=64),
        frames=[dict(yaw=a, mask=empty) for a in [0, 0, *np.arange(22.5, 361, 22.5).tolist()]],
        regions={"head": dict(x=13, y=10, width=22, height=12)},
    )


@pytest.fixture
def turn(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg and ffprobe are required")
    body = dict(
        version="astrally.world-mesh/1",
        vertices=[[x, y, z] for x in (-0.16, 0.16) for y in (-0.12, 0.12) for z in (-0.36, 0.36)],
        faces=[[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]],
        colors_srgb=[[255, 255, 255]] * 8,
    )
    plan = plan_dict()
    plan["focal_px"] = 160
    cameras = turntable.Plan.model_validate(plan)
    # One excluded frame, an odd crop and a saturated comparison panel.
    clip = np.full((len(plan["frames"]) + 1, 66, 100, 3), [255, 0, 0], np.uint8)
    for i, frame in enumerate(plan["frames"]):
        _, alpha = volume.render(body, cameras.camera(i), (48, 64), [0, 0, 0, 255])
        m = np.uint8(alpha >= 0.5) * 255
        path = tmp_path / f"mask-{i}.png"
        Image.fromarray(m).save(path)
        frame["mask"] = pin(path)
        clip[i + 1, 1:65, 3:51] = m[:, :, None]
    video = tmp_path / "source.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "100x66",
            "-i",
            "pipe:0",
            "-c:v",
            "png",
            str(video),
        ],
        input=clip.tobytes(),
        check=True,
    )
    plan["original_video"] = pin(video)
    path = tmp_path / "turn.json"
    path.write_text(json.dumps(plan))
    (tmp_path / "white.json").write_text(json.dumps(body))
    (tmp_path / "black.json").write_text(json.dumps(dict(body, colors_srgb=[[0, 0, 0]] * 8)))
    return path


@pytest.mark.parametrize("direction", [1, -1])
def test_split_uses_angle_not_time(direction):
    p = plan_dict()
    for f in p["frames"]:
        f["yaw"] *= direction
    a, b = turntable.Plan.model_validate(p).split()
    assert a == [0, 3, 5, 7, 9, 11, 13, 15]
    assert b == [2, 4, 6, 8, 10, 12, 14, 16]
    assert set(a).isdisjoint(b)
    p["frames"][2]["yaw"] = 0
    with pytest.raises(ValueError, match="coverage"):
        turntable.Plan.model_validate(p).split()
    p["frames"][-1]["yaw"] = 0
    with pytest.raises(ValueError, match="monotone"):
        turntable.Plan.model_validate(p).split()


def test_perspective_depth_and_interpolation(monkeypatch):
    view = volume.TurnCamera(azimuth=0, width=1, axis_x=39, focal_px=80)
    xyz = np.array([[0.1, -0.5, 0], [0.1, 0, 0], [0.1, 1, 0]])
    assert np.allclose(view.project(xyz, (80, 80))[:, 0], [55, 47, 43])
    with pytest.raises(ValueError, match="camera plane"):
        view.project(np.array([[0, -1, 0]]), (80, 80))
    # Fixed screen weights. The nearer vertex must contribute more color.
    monkeypatch.setattr(
        volume.mesh_scan,
        "surface",
        lambda *args: (np.array([0]), np.array([[1 / 3, 1 / 3, 1 / 3]], dtype=np.float32)),
    )
    _, _, weights = volume._buffers(dict(vertices=xyz, faces=[[0, 1, 2]]), view, (80, 80), False)
    assert np.allclose(weights, [[4 / 7, 2 / 7, 1 / 7]])


def test_build_uses_only_fit_images_and_reopens_mesh(turn, tmp_path):
    out = tmp_path / "scan"
    result = turntable.run(turn, out, resolution=40)
    assert result["diagnostic_only"] and not result["art_approved"]
    assert result["fit"][0] == 1 and result["reserved"][0] == 3
    assert result["mesh_sha256"] == sha256(out / "mesh.json")
    assert (out / "reference.png").is_file() and (out / "weakest-difference.png").is_file()
    saved = read_json(out / "frames.json")["frames"]
    assert [r["frame"] for r in saved] == list(range(1, 19))
    assert result["summary"]["all"]["whole"]["iou"]["minimum"] > 0.8
    with pytest.raises(FileExistsError):
        turntable.run(turn, out)
    # Modify a held-out mask. Evaluation must change, but fitting and color cannot.
    p = read_json(turn)
    path = tmp_path / p["frames"][2]["mask"]["file"]
    im = Image.open(path).copy()
    im.paste(255, (0, 0, 15, 64))
    im.save(path)
    p["frames"][2]["mask"] = pin(path)
    turn.write_text(json.dumps(p))
    changed = turntable.run(turn, tmp_path / "modified", resolution=40)
    assert changed["mesh_sha256"] == result["mesh_sha256"]
    assert changed["summary"]["fit"] == result["summary"]["fit"]
    assert changed["clipped"] == [3]
    assert changed["summary"]["reserved"]["whole"]["iou"]["worst_frame"] == 3
    assert not changed["measurements_passed"]


@pytest.mark.usefixtures("standalone_install")
def test_replay_cli_detects_color_regression_without_geometry_loss(turn, tmp_path):
    out = tmp_path / "check"
    args = [
        sys.executable,
        "-m",
        "astrally.cli",
        "--json",
        "board",
        "turntable",
        str(turn),
        str(out),
        "--mesh",
        str(tmp_path / "black.json"),
        "--previous",
        str(tmp_path / "white.json"),
    ]
    run = subprocess.run(args, capture_output=True, text=True)
    assert run.returncode == 1, run.stderr
    result = json.loads(run.stdout)
    assert result == read_json(out / "report.json")
    assert result["summary"]["all"]["whole"]["iou"]["minimum"] == 1
    assert result["summary"]["all"]["head"]["rgb"]["mean"] == 0
    assert len(result["regressions"]) == 36
    assert {r["metric"] for r in result["regressions"]} == {"rgb"}
    assert not result["measurements_passed"]


def test_stale_inputs_and_invalid_regions(turn, tmp_path):
    p = read_json(turn)
    p["regions"]["head"]["x"] = 47
    with pytest.raises(ValueError, match="exceeds"):
        turntable.Plan.model_validate(p).split()
    p = read_json(turn)
    mask = tmp_path / p["frames"][3]["mask"]["file"]
    Image.new("L", (48, 64), 127).save(mask)
    with pytest.raises(ValueError, match="stale"):
        turntable.run(turn, tmp_path / "stale")
    p["frames"][3]["mask"] = pin(mask)
    turn.write_text(json.dumps(p))
    with pytest.raises(ValueError, match="background"):
        turntable.run(turn, tmp_path / "bad")
    (tmp_path / "source.mov").write_bytes(b"changed")
    with pytest.raises(ValueError, match="stale"):
        turntable.run(turn, tmp_path / "wrong")


@pytest.mark.usefixtures("standalone_install")
def test_mcp_preflight(turn, tmp_path):
    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    server = create_server(tmp_path.resolve())
    result = asyncio.run(server.call_tool("astrally_turntable", dict(plan=turn.name, out="review")))
    assert json.loads(result[0].text)["measurements_passed"] is None
    assert (tmp_path / "review" / "reference.png").exists()
    assert not (tmp_path / "review" / "mesh.json").exists()


def test_closeup_regression_pins_shared_vertices_across_angles():
    region = turntable.Box(x=14, y=5, width=12, height=10)
    cameras = {
        i: volume.TurnCamera(azimuth=yaw, width=1, axis_x=20) for i, yaw in enumerate([0, 90])
    }
    ref = np.zeros((40, 40), bool)
    ref[6:14, 15:25] = True
    before = ref.copy()
    before[18:36, 10:30] = True
    after = ref.copy()
    after[8, 16] = False
    assert turntable._weaker_regions({"head": region}, {0: ref}, {0: before}, {0: after}) == [
        "head"
    ]
    # The second vertex is outside the front box but inside it in profile.
    v = np.array([[0, 0.3, 0.25], [0.3, 0, 0.25], [0, 0, -0.3]])
    changed = v + 0.002
    result = turntable._protect(
        dict(vertices=v), dict(vertices=changed), cameras, (40, 40), 2, [region]
    )
    assert np.allclose(result["vertices"], [v[0], v[1], changed[2]])


def test_inspection_rejects_incomplete_turn_and_invalid_mask_path(turn, tmp_path):
    plan = read_json(turn)
    plan["first_frame"] += 1
    turn.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="complete turn"):
        turntable.run(turn, tmp_path / "truncated")
    plan["frames"][0]["mask"]["file"] = "../outside.png"
    with pytest.raises(ValueError, match="recipe directory"):
        turntable.Plan.model_validate(plan)


def test_exact_replay_is_never_approval(turn, tmp_path):
    result = turntable.run(turn, tmp_path / "ok", mesh=tmp_path / "white.json")
    assert result["measurements_passed"]
    assert result["summary"]["all"]["whole"]["iou"]["minimum"] == 1
    assert not result["art_approved"] and result["diagnostic_only"]
