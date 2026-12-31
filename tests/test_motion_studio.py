"""Shared motion API, playback timing and project-scoped MCP round trips."""

import asyncio
import json
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from runpy import run_path

import numpy as np
import pytest

from astrally.motion import director, inspect, library
from astrally.movie.project import read_json, sha256

ROOT = Path(__file__).resolve().parents[1]


def write(path, data):
    path.write_text(json.dumps(data))
    return path


def tracks():
    frames = []
    for i in range(120):
        # A pan, rotation and zoom with independent object clocks.
        axis = complex(1, i / 100)

        def point(x, y=0, axis=axis, i=i):
            p = i + complex(x, y) * axis
            return [p.real, p.imag]

        frames.append(
            dict(
                ordinal=i,
                pts=str(Fraction(i, 60)),
                anchors=[point(0), point(100)],
                marks=dict(
                    hand=point(i * 24 // 60),
                    head=point(i),
                    hair=point(i // 3),
                    foot=point(0, 2),
                    prop=point(i + int(i >= 70) * 9),
                ),
            )
        )
    return dict(
        version="astrally.muse-observations/1",
        source_sha256="a" * 64,
        cut_ordinals=[],
        end_pts="2",
        frames=frames,
    )


def test_mixed_cadence_holds_contact_and_gaps(tmp_path):
    data = tracks()
    src = write(tmp_path / "tracks.json", data)
    hand, head, *_ = inspect.inspect(src)["checks"]
    assert hand["effective_fps"] == 24 and "UNEXPECTED_CADENCE" in hand["codes"]
    assert head["effective_fps"] == 60 and head["status"] == "no_flag"
    checks = [
        dict(part="hand", expected_fps=24),
        dict(part="hair", every=3),
        dict(part="foot", expected_fps=0),
        dict(part="head", changes=list(range(1, 120))),
        dict(part="prop", relative_to="head", max_drift_px=3, max_acceleration=12000),
    ]
    plan = write(tmp_path / "plan.json", dict(source_sha256=data["source_sha256"], checks=checks))
    report = inspect.inspect(src, plan=plan)
    assert report["findings"] == 1 and report["unresolved"] == 0
    last = report["checks"][-1]
    assert last["codes"] == ["CONTACT_DRIFT", "ACCELERATION_SPIKE"]
    assert last["drift"] == [[70, 120]]
    data["frames"][30]["marks"]["hand"] = None
    write(src, data)
    result = inspect.inspect(src, plan=plan)
    assert result["unresolved"] == 1 and result["checks"][0]["unobserved"] == [[30, 31]]
    with pytest.raises(ValueError, match="Missing"):
        library.extract(src, tmp_path, "test", "hand.x")
    data["cut_ordinals"] = [60]
    write(src, data)
    assert len(inspect.inspect(src)["checks"]) == 10
    with pytest.raises(ValueError, match="shot"):
        inspect.inspect(src, plan=plan)
    with pytest.raises(ValueError, match="cut"):
        library.extract(src, tmp_path, "test", "hand.x")
    with pytest.raises(ValueError, match="different source"):
        inspect.inspect(src, plan=write(plan, dict(source_sha256="b" * 64, checks=checks)))


def test_timed_lips_and_hair(tmp_path):
    folder = ROOT / "examples/muse-motion"
    picture = run_path(str(folder / "make_observations.py"))["picture"]
    plan = read_json(folder / "review.json")
    plan["source_sha256"] = "a" * 64
    data = dict(
        tracks(), frames=[picture(i, 10 if i in (8, 17) else 0) for i in range(24)], end_pts="1"
    )
    result = inspect.inspect(
        write(tmp_path / "data.json", data), plan=write(tmp_path / "plan.json", plan)
    )
    assert [r["codes"] for r in result["checks"]] == [["HAIR_FROZEN"], ["LIP_TIMING_OFFSET"]]


def world_file(tmp_path):
    from test_japanimation_world import shot

    return write(tmp_path / "world.json", shot())


def mesh_file(tmp_path):
    from test_direct_shot import packet, spec

    data = spec()
    for item, content in [
        (data["reference"], b"private reference"),
        (data["source"]["poses"][0], packet()),
    ]:
        file = tmp_path / item["file"]
        file.write_bytes(content)
        item["sha256"] = sha256(file)
    return write(tmp_path / "mesh.json", data)


def test_motion_library_round_trip_and_constraints(tmp_path):
    src = world_file(tmp_path)
    folder = tmp_path / "library"
    pin = sha256(src)
    motion = library.extract(src, folder, "turn-head", "node.head.yaw", tags=["slow"])
    entry = Path(motion["out"])
    assert library.search(folder, "head SLOW")["total"] == 1
    assert library.search(folder, "fast")["total"] == 0
    with pytest.raises(ValueError, match="new .json"):
        library.extract(src, folder, "turn-head", "node.head.yaw")
    out = tmp_path / "new.json"
    with pytest.raises(ValueError, match="amplitude"):
        library.apply(entry, src, out, target="camera.lens_mm")
    with pytest.raises(ValueError, match="contact"):
        library.apply(entry, src, out, target="node.toe.x", amplitude=1)
    with pytest.raises(ValueError, match="lens"):
        library.apply(entry, src, out, target="camera.lens_mm", amplitude=-45)
    assert not out.exists()
    library.apply(entry, src, out, target="camera.lens_mm", amplitude=12)
    camera = read_json(out)["camera"]
    assert camera["lens_mm"][0] == dict(frame=10, value=36)
    assert camera["lens_mm"][-1] == dict(frame=16, value=48)
    assert sha256(src) == pin and read_json(src)["nodes"] == read_json(out)["nodes"]
    doc = read_json(entry)
    doc["curve"]["values"][2] += 1
    with pytest.raises(ValueError, match="changed"):
        library.read(write(entry, doc))


def test_transfer_uses_pts_and_preserves_excursion(tmp_path):
    obs = tracks()
    obs["frames"] = obs["frames"][:3]
    for i, f in enumerate(obs["frames"]):
        f["pts"] = ["0", "1/4", "1"][i]
        f["anchors"] = [[0, 0], [5, 0]]
        f["marks"] = {"head": [[0, 5, 0][i], 0]}
    path = write(tmp_path / "tracks.json", obs)
    motion = library.extract(path, tmp_path, "nod", "head.x")
    out = tmp_path / "new.json"
    library.apply(
        Path(motion["out"]), world_file(tmp_path), out, target="node.head.yaw", amplitude=30
    )
    assert [k["value"] for k in read_json(out)["nodes"]["head"]["yaw"]] == pytest.approx(
        [0, 20, 80 / 3, 20, 40 / 3, 20 / 3, 0]
    )


def test_controls_stale_invalid_and_assets(tmp_path):
    src = mesh_file(tmp_path)
    controls = director.describe(src)["controls"]
    updated = tmp_path / "updated.json"
    for edit in [
        dict(poses=[0, 2]),
        dict(yaw=[1]),
        dict(lens_mm=4),
        dict(yaw=[200, 0]),
        dict(recipe_sha256="b" * 64),
        dict(reference="bad"),
    ]:
        with pytest.raises(ValueError):
            director.apply(src, dict(controls, **edit), updated)
    assert not updated.exists()
    patch = write(tmp_path / "patch.json", dict(controls, yaw=[-30, 5], center=[1, 2, 3]))
    director.apply(src, patch, updated)
    assert read_json(updated)["source"]["center"] == [1, 2, 3]
    with pytest.raises(ValueError, match="Stale"):
        director.apply(updated, patch, tmp_path / "stale.json")
    (tmp_path / "actor.astrmesh").write_bytes(b"changed")
    with pytest.raises(ValueError, match="stale"):
        director.apply(src, patch, tmp_path / "changed.json")


def clip(tmp_path):
    pytest.importorskip("cv2")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required")
    frames = np.full((120, 128, 384, 3), 45, np.uint8)
    for i, frame in enumerate(frames):
        frame[12:32, 12 + i : 32 + i] = 226
        frame[12:32, 184 + i : 204 + i] = 216
        frame[54:74, 12 + 2 * i : 32 + 2 * i] = 215
        x = i + (i * 24 // 60) * 60 // 24
        frame[96:116, 12 + x : 32 + x] = 220
    path = tmp_path / "pan.mov"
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
            "384x128",
            "-r",
            "60",
            "-i",
            "-",
            "-c:v",
            "png",
            str(path),
        ],
        input=frames.tobytes(),
        check=True,
    )
    write(
        tmp_path / "seeds.json",
        dict(
            version="astrally.muse-track/1",
            source_sha256=sha256(path),
            decoded_size=[384, 128],
            anchors=["left", "right"],
            marks=["fast", "hand"],
            cut_ordinals=[],
            keys=[
                dict(
                    ordinal=0,
                    points=dict(left=[12, 12], right=[184, 12], fast=[12, 54], hand=[12, 96]),
                )
            ],
        ),
    )


@pytest.mark.usefixtures("standalone_install")
def test_cli_video_and_revisions(tmp_path):
    clip(tmp_path)
    mesh_file(tmp_path)

    def run(*args):
        return json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "astrally.cli", "--json", *args], cwd=tmp_path
            )
        )

    assert run("motion", "analyze", "pan.mov")["decoded_size"] == [384, 128]
    run("motion", "analyze", "pan.mov", "--parts", "seeds.json", "-o", "obs.json")
    result = run("motion", "inspect", "obs.json", "-o", "report.json")
    assert [c["effective_fps"] for c in result["checks"]] == [60, 24]
    assert result["findings"] == 1
    run("motion", "extract", "obs.json", "--channel", "hand.x", "--name", "reach")
    assert run("motion", "search", "reach")["total"] == 1
    run(
        "motion",
        "apply",
        "motion-library/reach.motion.json",
        "mesh.json",
        "--amplitude",
        "10",
        "-o",
        "take.json",
    )
    controls = run("director", "describe", "take.json")["controls"]
    # The tracked final position can differ from the peak by a subpixel.
    curve = read_json(tmp_path / "motion-library/reach.motion.json")["curve"]["values"]
    peak = max(abs(v - curve[0]) for v in curve)
    assert controls["yaw"] == [0, (curve[-1] - curve[0]) / peak * 10]
    write(tmp_path / "patch.json", dict(controls, height_units=220))
    run("director", "revise", "take.json", "patch.json", "-o", "revised.json")
    assert read_json(tmp_path / "revised.json")["source"]["height_units"] == 220


