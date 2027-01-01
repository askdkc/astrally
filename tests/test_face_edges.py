"""A single under-target part blocks even a perfect full-body fit."""

import json

import numpy as np
import pytest
from PIL import Image

from astrally.movie.project import fingerprint, sha256
from astrally.production import face_edges as fe


def evidence(root, source, artwork):
    def write(name, a):
        p = root / (name + ".png")
        Image.fromarray(a).save(p)
        return dict(file=p.name, sha256=sha256(p))

    base = np.zeros((64, 64), bool)
    base[8:56, 8:56] = True
    tags = {}
    for i, n in enumerate(fe.PARTS):
        mask = np.zeros_like(base)
        x, y = 10 + 10 * (i % 4), 10 + 9 * (i // 4)
        mask[y : y + 5, x : x + 6] = 1
        tags[n] = mask
    tags["head"] = base
    tags["face"] = base.copy()
    tags["texture"] = tags["hair"].copy()
    for side in "lr":
        tags["i" + side] = tags["x" + side].copy()
    a = fe.pack(tags)
    views = {}
    for i, name in enumerate(fe.ANGLES):
        image = np.zeros((64, 64, 3), np.uint8)
        image[base] = [200, 170, 140]
        image[8 + i, 23:30] = 0
        art = write(f"{i}-art", image)
        image[20, 20] = i
        capture = write(f"{i}-capture", image)
        cam = dict(yaw=i * 45, pitch=0, roll=0, x=32, y=32, pixels_per_mm=1, samples_per_pixel=1)
        views[name] = dict(
            camera=cam,
            source_sha256=sha256(source),
            capture_camera_sha256=fingerprint(cam),
            origin="original",
            reviewed=True,
            reference=art,
            capture=capture,
            reference_parts=dict(write(f"{i}-refmask", a), image_sha256=art["sha256"]),
            capture_parts=dict(write(f"{i}-mask", a), image_sha256=capture["sha256"]),
        )
    p = root / "face-edges.json"
    p.write_text(
        json.dumps(
            dict(
                version=fe.LEGACY_VERSION,
                source=dict(file=source.name, sha256=sha256(source)),
                actor="lead",
                artwork_sha256=artwork,
                views=views,
            )
        )
    )
    return p


def test_part_edge_not_area_or_average(tmp_path):
    src = tmp_path / "hero.glb"
    src.write_bytes(b"scene")
    path = evidence(tmp_path, src, "a" * 64)
    report = fe.evaluate(path)
    assert report["diagnostic_only"] and not report["passed"]
    assert report["views"]["front"]["xl"]["f1"] == 1
    record = json.loads(path.read_text())
    m = record["views"]["front_right"]["capture_parts"]
    p = tmp_path / m["file"]
    parts = fe.unpack(np.array(Image.open(p)))
    parts["br"] = np.roll(parts["br"], 9, axis=1)
    Image.fromarray(fe.pack(parts)).save(p)
    with pytest.raises(ValueError, match="stale"):
        fe.evaluate(path)
    m["sha256"] = sha256(p)
    record["passed"] = True
    path.write_text(json.dumps(record))
    report = fe.evaluate(path)
    assert not report["passed"]
    assert report["failures"] == [
        "front_right.br",
        "legacy face evidence lacks verified render passes",
    ]
    assert report["views"]["front_right"]["face"]["iou"] == 1
    src.write_bytes(b"next")
    with pytest.raises(ValueError, match="another model"):
        fe.evaluate(path, source=src)


def test_eight_views_and_camera(tmp_path):
    src = tmp_path / "hero.glb"
    src.write_bytes(b"scene")
    path = evidence(tmp_path, src, "a" * 64)
    data = json.loads(path.read_text())
    data["views"].pop("back")
    data["views"]["left"]["origin"] = "generated_draft"
    path.write_text(json.dumps(data))
    report = fe.evaluate(path)
    assert report["failures"] == [
        "back.missing",
        "left.unreviewed",
        "legacy face evidence lacks verified render passes",
    ]
    data["views"]["right"]["camera"]["x"] += 3
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="camera changed"):
        fe.evaluate(path)


def test_native_two_pixel_tolerance():
    a = np.zeros((90, 90), bool)
    a[10:50, 10] = True
    assert fe.compare(a, np.roll(a, 5, 1), scale=2.5)["passed"]
    assert fe.compare(a, np.roll(a, 6, 1), scale=2.5)["f1"] == 0
    assert fe.compare(a, ~np.ones_like(a))["f1"] == 0


def test_missing_manifest_blocks_board_fit(tmp_path):
    from test_character_quality import _fixture

    from astrally.production import board

    lock, source, _ = _fixture(tmp_path)
    state = board.checked(lock)
    state.board.character_style = "anime"
    report = fe.board_report(state, source)
    assert not report["passed"]
    assert "missing" in report["actors"]["lead"]["failures"][0]
    state.board.character_style = None
    assert not fe.board_report(state, source)["passed"]


def test_face_evidence_required_even_when_pixels_exact(tmp_path):
    from test_character_quality import _fixture

    from astrally.production import board, fit

    lock, source, obs = _fixture(tmp_path)
    state = board.checked(lock)
    state.board.character_style = "anime"
    state.digest = fingerprint(state.board.model_dump(exclude_none=True))
    lock.write_text(state.model_dump_json(exclude_none=True))
    evidence_data = json.loads(obs.read_text())
    evidence_data["board_sha256"] = state.digest
    obs.write_text(json.dumps(evidence_data))
    report = fit.measure(lock, source, device="cpu")
    assert report["exact"]
    assert not report["face_edges"]["passed"]
    with pytest.raises(ValueError, match="face-to-face"):
        fit.require_fit(board.checked(lock), tmp_path, source)


