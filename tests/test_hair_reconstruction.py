import argparse
import json
from pathlib import Path
from runpy import run_path

import numpy as np
import pytest

from astrally.surface import groom_ir

cv = pytest.importorskip("cv2")
pytest.importorskip("scipy")


def cli(*args):
    parser = argparse.ArgumentParser()
    groom_ir.register(parser.add_subparsers())
    parsed = parser.parse_args(["groom", *map(str, args)])
    return parsed.func(parsed)


@pytest.fixture
def refs(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples/fiber/hair_views.py"
    return run_path(str(example))["create"](tmp_path / "refs")


def test_round_trip_and_reuse(refs, tmp_path):
    out = tmp_path / "fit"
    assert cli("reconstruct", refs, out) == 0
    report = json.loads((out / "report.json").read_text())
    assert len(report["measurements"]) == 9
    held = [r for r in report["measurements"] if r["holdout"]]
    assert len(held) == 3 and min(r["iou"] for r in held) > 0.98
    assert all(r["p95_px"] <= 2 and (out / r["overlay"]).exists() for r in report["measurements"])
    assert (
        cli(
            "check-hair",
            refs,
            out / "hair.obj",
            tmp_path / "check",
            "--baseline",
            out / "report.json",
        )
        == 0
    )
    assert json.loads((tmp_path / "check/report.json").read_text()) == report
    assert cli("generate", tmp_path / "packet", "--guides", out / "guides.json") == 0
    packet = groom_ir.read_packet(tmp_path / "packet/groom.astrgroom")
    assert packet.styles.shape == (3, 64, 4)
    np.testing.assert_allclose(packet.styles[:, 0, 1], 0)
    np.testing.assert_allclose(packet.styles[1, -1, 1], -0.2175)
    assert cli("reconstruct", refs, out) == 2


def test_holdout_does_not_participate_in_fit(refs, tmp_path):
    original = tmp_path / "fit"
    assert cli("reconstruct", refs, original) == 0
    image = refs.parent / "oblique-left.png"
    cv.imwrite(str(image), np.roll(cv.imread(str(image)), 20, axis=1))
    changed = tmp_path / "changed"
    assert cli("reconstruct", refs, changed) == 1
    assert (original / "hair.obj").read_bytes() == (changed / "hair.obj").read_bytes()
    report = json.loads((changed / "report.json").read_text())
    assert [(r["view"], r["lock"]) for r in report["measurements"] if not r["passed"]] == [
        ("oblique", "left")
    ]
    assert (
        cli(
            "check-hair",
            refs,
            original / "hair.obj",
            tmp_path / "review",
            "--baseline",
            original / "report.json",
        )
        == 2
    )


@pytest.mark.parametrize("damage", ["open", "reverse", "offscreen"])
def test_checker_detects_damage(refs, tmp_path, damage):
    out = tmp_path / "fit"
    assert cli("reconstruct", refs, out) == 0
    lines = (out / "hair.obj").read_text().splitlines()
    if damage == "open":
        lines.pop()
    elif damage == "reverse":
        lines = [
            "f " + " ".join(line.split()[1:][::-1]) if line.startswith("f ") else line
            for line in lines
        ]
    else:
        lines = [
            "v 1 " + " ".join(line.split()[2:]) if line.startswith("v ") else line for line in lines
        ]
    mesh = tmp_path / "changed.obj"
    mesh.write_text("\n".join(lines))
    assert cli("check-hair", refs, mesh, tmp_path / "review") == 1
    check = json.loads((tmp_path / "review/report.json").read_text())
    if damage == "offscreen":
        assert check["measurements"][0]["clipped"]
        assert check["measurements"][0]["iou"] == 0
    else:
        assert all(row["passed"] for row in check["measurements"])
        assert any(any(row.values()) for row in check["geometry"].values())


@pytest.mark.parametrize(
    "issue", ["parallel", "empty", "points", "missing", "alpha", "disconnected"]
)
def test_invalid_inputs(refs, tmp_path, issue):
    spec = json.loads(refs.read_text())
    side = spec["views"][1]
    item = side["locks"]["left"]
    if issue == "parallel":
        side["yaw_deg"] = 180
    if issue == "missing":
        del side["locks"]["left"]
    if issue == "alpha":
        item["mode"] = "alpha"
    if issue in ("empty", "disconnected"):
        image = refs.parent / item["image"]
        a = cv.imread(str(image))
        a[200:210] = 0
        cv.imwrite(str(image), a if issue == "disconnected" else a * 0)
    refs.write_text(json.dumps(spec))
    assert (
        cli("reconstruct", refs, tmp_path / "fit", "--points", 3 if issue == "points" else 64) == 2
    )


def test_station_revision(refs, tmp_path):
    dense, light, edited = (tmp_path / n for n in ("dense", "light", "edited"))
    assert cli("reconstruct", refs, dense, "--points", 90) == 0
    table = dense / "stations.json"
    assert cli("reconstruct", refs, light, "--stations", table, "--simplify-mm", 0.35) == 0
    reports = [json.loads((p / "report.json").read_text()) for p in (dense, light)]
    assert sum(reports[1]["triangles"].values()) < sum(reports[0]["triangles"].values()) / 2
    assert (dense / "guides.json").read_bytes() == (light / "guides.json").read_bytes()
    assert all(m["p95_mm"] == m["p95_px"] / 2 for m in reports[1]["measurements"])
    data = json.loads(table.read_text())
    for row in data["locks"]["left"]:
        row[0] += 10
    patch = tmp_path / "edit.json"
    patch.write_text(json.dumps(data))
    assert cli("reconstruct", refs, edited, "--stations", patch) == 1
    report = json.loads((edited / "report.json").read_text())
    assert {m["lock"] for m in report["measurements"] if not m["passed"]} == {"left"}
    errors = json.loads((edited / report["measurements"][0]["errors"]).read_text())
    assert np.median([r[2] for r in errors["rows"] if r[2] is not None]) == pytest.approx(
        -10, abs=0.5
    )
    data["locks"]["left"][0][3] = 0
    patch.write_text(json.dumps(data))
    assert cli("reconstruct", refs, tmp_path / "invalid", "--stations", patch) == 2
    refs.write_text(refs.read_text() + " ")
    assert cli("reconstruct", refs, tmp_path / "changed", "--stations", table) == 2


def test_sphere_is_explicit_and_checked(refs, tmp_path):
    spec = json.loads(refs.read_text())
    del spec["views"][1]["locks"]["left"]
    spec["scalp"] = {
        "left": dict(center_mm=[0, -100, 0], radius_mm=155, half_depth_mm=5, side="front")
    }
    refs.write_text(json.dumps(spec))
    out = tmp_path / "sphere"
    # Deliberately wrong depth must fail the independent oblique comparison.
    assert cli("reconstruct", refs, out, "--smooth-mm", 0) == 1
    table = json.loads((out / "stations.json").read_text())
    assert table["inferred_depth"] == ["left"]
    xyz = np.array(table["locks"]["left"])[:, :3]
    np.testing.assert_allclose(np.linalg.norm(xyz - [0, -100, 0], axis=1), 159.5)
    assert (xyz[:, 2] > 0).all()
    spec["views"].pop()
    refs.write_text(json.dumps(spec))
    assert cli("reconstruct", refs, tmp_path / "unchecked") == 2


def test_confidence_and_bounds(refs, tmp_path):
    from astrally.surface.hair_reconstruction import fit_lock, observations, smooth_sections

    spec = json.loads(refs.read_text())
    front, side, _ = list(observations(cv, spec, refs.parent))[::3]
    from dataclasses import replace

    noisy = replace(front, mask=np.roll(front.mask, 20, axis=1), weight=0.25)
    guide, _ = fit_lock([front, side, noisy], 64)
    clean, _ = fit_lock([front, side], 64)
    np.testing.assert_allclose(guide[:, 0] - clean[:, 0], 0.002)
    rows = np.array([[0, 0, 0, 4, 4], [10, -1, 0, 1, 1], [0, -2, 0, 4, 4], [0, -3, 0, 4, 4]], float)
    g, r = smooth_sections(rows, 1.1)
    delta = np.column_stack((g, r)) * 1000 - rows
    assert (
        0 < np.max(np.linalg.norm(delta[:, :3], axis=1) + np.abs(delta[:, 3:]).max(axis=1)) <= 1.1
    )
    np.testing.assert_allclose(delta[[0, -1]], 0)


def test_eight_views_after_simplification(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples/fiber/hair_views.py"
    refs = run_path(str(example))["create"](tmp_path / "refs", eight=True)
    out = tmp_path / "fit"
    assert cli("reconstruct", refs, out, "--points", 90, "--simplify-mm", 0.35) == 0
    report = json.loads((out / "report.json").read_text())
    rows = report["measurements"]
    assert len(rows) == 24 and sum(r["holdout"] for r in rows) == 18
    assert all(r["passed"] and r["p95_mm"] <= 1 for r in rows)
    rebuilt = tmp_path / "rebuilt"
    assert cli("reconstruct", refs, rebuilt, "--stations", out / "stations.json") == 0
    assert (out / "hair.obj").read_bytes() == (rebuilt / "hair.obj").read_bytes()


@pytest.mark.usefixtures("standalone_install")
def test_hair_maps_mcp(refs, tmp_path):
    import asyncio
    import shutil
    import subprocess

    from astrally.mcp import create_server

    pytest.importorskip("mcp")
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for frame transfer")
    spec = json.loads(refs.read_text())
    frames = np.zeros((4, 512, 512, 3), np.uint8)
    frames[:] = np.array([[230, 10, 10], [10, 220, 10], [10, 10, 210], [190, 150, 10]])[
        :, None, None
    ]
    movie = refs.parent / "frames.mp4"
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
            "512x512",
            "-i",
            "-",
            "-c:v",
            "mpeg4",
            str(movie),
        ],
        input=frames.tobytes(),
        check=True,
    )
    assert cv.imwrite(str(refs.parent / "mask.png"), np.full((512, 512), 255, np.uint8))
    ink = np.full((512, 512), 255, np.uint8)
    ink[90:160] = 128
    ink[230:270] = 0
    assert cv.imwrite(str(refs.parent / "ink.png"), ink)
    spec.update(
        groove_mm=0.25,
        wind=dict(pin_y_mm=0, free_y_mm=-150, amplitude_mm=2, wavelength_mm=300, hz=1),
        paint=[
            dict(
                yaw_deg=i * 90,
                origin_px=[256, 32],
                px_per_m=2000,
                visible="mask.png",
                ink="ink.png",
                video="frames.mp4",
                frame=i,
            )
            for i in range(4)
        ],
    )
    refs.write_text(json.dumps(spec))

    async def exercise():
        server = create_server(tmp_path)
        args = dict(references="refs/views.json", out="fit", simplify_mm=0.35)
        response = await server.call_tool("astrally_hair", args)
        report = json.loads(response[0].text)
        assert report["passed"]
        assert len(report["paint_sha256"]) == 3
        fields = json.loads((tmp_path / "fit/fields.json").read_text())
        assert fields["mesh_sha256"] == report["mesh_sha256"]
        for lock in fields["locks"].values():
            assert 0.2 < lock["max_groove_mm"] <= 0.251
            assert any(lock["observed"]) and not all(lock["observed"])
            basis = np.array(lock["wind_x_m"])
            assert not basis[:32].any()
            assert np.linalg.norm(basis, axis=1).max() == pytest.approx(0.002)
            colors = np.array(lock["linear_rgb"])
            assert np.all(colors.max(axis=0) > 0.55)
        assert cv.imwrite(str(refs.parent / "ink.png"), 255 - ink)
        with pytest.raises(Exception, match="changed hair references"):
            await server.call_tool(
                "astrally_hair", dict(args, out="edit", stations="fit/stations.json")
            )
        spec["paint"][0]["video"] = "../outside.mp4"
        refs.write_text(json.dumps(spec))
        with pytest.raises(Exception, match="relative"):
            await server.call_tool("astrally_hair", dict(args, out="escaped"))
        assert not (tmp_path / "escaped").exists()

    asyncio.run(exercise())


def test_occlusion_relief_and_wind():
    from astrally.surface.hair_fields import project_fields, relief, wind_basis

    xyz = np.array([[0, 0, 1], [4, 0, 1], [0, -4, 1], [1, -1, 0]], float)
    faces = np.array([[0, 1, 2]])
    mask = np.ones((5, 5), bool)
    camera = (np.array([1, 0]), np.zeros(2), 10, mask, np.zeros((5, 5, 3)), np.ones((5, 5)))
    normals = np.tile([0, 0, 1], (4, 1))
    ink, _, seen = project_fields(xyz / 10, normals, [camera], faces)
    assert seen[0] and not seen[-1]
    delta = relief(xyz, normals, faces, np.array([1, 0.5, 0, 0]), 1)
    np.testing.assert_allclose(delta[:, 2], [-0.001, -0.0005, 0, 0])
    wind = dict(pin_y_mm=0, free_y_mm=-50, amplitude_mm=2, wavelength_mm=300, hz=2)
    np.testing.assert_array_equal(wind_basis(xyz, wind)[::-1], wind_basis(xyz[::-1], wind))