@pytest.mark.usefixtures("standalone_install")
def test_mcp_motion_tools(tmp_path):
    pytest.importorskip("mcp")
    from astrally.mcp import create_server

    clip(tmp_path)
    world_file(tmp_path)
    mesh_file(tmp_path)
    server = create_server(tmp_path)

    async def call(tool, **args):
        result = await server.call_tool("astrally_" + tool, args)
        return json.loads(result[0].text)

    async def exercise():
        await call("motion_analyze", source="pan.mov", parts="seeds.json", out="tracks.json")
        report = await call("motion_inspect", source="tracks.json")
        assert report["findings"] == 1
        entry = await call("motion_extract", source="tracks.json", name="turn", channel="hand.x")
        assert entry["out"] == "motion-library/turn.motion.json"
        assert (await call("motion_search", query="turn"))["total"] == 1
        await call(
            "motion_apply",
            entry=entry["out"],
            recipe="world.json",
            out="two.json",
            target="camera.lens_mm",
            amplitude=4,
        )
        desc = await call("director_describe", recipe="two.json")
        patch = dict(desc["controls"], node_yaw={"head": 8}, wind=[0, 1, 0])
        await call("director_revise", recipe="two.json", patch=patch, out="three.json")
        assert read_json(tmp_path / "three.json")["nodes"]["head"]["yaw"] == 8
        from mcp.server.fastmcp.exceptions import ToolError

        (tmp_path / "linked").symlink_to(tmp_path / "motion-library")
        for directory in ["../unsafe", "linked"]:
            with pytest.raises(ToolError, match="relative, unlinked"):
                await call("motion_search", library=directory)
        with pytest.raises(ToolError, match="install three|tweakpane"):
            await call("director_preview", recipe="mesh.json", out="test.html")
        assert not (tmp_path / "test.html").exists()

    asyncio.run(exercise())


