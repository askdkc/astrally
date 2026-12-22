from types import SimpleNamespace

import numpy as np
import pytest

from astrally.face import head_check as check
from astrally.face import head_template as head
from astrally.face.head_fit import Model
from astrally.face.workflow_policy import plan


def readings():
    return {
        view: {
            part: dict(intersection=950, union=1000, max_error_mpx=500, span_mpx=10000)
            for part in parts
        }
        for view, parts in check.PARTS.items()
    }


def test_geometry_plan_and_each_exact_threshold():
    gate = plan()["local"]["before_texture"]
    assert gate["required_regions"] == check.PARTS
    assert len(check.PARTS) == 8 and sum(map(len, check.PARTS.values())) == 94
    rows = readings()
    assert check.prove(rows)["shape_passed"]
    rows["rear_oblique_l"]["ear_l"]["intersection"] -= 1
    rows["side"]["eye_r"]["max_error_mpx"] += 1
    verdict = check.prove(rows)
    assert not verdict["shape_passed"]
    assert set(verdict["below_target"]) == {"side.eye_r", "rear_oblique_l.ear_l"}
    assert verdict["lispect"]["theorems"] == 95


@pytest.mark.parametrize("mode", ["view", "part", "bad_count", "feature"])
def test_geometry_incomplete(mode):
    rows = readings()
    if mode == "view":
        del rows["back"]
    if mode == "part":
        del rows["side_l"]["ear_l"]
    if mode == "bad_count":
        rows["front"]["chin"]["union"] = 0
    if mode == "feature":
        del rows["front"]["nose"]["span_mpx"]
    with pytest.raises((KeyError, ValueError)):
        check.prove(rows)


def test_disjoint_vertical_constraints_and_shared_camera():
    def cam(cy):
        return SimpleNamespace(
            cy=cy, px_m=2000.0, features={"mouth": [[0, 3], [30, 0], [60, 2], [30, 15], [30, 4]]}
        )

    views = {"front": cam(80), "oblique": cam(80)}
    pack = SimpleNamespace(views=views)
    assert not check.conflicts(pack)["conflicts"]
    views["oblique"] = cam(96)
    result = check.conflicts(pack)
    assert result["lispect"]["theorems"] == 5
    assert min(row["gap_um"] for row in result["conflicts"]) > 4000


def test_displacement_bounds_and_shared_seam(tmp_path):
    model = Model()
    values = np.zeros_like(model.limit)
    assert np.array_equal(model.vertices(values), model.base)
    values[model.names.index("bob_width")] = 4
    changed = model.vertices(values)
    hair = model.owner == 2
    assert np.array_equal(model.base[~hair], changed[~hair])
    assert np.max(abs(changed[hair] - model.base[hair])) > 3
    values[model.names.index("chin_y")] = 3
    assert np.max(abs(model.vertices(values)[~hair] - changed[~hair])) > 2
    values[0] = np.nan
    with pytest.raises(ValueError):
        model.vertices(values)
    file = tmp_path / "controls.json"
    file.write_text("{}")
    with pytest.raises(ValueError):
        model.read_values(file)
    for ids in check.ANCHORS.values():
        assert (model.owner[ids] == 1).all()


def test_nearest_surface_and_reverse_angle():
    v = np.float32([[-1, 1, -1], [1, 1, -1], [1, 1, 1], [-1, 1, 1]])
    data = np.concatenate([v, v * [1, -1, 1]])
    ras = head.Raster({"two": (8, np.arange(8, dtype="i").reshape(2, 4))})
    for yaw, first in [(0, True), (180, False)]:
        cam = SimpleNamespace(cx=16, cy=16, yaw=yaw, px_m=10000)
        ids, _ = ras(head.project(data, cam), (32, 32))
        assert (ids[16, 16] < 4) == first
        assert ids[0, 0] == -1
        assert (ids >= 0).sum() == 400


def test_source_pin_and_view_set(tmp_path):
    from astrally.movie.project import sha256

    file = tmp_path / "lock.json"
    file.write_text('{"version":"astrally.head-fit/1","humanoit":"portrait","views":{}}')
    with pytest.raises(ValueError, match="Changed"):
        check.load_pack(file, "0" * 64)
    with pytest.raises(ValueError, match="eight"):
        check.load_pack(file, sha256(file))


