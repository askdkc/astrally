"""Closed volume, held-out geometry, and strict admission for engineering drawings."""

import shutil
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.direct import mesh_scan
from astrally.movie.project import read_json
from astrally.production import reconstruct, volume

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("lispect", "clang", "z3")), reason="requires Lispect"
)


def projections(solid):
    return [solid.any(axis=i)[::-1].astype(float) for i in (1, 2, 0)]


def test_asymmetric_hull():
    # z, y, x. Not symmetric under any camera reversal.
    block = np.zeros((32, 32, 32), bool)
    block[3:24, 6:16, 1:28] = True
    block[10:19, :, 7:14] = False
    block[19:, :, 20:] = False
    block[:, 14:, 22:] = False
    masks = projections(block)
    mesh = mesh_scan.orthogonal_hull(*masks, [1.0, 2.0, 3.0], 32.0)
    vertices = np.array(mesh["vertices"])
    faces = mesh["faces"]
    edges = Counter((a, b) for f in faces for a, b in zip(f, f[1:] + f[:1], strict=True))
    assert all(n == 1 and edges[b, a] == 1 for (a, b), n in edges.items())
    assert len(vertices) - len(edges) // 2 + len(faces) == 0  # one through-hole
    a, b, c, d = vertices[faces].transpose(1, 0, 2)
    area = np.cross(b - a, d - a)
    assert (area * a).sum() / 3 == block.sum()
    # Check both sides of every face against the independent solid.
    normal = area / np.linalg.norm(area, axis=1, keepdims=True)
    centers = (a + b + c + d) / 4 - [1, 2, 3] + 16
    for sign in (-1, 1):
        xyz = np.floor(centers + sign * normal * 0.25).astype(int)
        assert np.all(block[tuple(xyz.T[::-1])] == (sign < 0))
    for angles, mask in zip([(0, 0), (90, 0), (0, 90)], masks, strict=True):
        view = volume.View(azimuth=angles[0], elevation=angles[1], width=32, target=[1.0, 2.0, 3.0])
        np.testing.assert_array_equal(volume.render(mesh, view, (32, 32), [0, 0, 0])[1], mask)


@pytest.mark.parametrize("reason", ["touch", "point", "fraction", "inconsistent", "many", "empty"])
def test_reject_degenerate_inputs(reason):
    block = np.zeros((64, 64, 64), bool)
    block[5:10, 5:10, 5:10] = True
    if reason == "touch":
        block[10:20, 5:10, 10:20] = True
    if reason == "point":
        block[10:20, 10:20, 10:20] = True
    if reason == "many":
        block[:, :, ::2] = True
    if reason == "empty":
        block[:] = False
    masks = projections(block)
    if reason == "fraction":
        masks[0][0, 0] = 0.3
    if reason == "inconsistent":
        masks[1][0, 0] = 1
    with pytest.raises(ValueError, match="compatible"):
        mesh_scan.orthogonal_hull(*masks, [0.0] * 3, 1.0)


def test_reopen_and_reject_camera_changes(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from benchmark_orthogonal import fixture

    lock, subject = fixture(tmp_path)
    out = tmp_path / "out"
    recipe = tmp_path / "orthogonal.json"
    result = reconstruct.reconstruct(lock, recipe, out, contour_device="cpu")
    assert result == reconstruct.reconstruct(lock, recipe, out, contour_device="cpu")
    assert not result["art_approved"]
    part = result["subjects"]["part"]
    root = Path(part["mesh"]).parent
    assert part["revisions"] == 1
    for name in subject.views:
        np.testing.assert_array_equal(
            np.asarray(Image.open(root / f"{name}.png")),
            np.asarray(Image.open(tmp_path / f"{name}.png")),
        )
    sandbox = Path(part["appearance"]["sandbox"])
    data = np.fromfile(sandbox / "triangles.bin", "<f4").reshape(-1, 3, 16)
    assert np.all(np.abs(data[:, :, 4:7]).sum(axis=2) == 1)
    assert np.all(data[:, :, 4:7] == data[:, :1, 4:7])
    assert not read_json(sandbox.parent / "appearance.json")["world"]["model"]["smooth"]
    with pytest.raises(ValueError, match="Different artwork"):
        reconstruct.reconstruct(lock, tmp_path / "volume.json", out)
    subject.views["side"].crop = True
    with pytest.raises(ValueError, match="aligned"):
        reconstruct._orthogonal(subject, {})