def test_offline_panel_over_stdio(tmp_path):
    """Use actual pinned browser runtimes if the preview extras are installed."""
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from astrally.direct.preview import RUNTIME
    from astrally.motion.cli import PANE, THREE

    for base, names in [(PANE, ["dist/tweakpane.min.js"]), (THREE, list(RUNTIME))]:
        for name in names:
            source = ROOT / base / name
            if not source.is_file():
                pytest.skip("Install the director preview packages from docs/Motion.md")
            dest = tmp_path / base / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, dest)
    clip(tmp_path)
    mesh_file(tmp_path)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "astrally.cli", "mcp", "--root", str(tmp_path)]
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def call(tool, **args):
                result = await client.call_tool("astrally_" + tool, args)
                assert not result.isError, result.content
                return json.loads(result.content[0].text)

            guide = await client.call_tool("astrally_guide", {"name": "motion"})
            assert "astrally_director_revise" in guide.content[0].text
            await call("motion_analyze", source="pan.mov", parts="seeds.json", out="tracks.json")
            assert (await call("motion_inspect", source="tracks.json"))["findings"] == 1
            entry = await call(
                "motion_extract", source="tracks.json", channel="hand.x", name="wave"
            )
            assert (await call("motion_search", query="wave"))["total"] == 1
            take = await call(
                "motion_apply",
                entry=entry["out"],
                recipe="mesh.json",
                amplitude=15,
                out="take.json",
            )
            controls = (await call("director_describe", recipe=take["out"]))["controls"]
            controls["height_units"] = 225
            new = await call(
                "director_revise", recipe=take["out"], patch=controls, out="revision.json"
            )
            view = await call("director_preview", recipe=new["out"], out="panel.html")
            assert view["recipe_sha256"] == new["sha256"]
            assert view["preview"] == "panel.html" and not view["release"]
            html = (tmp_path / "panel.html").read_text()
            assert "Save controls" in html and "/* pane */" not in html
            assert '"height_units": 225.0' in html and "private reference" not in html
            (tmp_path / PANE / "dist/tweakpane.min.js").write_text("unexpected")
            result = await client.call_tool(
                "astrally_director_preview", {"recipe": "mesh.json", "out": "blocked.html"}
            )
            assert result.isError and not (tmp_path / "blocked.html").exists()

    asyncio.run(asyncio.wait_for(exercise(), timeout=30))
