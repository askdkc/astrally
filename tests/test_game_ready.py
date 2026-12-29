"""CurioMesh, GLB round-trip and Lispect fail-closed coverage."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from astrally import creation
from astrally.blender_bridge.runner import run_inline_script
from astrally.movie.project import sha256
from astrally.surface import game_ready


def recipe(method="lod", kind="nature"):
    return creation.Creation.model_validate(
        dict(
            version="astrally.creation/1",
            master="stone.blend",
            parts={
                "rock": dict(
                    kind=kind,
                    objects=["Stone"],
                    game_mesh=dict(uv="UVMap", max_triangles=22000, min_quad_percent=0),
                )
            },
            game_export=dict(
                method=method,
                max_triangles=22000 if method == "keep" else 4096,
                smooth=method == "quads",
            ),
        )
    )


def test_routes_and_missing_tools(tmp_path, monkeypatch):
    assert creation.plan(recipe())["game_export"]["reduction"] == "CurioMesh 1.1.0"
    assert creation.plan(recipe("keep", "vehicle"))["game_export"]["reduction"] == "none"
    for kind in ["vehicle", "mechanical", "accessory", "character"]:
        with pytest.raises(ValueError):
            creation.plan(recipe("lod", kind))
    (tmp_path / "stone.blend").touch()
    monkeypatch.setenv("ASTRALLY_GAME_TOOLS", str(tmp_path))
    with pytest.raises(ValueError, match="glTF-Transform"):
        game_ready.build(recipe(), tmp_path, tmp_path / "ready", None, 60)
    assert not (tmp_path / "ready").exists()


@pytest.mark.skipif(
    not (shutil.which("lispect") and shutil.which("z3")), reason="Requires Lispect and Z3"
)
def test_lispect_rejects_bad_measurements():
    saved = dict(
        engine="TRIAD_Q_LITE",
        before=dict(triangles=8000),
        after=dict(triangles=4000, quads=2000, flat_faces=0, defects=0, uv=[], layouts=[]),
        geometry=dict(
            triangles=4000,
            normal_spread_ppm=10,
            projected_area_ppm=[100] * 18,
            separation_ppm=[100] * 9,
        ),
    )
    settings = recipe("quads").game_export
    decoded = dict(triangles=4000)

    def prove():
        return game_ready.prove(settings, saved, decoded, 2000, 1000)[1]["status"]

    assert prove() == "proved"
    for row, key, value in [
        (decoded, "triangles", 3999),
        (saved["after"], "quads", 1999),
        (saved["after"], "flat_faces", 1),
        (saved["before"], "triangles", 4000),
        (saved["after"], "defects", 1),
        (saved["geometry"], "triangles", 4001),
        (saved["after"], "layouts", [dict(valid_uv=3999)]),
    ]:
        previous = row[key]
        row[key] = value
        with pytest.raises(ValueError, match="Lispect"):
            prove()
        row[key] = previous
    with pytest.raises(ValueError, match="Lispect"):
        game_ready.prove(settings, saved, decoded, 2000, 2000)
    settings.max_triangles = 3999
    with pytest.raises(ValueError, match="Lispect"):
        prove()


@pytest.mark.blender
def test_game_export_end_to_end(tmp_path):
    tools = Path(os.getenv("ASTRALLY_GAME_TOOLS", Path(sys.prefix) / "astrally-tools"))
    if not (tools / "curiomesh").is_dir():
        pytest.skip("CurioMesh required")
    master = tmp_path / "stone.blend"
    result = run_inline_script(f"""
import bpy, math
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6,calc_uvs=True)
obj=bpy.context.object
obj.name="Stone"
for v in obj.data.vertices:
    x,y,z=v.co
    v.co*=1+.09*math.sin(x*6+y)*math.cos(z*5)+.025*math.cos(16*y-z*6)
    v.co.z*=.72
obj.data.materials.append(bpy.data.materials.new("Slate"))
bpy.ops.wm.save_as_mainfile(filepath={str(master)!r})
""")
    assert result.success, result.stderr
    original = sha256(master)
    for method in ("lod", "quads", "keep"):
        path = tmp_path / "parts.json"
        path.write_text(recipe(method).model_dump_json(exclude_unset=True))
        out = tmp_path / method
        command = [
            sys.executable,
            "-m",
            "astrally.cli",
            "--json",
            "create-3d",
            str(path),
            "--game-ready",
            str(out),
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        report = json.loads((out / "report.json").read_text())
        assert json.loads(proc.stdout)["game_export"] == report
        assert report["lispect"]["status"] == report["game_mesh_guard"]["status"] == "proved"
        assert report["lispect"]["program_sha256"] == sha256(out / "checks.lisp")
        assert report["transform"]["codec"] == "EXT_meshopt_compression"
        assert report["raw_bytes"] > report["packed_bytes"] > 0
        assert report["visual_review"] == "pending"
        assert original == sha256(master) == report["source_sha256"]
        assert all(sha256(out / key) == digest for key, digest in report["files"].items())
        assert (
            report["transform"]["decoded"]["triangles"] == report["reopened"]["after"]["triangles"]
        )
        with pytest.raises(ValueError, match="fresh"):
            game_ready.build(recipe(method), tmp_path, out, None, 60)