def test_tilted_frame_and_disjoint_rays():
    m = head.frame(38, 5, -3)
    np.testing.assert_allclose(m @ m.T, np.eye(3), atol=1e-12)
    xy = [[100.0, 100.0], [140.0, 92.0], [180.0, 100.0], [140.0, 112.0], [140.0, 100.0]]
    cam = SimpleNamespace(
        cx=100, cy=100, px_m=2000.0, pitch=4.0, roll=2.0, yaw=35.0, features={"mouth": xy}
    )
    pack = SimpleNamespace(views={"front": cam, "oblique": cam})
    assert not check.conflicts(pack)["conflicts"]
    pack.views["oblique"] = SimpleNamespace(**{**vars(cam), "cy": 120})
    result = check.conflicts(pack)
    assert len(result["conflicts"]) == 5
    for item in result["conflicts"]:
        assert item["observed"] > item["allowed"] + item["box_bound"]


def test_reject_incomplete_texture_receipt(tmp_path):
    from astrally.face.head_fit import before_texture

    assert before_texture(None, None, None, tmp_path) is None
    with pytest.raises(ValueError, match="together"):
        before_texture(tmp_path, None, "abc", tmp_path)


def test_lispect_failure_prevents_geometry_pass(monkeypatch):
    def reject(*args, **kwargs):
        raise ValueError("Rejected")

    monkeypatch.setattr(check, "verify_program", reject)
    with pytest.raises(ValueError, match="Rejected"):
        check.prove(readings())


def test_each_mesh_is_bounded():
    v, faces, owner = head.template()
    assert len(v) == len(owner)
    assert set(faces) == set(head.GROUPS)
    assert np.abs(v).max() < 500
    for n, q in faces.values():
        assert q.shape[1] == 4 and q.min() >= 0 and q.max() < n


def test_real_portrait_hypotheses_fail_closed():
    from pathlib import Path

    from astrally.movie.project import sha256

    root = Path(__file__).resolve().parents[1] / "examples" / "face-benchmark"
    stages = []
    for name in ("eight", "tilt"):
        path = root / f"{name}.json"
        pack, _ = check.load_pack(path, sha256(path))
        assert sum(c.origin == "inferred" for c in pack.views.values()) == 6
        assert check.conflicts(pack)["conflicts"]
        stages.append(pack)
    for view, camera in stages[0].views.items():
        changed = stages[1].views[view]
        assert camera.features == changed.features
        assert camera.reference == changed.reference
        assert camera.regions == changed.regions


def test_reject_mirrored_view(tmp_path):
    from PIL import Image

    from astrally.face.match import check_unique

    seen = set()
    image = Image.fromarray(np.arange(225, dtype=np.uint8).reshape(15, 15))
    check_unique(image, seen)
    check_unique(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT), seen)
    with pytest.raises(ValueError, match="Repeated"):
        check_unique(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT), seen)


def test_auricles_are_closed_relief_meshes():
    from astrally.face.head_anatomy import auricle

    for sign in [-1, 1]:
        v, q = auricle(sign)
        edges = np.stack((q.ravel(), np.roll(q, -1, axis=1).ravel()), 1)
        keys, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
        assert np.all(counts == 2)
        assert len(v) - len(keys) + len(q) == 2
        assert len(np.unique(edges, axis=0)) == len(edges)
        a, b, c, d = v[q].transpose(1, 0, 2)
        assert (np.linalg.norm(np.cross(a - c, b - d), axis=1) > 0.01).all()
        assert np.sum(a * np.cross(b, c) + a * np.cross(c, d)) > 0
        assert np.all(np.ptp(v, axis=0) > [20, 30, 50])
        assert np.all(sign * v[:, 0] > 0)


def test_shared_bob_volume_and_landmarks():
    from astrally.face.head_anatomy import cap

    outer, inner = cap()
    assert outer.shape == inner.shape == (128, 145, 3)
    assert np.isfinite(outer).all() and np.isfinite(inner).all()
    assert (np.linalg.norm(outer[:60] - inner[:60], axis=2) > 3).all()
    v, faces, owners = head.template()
    assert faces["Head"][0] > max(max(i) for i in check.ANCHORS.values())
    for part, idx in check.ANCHORS.items():
        assert np.all(owners[idx] == 1), part
        assert np.all(v[idx, 1] > 45), part
    names = [item[0] for item in head.controls(v, owners)]
    assert len(names) == len(set(names))
    assert {"pinna_angle_r", "pinna_width_l", "pinna_height_r", "bob_tuck_l_x"} <= set(names)