def test_hidden_mark_cannot_excuse_a_visible_region(tmp_path):
    src = tmp_path / "head.glb"
    src.write_bytes(b"shape")
    path = evidence(tmp_path, src, "e" * 64)
    data = json.loads(path.read_text())
    data["views"]["front"]["hidden"] = {"xl": "occluded"}
    path.write_text(json.dumps(data))
    assert "front.xl" in fe.evaluate(path)["failures"]


def rebound_black(root):
    from test_character_quality import _fixture

    from astrally.production import board

    lock, source, obs = _fixture(root)
    state = board.checked(lock)
    state.board.character_style = "anime"
    state.digest = fingerprint(state.board.model_dump(exclude_none=True))
    lock.write_text(state.model_dump_json(exclude_none=True))
    obs.write_text(json.dumps(dict(json.loads(obs.read_text()), board_sha256=state.digest)))
    folder = obs.parent / "faces" / "lead"
    folder.mkdir(parents=True)
    (folder / source.name).write_bytes(source.read_bytes())
    path = evidence(folder, source, state.digest)
    raw = json.loads(path.read_text())
    panels = {p.id: p.image.sha256 for p in state.board.panels}
    for direction, row in raw["views"].items():
        row["panel_sha256"] = panels[getattr(state.board.cast["lead"], direction)]
    front = raw["views"]["front"]
    capture = folder / front["capture"]["file"]
    Image.new("RGB", (64, 64), "black").save(capture)
    front["capture"]["sha256"] = front["capture_parts"]["image_sha256"] = sha256(capture)
    path.write_text(json.dumps(raw))
    return path, lock, source


def test_rebound_black_cannot_pass(tmp_path):
    path, _, _ = rebound_black(tmp_path)
    assert not fe.evaluate(path)["passed"]


def test_rebound_black_cannot_issue_receipt(tmp_path):
    from astrally.production import board, fit

    _, lock, source = rebound_black(tmp_path)
    fit.measure(lock, source, device="cpu")
    with pytest.raises(ValueError, match="face-to-face"):
        fit.require_fit(board.checked(lock), tmp_path, source)


@pytest.mark.parametrize("line", [True, False])
@pytest.mark.parametrize("scale", [1, 1.233519911713502, 2.5, 8])
def test_cropped_edges_match_exhaustive_distances(monkeypatch, scale, line):
    import sys

    rng = np.random.default_rng(1203)
    samples = []
    for shape in [(1, 1), (1, 35), (35, 1), (47, 31)]:
        for _ in range(4):
            a, b = rng.random((2, *shape)) < 0.04
            a[0, 0] = True
            b[-1, -1] = True
            x, y = (a, b) if line else (fe.border(a), fe.border(b))
            delta = np.argwhere(x)[:, None] - np.argwhere(y)
            hits = (delta**2).sum(axis=-1) <= (2 * scale) ** 2
            samples.append((a, b, hits.any(axis=1).mean(), hits.any(axis=0).mean()))
    for fallback in [False, True]:
        if fallback:
            monkeypatch.setitem(sys.modules, "cv2", None)
        for a, b, recall, precision in samples:
            metric = fe.compare(a, b, line=line, scale=scale)
            assert metric["recall"] == recall and metric["precision"] == precision
            assert metric["iou"] == (None if line else (a & b).sum() / (a | b).sum())


def test_lispect_edge_hits_match_exhaustive_distances(monkeypatch):
    from astrally.direct import review_pixels

    if review_pixels.library() is None:
        pytest.skip("requires the compiled Lispect review kernel")
    shape = (256, 257)
    source, target = np.zeros((2, *shape), dtype=bool)
    rng = np.random.default_rng(903)
    for mask in (source, target):
        mask.flat[rng.choice(mask.size, 128, replace=False)] = True
    source[0, 0] = source[-1, -1] = target[0, 2] = target[-1, -2] = True
    queries, sites = np.argwhere(source), np.argwhere(target)
    distances = ((queries[:, None] - sites) ** 2).sum(axis=-1).min(axis=1)
    for radius in (2, np.sqrt(5), 9.5, 16):
        native = review_pixels.edge_hits(source, target, int((radius + 1e-6) ** 2))
        assert native is not None
        assert not native[~source].any()
        np.testing.assert_equal(native[source], distances <= (radius + 1e-6) ** 2)
        with monkeypatch.context() as fallback:
            fallback.setattr(review_pixels, "library", lambda: None)
            np.testing.assert_equal(fe._hits(source, target, radius), native)


def test_review_layer_matches_directional_failures():
    from astrally.production.face_review import _layer

    a = np.zeros((40, 55), bool)
    a[16, 20:31] = 1
    b = np.roll(a, 4, axis=1)
    metric = fe.compare(a, b, line=True)
    layer = _layer(a, b, "jaw", 1, metric)
    assert (layer["x"], layer["y"], layer["width"], layer["height"]) == (20, 16, 15, 1)
    assert layer["missing"] == layer["extra"] == 2
