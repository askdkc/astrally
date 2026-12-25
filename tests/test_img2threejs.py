"""Synthetic head with matching or distinct front/rear portrait UVs."""

import json

import numpy as np
import pytest
from PIL import Image

from astrally.export.scene_transfer import Glb
from astrally.production.img2threejs import ANGLES, study


def head(path, *, duplicate=False, open_back=False):
    # Two oppositely wound triangles. Their positions differ along Z.
    glb = Glb.__new__(Glb)
    glb.data = bytearray()
    part = dict(attributes={"POSITION": 0, "TEXCOORD_0": 1}, material=0)
    glb.doc = dict(
        asset={"version": "2.0"},
        buffers=[{}],
        nodes=[dict(name="Head", mesh=0)],
        meshes=[dict(primitives=[part])],
        materials=[dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))],
        textures=[dict(source=0)],
        accessors=[],
    )
    xyz = [[0, 0, 1], [1, 0, 1], [0, 1, 1]]
    uv = [[0, 0], [0.25, 0], [0, 0.25]]
    if not open_back:
        xyz.extend([[0, 0, -1], [0, 1, -1], [1, 0, -1]])
        uv.extend([[x + (0 if duplicate else 0.5), y] for x, y in reversed(uv)])
    for attr, kind in ((xyz, "VEC3"), (uv, "VEC2")):
        view = glb.append(np.array(attr, dtype="<f4").tobytes())
        glb.doc["accessors"].append(
            dict(bufferView=view, componentType=5126, count=len(attr), type=kind)
        )
    path.write_bytes(glb.pack())
    return path


def test_head_projection_is_not_a_silhouette_check(tmp_path):
    path = tmp_path / "seed.glb"
    for duplicate in (True, False):
        head(path, duplicate=duplicate)
        report = study(model=path, head="Head", views=None, out=None)
        assert report["head"]["shared_uv_samples"] == (3 if duplicate else 0)
        assert report["head"]["boundary_edges"] == 6
        assert not report["art_approved"]
    head(path, open_back=True)
    result = study(model=path, head="Head", views=None, out=None)
    assert result["head"]["boundary_edges"] == 3
    with pytest.raises(ValueError, match="unique head"):
        study(model=path, head="Unknown", views=None, out=None)


def test_pack_inputs_and_preserve_existing_project(tmp_path):
    views = []
    for yaw in ANGLES:
        file = tmp_path / f"{yaw}.png"
        Image.new("RGB", (12, 23), (0, yaw // 2, 42)).save(file)
        views.append(file)
    out = tmp_path / "run"
    model = head(tmp_path / "input.glb")
    with pytest.raises(ValueError, match="Duplicate"):
        study(model=model, head=None, views=views[:-1] + views[:1], out=out)
    assert not out.exists()
    report = study(model=model, head="Head", views=views, out=out)
    assert [v["yaw"] for v in report["views"]] == ANGLES
    assert json.loads((out / "study.json").read_text())["model"] == report["model"]
    assert (out / "seed.glb").read_bytes() == model.read_bytes()
    assert (out / "315.png").read_bytes() == views[-1].read_bytes()
    assert "GLTFExporter" in (out / "index.html").read_text()
    with pytest.raises(FileExistsError):
        study(model=model, head=None, views=views, out=out)