def test_portrait_rebuild_preserves_the_two_masters_and_detects_inference_conflicts():
    from pathlib import Path

    from astrally.movie.project import sha256

    root = Path(__file__).resolve().parents[1] / "examples" / "face-benchmark"
    revised = root / "rebuild" / "revised.json"
    pack, labels = check.load_pack(revised, (root / "rebuild" / "revised.pin").read_text().strip())
    original, _ = check.load_pack(root / "eight.json", sha256(root / "eight.json"))
    primary = {}
    for name, cam in pack.views.items():
        if name in ("front", "oblique"):
            assert cam.reference == original.views[name].reference
            assert cam.features == original.views[name].features
            assert cam.regions == original.views[name].regions
            primary[name] = cam
        else:
            assert cam.origin == "inferred"
            assert cam.reference.sha256 != original.views[name].reference.sha256
            assert not (labels[name][: len(labels[name]) // 2] == 5).any()
    assert not check.conflicts(pack.model_copy(update={"views": primary}))["conflicts"]
    diagnostic = check.conflicts(pack)
    assert len(diagnostic["conflicts"]) == 11
    assert all(item["lower_bound_fraction"] > 0.05 for item in diagnostic["conflicts"])
    assert max(item["lower_bound_fraction"] for item in diagnostic["conflicts"]) > 0.07


def test_occlusion_contours_belong_to_nearer_patch():
    from astrally.face.head_contour import distances
    from astrally.face.head_fit import exposed_edge

    labels = np.ones((48, 64), np.uint8)
    labels[12:36, 19:44] = 3
    depth = np.where(labels == 3, 41.0, 17.0).astype("f")
    assert not exposed_edge(labels == 1, depth).any()
    assert exposed_edge(labels == 3, depth)[12, 22]
    fields = distances(labels)
    assert fields[3][12, 22] < 0 < fields[3][11, 22]
    assert fields[1][12, 22] > 0 > fields[1][11, 22]


def test_studio_reuses_intact_multires_head_and_both_eyes():
    from astrally.face import studio_head as studio

    model = Model("studio")
    assert model.anchors == studio.ANCHORS
    assert "Ear.L" not in model.faces and "Ear.R" not in model.faces
    points, faces, owners, roles = studio.template()
    n, q = faces["Head"]
    with np.load(studio.DATA) as data:
        original = data["HeadQ"].cumsum(0, dtype="i")
        assert len(data["HeadV"]) == 259473
        assert np.array_equal(q[: len(original)], original)
        assert len(original) > 250000
        for name in ["Eye.L", "Eye.R"]:
            assert np.array_equal(faces[name][1], data[name + "Q"].cumsum(0))
    assert set(roles) == {1, 3, 4, 5, 6}
    assert len(roles) == len(q)
    assert np.isfinite(points).all()
    assert (owners[np.concatenate(list(studio.ANCHORS.values()))] == 1).all()
    for side in (3, 4):
        assert np.intersect1d(q[roles == 1], q[roles == side]).size > 0
    assert q.max() < n
    assert np.max(model.limit) <= 8
    assert plan()["local"]["before_texture"]["template"] == "studio"


def test_profile_intersections_distinguish_directions_and_crops():
    from astrally.face.head_contour import profile_edges

    labels = np.zeros((6, 32), "uint8")
    labels[1:5, 5:24] = 1
    ids = np.full(labels.shape, -1, "i")
    ids[1:5, 7:21] = np.arange(14)
    labels[3, 5] = 6
    labels[4, 0] = 1
    for left, idx, error, count in [(True, 0, -2, 2), (False, 13, 3, 4)]:
        actual, delta = profile_edges(labels, ids, left)
        assert len(actual) == count and (actual == idx).all() and (delta == error).all()


def test_bob_continues_around_the_nape_without_bridging_the_forehead():
    from astrally.face.head_anatomy import cap
    from astrally.face.studio_head import hair

    for mesh in (cap()[0], next(hair())[1].reshape(128, 145, 3)):
        assert np.linalg.norm(np.diff(mesh, axis=1), axis=2).max() < 9
        assert mesh[50, 72, 1] < -65
        assert mesh[50, 0, 1] > 30 and mesh[50, -1, 1] > 30
        assert np.max(np.abs(mesh[:18, 0] - mesh[:18, -1])) < 0.001
