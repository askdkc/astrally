"""Exercise multi-view depth, Gaussian gradients and a saved held-out evaluation."""

import importlib.util
import json
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.face.gaussians import Raster
from astrally.face.multiview import View, load_views, stereo
from astrally.face.train import train, write_ply

cv2 = pytest.importorskip("cv2")


@pytest.fixture(scope="module")
def raster():
    if not shutil.which("c++"):
        pytest.skip("requires C++17")
    return Raster()


def test_composite_gradient_all_parameters(raster):
    rng = np.random.default_rng(41)
    model = rng.normal(size=(3, 25)).astype("f") * 0.03
    model[:, :3] = [[0.05, 0.015, 0.9], [-0.001, -0.02, 1.1], [-0.04, 0.01, 1.01]]
    model[:, 13:16] += 0.65
    camera = View(
        "x",
        np.zeros((40, 40, 4), "f"),
        np.array([[110, 0, 19], [0, 110, 19], [0, 0, 1]]),
        np.eye(3),
        np.zeros(3),
        "",
    )
    _, _, grad, _ = raster.render(model, camera, True)
    for i in range(25):
        direction = np.zeros_like(model)
        delta = 1e-5 if i < 12 else 1e-3
        direction[0, i] = delta
        positive = raster.render(model + direction, camera, True)[1]
        negative = raster.render(model - direction, camera, True)[1]
        assert grad[0, i] == pytest.approx((positive - negative) / (2 * delta), rel=0.025, abs=0.01)


def test_alpha_order_occlusion(raster):
    model = np.zeros((2, 25), "f")
    model[:, 2] = [0.9, 1.1]
    model[0, 13] = 1
    model[1, 14] = 1
    view = View("test", np.zeros((1, 1, 4), "f"), np.eye(3), np.eye(3), np.zeros(3), "")
    for order in (model, model[::-1].copy()):
        pixel = raster.render(order, view)[0][0, 0]
        np.testing.assert_allclose(pixel, [0.5, 0.25, 0, 0.75])


def test_export_ply_covariance_and_sh(tmp_path):
    rng = np.random.default_rng(40)
    model = rng.normal(size=(8, 25)).astype("f")
    path = tmp_path / "model.ply"
    write_ply(path, model)
    ply = np.frombuffer(path.read_bytes().split(b"end_header\n")[1], dtype="<f4").reshape(-1, 26)
    np.testing.assert_array_equal(ply[:, :3], model[:, :3])
    for row, source in zip(ply, model, strict=True):
        w, x, y, z = row[22:]
        cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
        rotation = np.eye(3) + 2 * (cross @ cross + w * cross)
        b = source[3:12].reshape(3, 3)
        np.testing.assert_allclose(
            rotation @ np.diag(np.exp(2 * row[19:22])) @ rotation.T, b @ b.T, atol=3e-6
        )
        sh = row[9:18].reshape(3, 3)[:, [2, 0, 1]] * [-1, -1, 1] * 0.4886025119
        np.testing.assert_allclose(sh.ravel(), source[16:], atol=1e-6)


def capture(root, blank=False):
    # A random textured plane at world Z=0 photographed from a known arc.
    rng = np.random.default_rng(8)
    texture = cv2.GaussianBlur(rng.integers(20, 230, (200, 200, 3), dtype="uint8"), (5, 5), 1.3)
    k = np.array([[185.0, 0, 63.5], [0, 185.0, 63.5], [0, 0, 1.0]])
    for sub in ("color_image", "cameras_json"):
        (root / sub).mkdir()
    for i in range(7):
        r = cv2.Rodrigues(np.array([0, (i - 3) * 0.065, 0]))[0]
        rt = np.column_stack((r, [0, 0, 1]))
        projection = (
            k
            @ rt[:, [0, 1, 3]]
            @ np.linalg.inv(np.array([[185.0, 0, 99.5], [0, 185.0, 99.5], [0, 0, 1.0]]))
        )
        im = cv2.warpPerspective(texture, projection, (128, 128))
        if blank:
            im[:] = 120 + i
        Image.fromarray(im).save(root / "color_image" / f"v{i}.png")
        (root / "cameras_json" / f"v{i}.json").write_text(
            json.dumps(dict(K=k.tolist(), world2cam=rt.tolist()))
        )


def test_textured_plane_and_disjoint_holdout(tmp_path):
    capture(tmp_path)
    cameras, held, _ = load_views(tmp_path, ["v3"], 128)
    cloud, counts = stereo(cameras, 65, 1500, 23)
    assert len(held) == 1 and "v3" not in counts
    assert np.median(abs(cloud[:, 2])) < 0.005
    assert len(cloud) == 1500
    Image.open(tmp_path / "color_image/v0.png").save(
        tmp_path / "color_image/v3.png", compress_level=0
    )
    with pytest.raises(ValueError, match="Duplicate"):
        load_views(tmp_path, ["v3"], 128)


