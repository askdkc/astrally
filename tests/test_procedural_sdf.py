"""SDF recipe, offline viewer and opt-in WebGPU integration tests."""

import argparse
import json
import os
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from astrally.harness import cli
from astrally.mcp import check_file
from astrally.movie.project import read_json, sha256
from astrally.procedural.sdf import Scene

ISLANDS = Path(__file__).resolve().parents[1] / "examples/procedural/sdf-islands.json"


def test_sdf_commands(tmp_path, capsys):
    parser = argparse.ArgumentParser()
    cli.register(parser.add_subparsers())

    def run(*args):
        parsed = parser.parse_args(["world", *map(str, args)])
        assert parsed.func(parsed) == 0
        return json.loads(capsys.readouterr().out)

    assert run("schema")["sdf"]["properties"]["version"]["const"] == "astrally.sdf/1"
    plan = run("sdf", ISLANDS, "--plan")
    assert plan["shapes"] == 12 and plan["repeat_m"] == 16 and not plan["release"]
    assert check_file(ISLANDS) == {"kind": "sdf", **plan}
    out = tmp_path / "preview" / "islands.html"
    report = run("sdf", ISLANDS, "-o", out)
    assert report == {**plan, "preview": str(out), "sha256": sha256(out)}
    assert run("sdf", ISLANDS, "-o", tmp_path / "second.html")["sha256"] == report["sha256"]
    page = out.read_text()
    assert "/*" not in page and "https://" not in page and "fetch(" not in page
    assert "pass.draw(3)" in page and "field = cut(" in page and "field = blend(" in page
    for bad in (out, tmp_path / "scene.json"):
        with pytest.raises(ValueError, match="new .html"):
            Scene.model_validate(read_json(ISLANDS)).export(bad)
    assert sha256(out) == report["sha256"]


def single():
    return dict(
        version="astrally.sdf/1",
        position=[0, -3, 0],
        target=[0, 0, 0],
        materials={"red": {"color": [1, 0, 0]}},
        shapes=[dict(type="sphere", material="red", radius=1)],
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(position=[0, 0, 0]),
        dict(sun=[0, 0, 0]),
        dict(repeat_m=2),
        dict(fov_y=float("nan")),
        dict(materials={"</script>": {"color": [0, 0, 0]}}),
        dict(shapes=[dict(type="sphere", radius=1, material="unknown")]),
        dict(shapes=[dict(type="sphere", radius=1, material="red", op="subtract")]),
        dict(shapes=[dict(type="sphere", radius=1, material="red", blend_m=1)]),
        dict(shapes=[dict(type="box", material="red", half_size=[1, 2, -1])]),
        dict(shapes=[dict(type="torus", material="red", major_radius=1, minor_radius=0)]),
        dict(shapes=[dict(type="wgsl", material="red")]),
    ],
)
def test_bad_recipe(change):
    with pytest.raises(ValidationError):
        Scene.model_validate({**single(), **change})


def test_smooth_union_expands_bounds():
    data = single()
    data["repeat_m"] = 2.4
    second = dict(data["shapes"][0], op="smooth_union")
    data["shapes"].append(second)
    with pytest.raises(ValidationError, match="blend_m"):
        Scene.model_validate(data)
    second["blend_m"] = 0.8
    with pytest.raises(ValidationError, match="repeat_m"):
        Scene.model_validate(data)
    second["blend_m"] = 0.4
    Scene.model_validate(data)


@pytest.mark.skipif(os.getenv("RUN_WEBGPU") != "1", reason="requires Chrome and Node Playwright")
def test_sdf_webgpu(tmp_path):
    from PIL import Image, ImageChops

    Scene.model_validate(single()).export(tmp_path / "sphere.html")
    Scene.model_validate(read_json(ISLANDS)).export(tmp_path / "islands.html")
    # The eye is just left of the x=4 seam. The nearest sphere is in the
    # next tile at x=5, while the local copy is behind the camera at x=-3.
    seam = single()
    seam.update(position=[3.75, 0, 0], target=[5, 0, 0], repeat_m=8)
    seam["shapes"][0].update(center=[-3, 0, 0], radius=0.5)
    Scene.model_validate(seam).export(tmp_path / "seam.html")
    subprocess.run(
        ["node", str(Path(__file__).with_name("sdf_webgpu.cjs")), str(tmp_path)],
        check=True,
        timeout=90,
    )
    sphere = Image.open(tmp_path / "sphere.png").convert("RGB")
    r, g, b = sphere.getpixel((320, 200))
    assert r > 100 and max(g, b) < 60
    assert sphere.getpixel((10, 10))[2] > 100
    seam_view = Image.open(tmp_path / "seam.png").convert("RGB")
    for x in (200, 320, 440):
        r, g, b = seam_view.getpixel((x, 200))
        assert r > 100 and max(g, b) < 60
    islands = Image.open(tmp_path / "islands.png").convert("RGB")
    # Rays tangent to the two smooth joins must not punch sky pixels through the rock.
    for x in range(280, 395):
        red = [islands.getpixel((x, y))[0] for y in range(280, 330)]
        assert not any(
            a < 70 and b > 110 and c < 70 for a, b, c in zip(red, red[1:], red[2:], strict=False)
        )
    for view in ("move", "look", "zoom", "reset"):
        frame = Image.open(tmp_path / f"{view}.png").convert("RGB")
        diff = ImageChops.difference(frame, islands)
        assert (diff.getbbox() is None) == (view == "reset")
