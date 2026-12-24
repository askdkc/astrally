"""Construction, texture provenance and weather layers shared by the CLI and MCP."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

from astrally.movie.project import read_json, sha256
from astrally.procedural.compiler import build, load, load_query
from astrally.procedural.observe import query
from astrally.procedural.revisions import checkout
from astrally.procedural.shapes import Mesh

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/procedural/shopfront.json"


def test_bevel_preserves_envelope():
    mesh = Mesh()
    mesh.chamfered_box((1, 2, 3), (0.3, 0.5, 0.7), 0.02)
    coords = np.asarray(mesh.vertices)
    assert np.ptp(coords, axis=0) == pytest.approx([0.3, 0.5, 0.7])
    assert not ((coords == coords.max(axis=0)).sum(axis=1) == 3).any()
    with pytest.raises(ValueError, match="bevel"):
        mesh.chamfered_box((1, 2, 3), (1, 1, 1), 0.5)


@pytest.mark.parametrize("bays", [3, 5, 7])
def test_shop_closed_members_and_stable_ids(tmp_path, bays):
    source = read_json(EXAMPLE)
    source["generators"]["shop"]["bays"] = bays
    path = tmp_path / "shop.json"
    path.write_text(json.dumps(source))
    root = tmp_path / "world"
    build(path, root, detail=False)
    coarse = load(root)["prototypes"]
    build(path, root)
    fine = load(root)["prototypes"]
    assert coarse.keys() == fine.keys()
    for key, part in fine.items():
        if not key.startswith("shop/"):
            continue
        vertices = np.array(part["vertices"])
        a, b, c = vertices[part["faces"]].transpose(1, 0, 2)
        assert np.all(np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-10)
        edges = Counter((i, j) for a, b, c in part["faces"] for i, j in ((a, b), (b, c), (c, a)))
        assert all(n == edges[j, i] == 1 for (i, j), n in edges.items())
        assert len(vertices) > len(coarse[key]["vertices"])
        assert vertices[:, 2].min() >= 0


@pytest.mark.parametrize(
    "kind,solid,protected",
    [
        ("shopfront", "timber", "paper"),
        ("district", "balcony", "window"),
        ("gothic", "rib", "glass0"),
    ],
)
def test_weather_is_a_reversible_layer(tmp_path, kind, solid, protected):
    source = read_json(EXAMPLE)
    rules = source["generators"]
    rules["shop"] = dict(type="architecture." + kind)
    path = tmp_path / "scene.json"
    root = tmp_path / "world"
    path.write_text(json.dumps(source))
    build(path, root)
    before = load(root)["prototypes"]
    props = before["shop/" + solid].pop("weather")
    assert 0 < props["age"] < 1 and props["moisture"] == 0.57
    assert "weather" not in before["shop/" + protected]
    for part in before.values():
        part.pop("weather", None)
    rules["age"]["exposure_years"] = 0
    path.write_text(json.dumps(source))
    assert "shop" in build(path, root)["reused"]
    assert before == load(root)["prototypes"]


def mapped(tmp_path, width=8):
    source = read_json(EXAMPLE)
    texture = dict(repeat_m=2)
    for key in ("base_color", "normal_gl", "roughness"):
        path = tmp_path / (key + ".png")
        Image.new("RGB", (width if key == "normal_gl" else 8, 8)).save(path)
        texture[key] = dict(file=path.name, sha256=sha256(path))
    source["generators"]["shop"]["textures"] = dict(timber=texture)
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(source))
    return path


def test_packed_inputs_survive_checkout_and_query(tmp_path):
    path = mapped(tmp_path)
    root = tmp_path / "world"
    revision = build(path, root)["revision"]
    world = load_query(root)
    row = query(root, world, 0, "main", object_id="shop/timber/0")["objects"][0]
    assert row["material"]["textures"]["repeat_m"] == 2
    assert row["material"]["weather"]["age"] > 0
    (tmp_path / "normal_gl.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="stale"):
        build(path, root)
    restored = checkout(root, tmp_path / "restored")
    assert build(Path(restored["recipe"]), tmp_path / "copy")["revision"] == revision
    (root / world["archive"] / "roughness.png").write_bytes(b"changed")
    for read in (load, load_query):
        with pytest.raises(ValueError, match="stale"):
            read(root)


def test_map_preflight(tmp_path):
    path = mapped(tmp_path, 3)
    with pytest.raises(ValueError, match="dimensions"):
        build(path)
    source = read_json(path)
    del source["generators"]["shop"]["textures"]["timber"]["normal_gl"]
    path.write_text(json.dumps(source))
    with pytest.raises(ValidationError, match="normal_gl"):
        build(path)


@pytest.mark.parametrize("case", ["legacy_maps", "double", "non_architecture"])
def test_weather_contract(tmp_path, case):
    path = mapped(tmp_path)
    source = read_json(path)
    rules = source["generators"]
    if case == "legacy_maps":
        del rules["age"]["localized"]
    elif case == "double":
        rules["second"] = rules["age"]
    else:
        rules["age"]["target"] = "street"
    path.write_text(json.dumps(source))
    with pytest.raises(ValidationError, match="localized weathering"):
        build(path)


@pytest.mark.blender
def test_reopened_shop_materials_and_contacts(tmp_path):
    from astrally.blender_bridge.runner import run_inline_script

    path = mapped(tmp_path)
    source = read_json(path)
    for detail in (False, True):
        for bays in (3, 5, 7):
            source["generators"]["shop"]["bays"] = bays
            path.write_text(json.dumps(source))
            build(path, tmp_path / f"world-{bays}-{detail}", detail=detail)

    repo = EXAMPLE.parents[2]
    result = run_inline_script(f"""
import bpy, json, sys
from pathlib import Path
sys.path[:0] = [{str(repo / "src/astrally/procedural")!r},
                {str(repo / ".agents/skills/blender-asset-qa/scripts")!r}]
import blender_procedural as worker
import qa_check

for root in sorted(Path({str(tmp_path)!r}).glob("world-*")):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    data = json.loads((root / "manifest.json").read_text())
    rows = worker.populations(root, data["chunks"])
    keys = [k for k in rows if k.startswith("shop/")]
    archive = root / data["archive"]
    for key in keys:
        worker.build(bpy.context.scene, key, data["prototypes"][key], rows[key], archive)
    path = str(root / "shop.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    report = qa_check.run(objects=keys, profile="render")
    assert report["pass"] and not report["skipped"], (root.name, report["errors"])
    timber = bpy.data.objects["shop/timber"].data
    assert report["objects"]["shop/timber"]["uv_zero_area_faces"] == 0
    nodes = timber.materials[0].node_tree.nodes
    maps = {{n.label: n.image for n in nodes if n.type == "TEX_IMAGE"}}
    assert set(maps) == {{"base_color", "roughness", "normal_gl"}}
    for key, image in maps.items():
        assert image.packed_file
        assert image.colorspace_settings.name == ("sRGB" if key == "base_color" else "Non-Color")
    bsdf = nodes["Principled BSDF"]
    assert bsdf.inputs["Normal"].links[0].from_node.type == "NORMAL_MAP"
    assert bsdf.inputs["Roughness"].links[0].from_node.label == "Rain tracks roughness"
    assert sum(n.type == "AMBIENT_OCCLUSION" for n in nodes) == 2
    print("verified shop", root.name)
""")
    assert result.success and result.stdout.count("verified shop") == 6, (
        result.stdout + result.stderr
    )