def test_reject_flat_ties_and_missing_views(tmp_path):
    capture(tmp_path, blank=True)
    with pytest.raises(ValueError, match="held-out"):
        load_views(tmp_path, [], 128)
    views, _, _ = load_views(tmp_path, ["v3"], 128)
    with pytest.raises(ValueError, match="depth agreement"):
        stereo(views, 128, 1000, 42)


def test_reopen_trained_model(tmp_path, raster):
    capture(tmp_path)
    out = tmp_path / "result"
    report = train(
        tmp_path,
        out,
        ["v3"],
        width=128,
        planes=65,
        steps=140,
        points=1400,
        maximum=2200,
        credit="</script>",
    )
    assert report["held_out"]["improved_views"] == ["v3"]
    assert report["training_views"] == 6
    assert "v3" not in json.loads((out / "support.json").read_text())
    assert (out / "held_out/v3.png").exists()
    assert '"credit":"</script>"' not in (out / "viewer.html").read_text()
    assert np.isfinite(np.load(out / "gaussians.npy")).all()
    with pytest.raises(FileExistsError):
        train(tmp_path, out, ["v3"])


def test_occlusion_does_not_carve_or_supply_gradients(raster):
    from astrally.face.gaussians import supported

    k = np.array([[5.0, 0, 10], [0, 5.0, 10], [0, 0, 1.0]])
    v = View("front", np.ones((20, 20, 4), "f"), k, np.eye(3), np.zeros(3), "")
    other = View("obstructed", np.zeros((20, 20, 4), "f"), k, np.eye(3), np.zeros(3), "")
    xyz = np.array([[0.0, 0.0, 1.0]])
    views = [v, v, v, other]
    assert not supported(xyz, views)[0]
    other.occlusion = np.zeros((20, 20), bool)
    other.occlusion[6:15, 6:15] = True
    assert supported(xyz, views)[0]
    model = np.zeros((1, 25), "f")
    model[0, :3] = xyz[0]
    image, loss, grad, _ = raster.render(model, other, True)
    assert image[10, 10, 3] > 0.4
    assert loss == 0 and not grad.any()


def test_preflight_masks_and_dimensions(tmp_path):
    capture(tmp_path)
    mask = tmp_path / "occlusion_mask"
    mask.mkdir()
    Image.new("L", (128, 128), 255).save(mask / "v2.png")
    with pytest.raises(ValueError, match="occluded"):
        load_views(tmp_path, ["v3"], 128)
    path = tmp_path / "cameras_json/v1.json"
    record = json.loads(path.read_text())
    record["image_size_y"] = 150
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="dimensions"):
        load_views(tmp_path, ["v3"], 128)


def test_sfm_pose_estimation(tmp_path):
    if importlib.util.find_spec("pycolmap") is None:
        pytest.skip("requires pycolmap")

    rng = np.random.default_rng(23)
    d = tmp_path / "color_image"
    d.mkdir()
    planes = []
    for z, x, y, radius in [
        (0.12, 0, 0, 0.245),
        (0.05, -0.08, 0.07, 0.048),
        (0, 0.07, -0.05, 0.048),
        (-0.06, 0.06, 0.07, 0.048),
    ]:
        tex = cv2.GaussianBlur(rng.integers(20, 240, (256, 256), np.uint8), (5, 5), 1.0)
        xy = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * radius + [x, y]
        planes.append((np.column_stack((xy, np.full(4, z))), tex))
    for i, angle in enumerate(np.linspace(-0.32, 0.32, 9)):
        image = np.zeros((320, 320), np.uint8)
        rotation = cv2.Rodrigues(np.array([0.05 * np.sin(i * 1.3), angle, 0]))[0]
        for corners, tex in planes:
            xyz = corners @ rotation.T + [0, 0, 1]
            uv = (xyz[:, :2] / xyz[:, 2:] * 650 + 159.5).astype("f")
            warp = cv2.getPerspectiveTransform(
                np.array([[0, 0], [255, 0], [255, 255], [0, 255]], "f"), uv
            )
            cv2.warpPerspective(tex, warp, (320, 320), dst=image, borderMode=cv2.BORDER_TRANSPARENT)
        Image.fromarray(image).save(d / f"c{i}.png")
    # The macOS PyTorch and COLMAP wheels can load incompatible OpenMP
    # runtimes. Isolate just the native reconstruction, keeping the numerical
    # assertions and held-out camera readback here in the test process.
    subprocess.run(
        [
            sys.executable, "-c",
            "import sys; from pathlib import Path; from astrally.face.sfm import recover; "
            "root = Path(sys.argv[1]); recover(root, root, ['c4'])",
            str(tmp_path),
        ],
        check=True,
        timeout=120,
    )
    result = tmp_path / "calibration"
    stats = json.loads((result / "sfm.json").read_text())
    assert len(stats["training"]) == 8 and "c4.png" not in stats["training"]
    assert stats["tracks"] > 100 and stats["test_inliers"]["c4"] > 12
    assert stats["reprojection_error"] < 1
    _, held, _ = load_views(result, ["c4"], 320)
    assert held[0].K[0, 0] == pytest.approx(650, rel=0.025)
