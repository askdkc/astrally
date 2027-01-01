"""End-to-end gate tests with a deterministic test double at the Blender/EXR boundary."""

import json
import shutil

import numpy as np
import pytest
from PIL import Image

from astrally.movie.project import fingerprint, read_json, sha256
from astrally.production import board, face_passes, face_replay, fit
from astrally.production import face_edges as fe


def _parts(index):
    # Independently annotated visible ink, iris, face and hair. Hand covers the left eye.
    parts = {key: np.zeros((96, 96), bool) for key in fe.PARTS}
    parts["face"][24:66, 30:65] = True
    parts["hair"][16:24, 28:66] = True
    parts["texture"][17:23, 32 + index] = True
    parts["jaw"][65, 35:55] = True
    parts["lip"][56, 44:52] = True
    parts["nose"][46:50, 47] = True
    for side, x in (("r", 55), ("l", 38)):
        parts["e" + side][42:45, x] = True
        parts["face"][42:45, x] = False
        if side == "l" and index == 0:
            parts["face"][26:41, 33:44] = False
            continue
        parts["b" + side][29, x - 4 : x + 4] = True
        parts["x" + side][34:38, x - 4 : x + 4] = True
        parts["i" + side][34:38, x - 1 : x + 1] = True
    parts["head"] = parts["face"] | parts["hair"] | parts["el"] | parts["er"]
    return parts


def _channels(index):
    masks = _parts(index)
    ids = {}
    crypto = np.zeros((96, 96, 16), np.float32)
    for i, part in enumerate(
        (
            "face",
            "hair",
            "jaw",
            "texture",
            "xl",
            "xr",
            "bl",
            "br",
            "il",
            "ir",
            "nose",
            "lip",
            "el",
            "er",
            "other",
        )
    ):
        ids[part] = f"{0x40000000 + i:08x}"
        mask = masks[part] if part != "other" else ~masks["head"]
        crypto[..., 0].view(np.uint32)[mask] = int(ids[part], 16)
        crypto[..., 1][mask] = 1
    combined = np.ones((96, 96, 4), np.float32)
    return ids, combined, crypto


@pytest.fixture
def registered(tmp_path, monkeypatch):
    from PIL.PngImagePlugin import PngInfo
    from test_turnaround import _design

    design = _design(tmp_path)
    design["character_style"] = "anime"
    source = tmp_path / "actor.blend"
    source.write_bytes(b"unit test scene")
    folder = tmp_path / "actor.blend.fit"
    root = folder / "faces/lead"
    root.mkdir(parents=True)
    shutil.copyfile(source, root / source.name)
    for i, panel in enumerate(design["panels"]):
        path = tmp_path / panel["image"]["file"]
        if i < 8:
            rgba = np.zeros((96, 96, 4), np.uint8)
            for k, part in enumerate(
                (
                    "face",
                    "hair",
                    "texture",
                    "xl",
                    "xr",
                    "il",
                    "ir",
                    "bl",
                    "br",
                    "el",
                    "er",
                    "jaw",
                    "lip",
                    "nose",
                )
            ):
                rgba[_parts(i)[part]] = [150 + i, 13 * k, 180, 255]
            Image.fromarray(rgba).save(path)
            panel["image"]["sha256"] = sha256(path)
        meta = PngInfo()
        meta.add_text("fixture", "capture")
        with Image.open(path) as im:
            im.save(folder / path.name, pnginfo=meta)
    spec = tmp_path / "board.json"
    board.write_once(spec, design)
    lock = board.freeze(spec, diagnostic=True)
    state = board.checked(lock)
    views = {}
    for i, d in enumerate(fe.ANGLES):
        name = f"lead-{d}.png"
        shutil.copyfile(tmp_path / name, root / name)
        panel = dict(file=name, sha256=sha256(root / name))
        mask = root / f"{d}.png"
        Image.fromarray(fe.pack(_parts(i))[10:76, 20:75]).save(mask)
        camera = dict(yaw=i * 45, pitch=0, roll=0, x=48, y=48, pixels_per_mm=1, samples_per_pixel=1)
        views[d] = dict(
            panel=panel,
            reference_parts=dict(file=mask.name, sha256=sha256(mask), image_sha256=panel["sha256"]),
            crop=[20, 10, 75, 76],
            camera=camera,
            origin="original",
            reviewed=True,
            hidden={p: "covered by hand" for p in ("xl", "il", "bl")} if not i else {},
        )
    reg = root / "registration.json"
    data = dict(
        version="astrally.face-registration/1",
        source=dict(file=source.name, sha256=sha256(source)),
        actor="lead",
        artwork_sha256=state.digest,
        frame=1,
        center=[0, 0, 0],
        basis=np.eye(3).tolist(),
        projection="board",
        lines="ink",
        views=views,
        objects={k: k for k in _channels(0)[0]},
    )
    reg.write_text(json.dumps(data))
    monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(reg))

    # Keep the renderer's outputs independent of later changes to fit or reference files.
    frames = {d: (folder / f"lead-{d}.png").read_bytes() for d in fe.ANGLES}

    def render(temp):
        job = read_json(temp / "job.json")
        assert job["frame"] == 1 and (temp / job["model"]).read_bytes() == source.read_bytes()
        for d in job["views"]:
            (temp / f"{d}.png").write_bytes(frames[d])
        return dict(layer="test", frame=job["frame"])

    monkeypatch.setattr(face_replay, "_render", render)
    monkeypatch.setattr(
        face_replay, "read_passes", lambda path, layer: _channels(fe.ANGLES.index(path.stem))
    )
    return face_replay.capture(reg), lock, source


def test_visible_replay_required_even_for_exact_fit(registered):
    path, lock, source = registered
    result = fe.evaluate(path)
    assert result["passed"] and result["provenance_verified"] and not result["art_approved"]
    assert result["views"]["front"]["xl"] is None
    assert result["views"]["front"]["texture"]["f1"] == 1
    report = fit.measure(lock, source, device="cpu")
    assert fit.passed(report)
    assert fit.require_fit(board.checked(lock), lock.parent, source)["character_fit_sha256"]
    with pytest.raises(ValueError, match="review artwork"):
        fe.evaluate(path, review_art={"front": "f" * 64})
    with pytest.raises(ValueError, match="another model"):
        fe.evaluate(path, source=lock)
    (path.parent / "replay/front-passes.npz").unlink()
    with pytest.raises(ValueError, match="stale"):
        fit.require_fit(board.checked(lock), lock.parent, source)


def test_missing_face_features_stop_replay_even_with_exact_fit(registered, monkeypatch):
    from astrally.scripts.cel_law import tool_path

    if not all(shutil.which(name, path=tool_path()) for name in ("lispect", "z3")):
        pytest.skip("Requires Lispect and Z3")
    path, lock, source = registered
    # Simulate a fresh capture in which the beauty still matches but the visible
    # parts were classified as skin. This leaves the large head mask unchanged.
    read_passes = face_replay.read_passes

    def missing_parts(file, layer):
        ids, combined, crypto = read_passes(file, layer)
        if file.stem == "front":
            owner = crypto[..., 0].view(np.uint32)
            for part in ("xr", "ir", "br", "lip"):
                owner[owner == int(ids[part], 16)] = int(ids["face"], 16)
        return ids, combined, crypto

    monkeypatch.setattr(face_replay, "read_passes", missing_parts)
    path.unlink()
    shutil.rmtree(path.parent / "replay")
    face_replay.capture(path.parent / "registration.json")
    complete = fe.evaluate(path, full_diagnostics=True)
    assert complete["provenance_verified"] and not complete["passed"]

    def unexpected_render(*args):
        pytest.fail("a missing visible part must stop before replay")

    monkeypatch.setattr(face_replay, "_render", unexpected_render)
    report = fit.measure(lock, source, device="cpu")
    face = report["face_edges"]["actors"]["lead"]
    assert report["exact"] and report["initial_fit"]["passed"] and not fit.passed(report)
    assert not face["provenance_verified"] and not face["art_approved"]
    assert face["failures"] == ["front.xr", "front.ir", "front.br", "front.lip"]
    assert face["failures"] == complete["failures"]
    assert face["preflight_rejection"]["lispect"]["status"] == "proved"


def test_incomplete_pinned_reference_stops_capture(registered, monkeypatch):
    path, _, _ = registered
    reg = path.parent / "registration.json"
    data = read_json(reg)
    view = data["views"]["front"]
    mask = reg.parent / view["reference_parts"]["file"]
    with Image.open(mask) as im:
        parts = fe.unpack(np.asarray(im))
    parts["lip"][:] = False
    Image.fromarray(fe.pack(parts)).save(mask)
    view["reference_parts"]["sha256"] = sha256(mask)
    view["hidden"]["lip"] = "covered"
    reg.write_text(json.dumps(data))
    monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(reg))
    path.unlink()
    shutil.rmtree(path.parent / "replay")

    def unexpected_render(*args):
        pytest.fail("an incomplete reference must stop before capture")

    monkeypatch.setattr(face_replay, "_render", unexpected_render)
    with pytest.raises(
        ValueError, match=r"front: incomplete face reference coverage: lip\.missing"
    ):
        face_replay.capture(reg)
    assert not path.exists()


def test_lower_face_registration_and_crop(registered, tmp_path, monkeypatch):
    original, _, _ = registered
    root = tmp_path / "face-border"
    shutil.copytree(
        original.parent, root, ignore=shutil.ignore_patterns("replay", "face-edges.json")
    )
    reg = root / "registration.json"
    data = read_json(reg)
    data["lines"] = "geometry-face-border/1"
    data["objects"]["jaw"] = "face"
    for i, view in enumerate(data["views"].values()):
        view["jaw_start_y"] = 42 + i
        mask = root / view["reference_parts"]["file"]
        with Image.open(mask) as im:
            parts = fe.unpack(np.asarray(im))
        parts["jaw"] = fe.border(parts["face"])
        parts["jaw"][: 32 + i] = False  # crop top is 10 in full-panel coordinates
        Image.fromarray(fe.pack(parts)).save(mask)
        view["reference_parts"]["sha256"] = sha256(mask)

    def pin():
        reg.write_text(json.dumps(data))
        monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(reg))

    side = data["views"]["left"]
    start = side.pop("jaw_start_y")
    for bad in (None, 9, 76, 43.5, True):
        if bad is not None:
            side["jaw_start_y"] = bad
        pin()
        with pytest.raises(ValueError, match="jaw_start_y"):
            face_replay.capture(reg)
    side["jaw_start_y"] = start + 1
    pin()
    with pytest.raises(ValueError, match="left: reference jaw"):
        face_replay.capture(reg)
    side["jaw_start_y"] = start
    data["objects"]["jaw"] = "jaw"
    pin()
    with pytest.raises(ValueError, match="jaw ink"):
        face_replay.capture(reg)
    data["objects"]["jaw"] = "face"
    data["lines"] = "geometry"
    pin()
    with pytest.raises(ValueError, match="jaw_start_y"):
        face_replay.capture(reg)
    data["lines"] = "geometry-face-border/1"
    pin()
    manifest = face_replay.capture(reg)
    report = fe.evaluate(manifest)
    assert report["passed"]
    record = read_json(manifest)
    for d, row in report["views"].items():
        assert row["jaw"]["f1"] == row["texture"]["f1"] == 1
        assert record["extraction"]["jaw_start_y"][d] == data["views"][d]["jaw_start_y"]
    record["extraction"]["jaw_start_y"]["left"] += 1
    manifest.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="reopened model"):
        fe.evaluate(manifest)


@pytest.mark.parametrize(
    "change", ["black", "angle", "frame", "pass", "reference", "camera", "manifest"]
)
def test_rebound_artifacts_fail_replay(registered, change):
    path, _, _ = registered
    doc = read_json(path)
    row = doc["views"]["front"]
    if change == "black":
        img = path.parent / row["capture"]["file"]
        Image.new("RGBA", (55, 66), "black").save(img)
        row["capture"]["sha256"] = row["capture_parts"]["image_sha256"] = sha256(img)
    if change == "angle":
        other = doc["views"]["left"]["capture_parts"]
        row["capture_parts"].update(file=other["file"], sha256=other["sha256"])
    if change == "frame":
        doc["render"]["frame"] += 1
    if change == "pass":
        row["passes"] = doc["views"]["right"]["passes"]
    if change == "reference":
        row["reference"] = doc["views"]["back"]["reference"]
        row["reference_parts"]["image_sha256"] = row["reference"]["sha256"]
    if change == "camera":
        row["camera"]["x"] += 1
        row["capture_camera_sha256"] = fingerprint(row["camera"])
    if change == "manifest":
        doc["passed"] = True
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="reopened model"):
        fe.evaluate(path)


@pytest.mark.parametrize("key", ["frame", "crop", "mask", "source", "panel"])
def test_self_issued_registration_cannot_authorize_replay(registered, key):
    path, _, _ = registered
    reg = path.parent / "registration.json"
    data = read_json(reg)
    view = data["views"]["front"]
    if key == "frame":
        data["frame"] = 2
    if key == "crop":
        view["crop"][0] += 1
    if key == "mask":
        view["reference_parts"] = data["views"]["left"]["reference_parts"]
    if key == "panel":
        view["panel"] = data["views"]["left"]["panel"]
    if key == "source":
        data["source"] = view["panel"]
    reg.write_text(json.dumps(data))
    doc = read_json(path)
    doc["registration_sha256"] = sha256(reg)
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="verifier pin"):
        fe.evaluate(path)


def test_full_capture_bound_outside_crop(registered):
    _, lock, source = registered
    folder = source.parent / "actor.blend.fit"
    file = folder / "lead-front.png"
    with Image.open(file) as im:
        im.putpixel((0, 0), (1, 2, 3, 4))
        im.save(file)
    with pytest.raises(ValueError, match="measured fit capture"):
        fit.measure(lock, source, device="cpu")


def test_transparent_occluders_and_strand_lines():
    ids, combined, crypto = _channels(1)
    objects = {k: k for k in ids}
    row = crypto[34, 55]
    row[2:4] = row[:2]
    row[0] = np.uint32(int(ids["other"], 16)).view(np.float32)
    row[1], row[3] = 0.75, 0.25

    def iris():
        return fe.unpack(
            face_passes.extract(ids, combined, crypto, objects, contours=False, jaw_y=50)
        )["ir"]

    assert not iris()[34, 55]
    row[1], row[3] = 0.25, 0.75
    assert iris()[34, 55]
    row[3] = 0
    with pytest.raises(ValueError, match="coverage"):
        iris()
    hair = np.zeros((8, 8), bool)
    hair[1:7, 1:7] = 1
    owner = np.zeros_like(hair, int)
    owner[:, 4:] = 1
    line = face_passes._strand_lines(hair, owner)
    assert line.sum() == 6 and line[:, 4].sum() == 6


def test_stdio_refuses_rebound_black(tmp_path, gateway_mode):
    import asyncio
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from test_face_edges import rebound_black

    path, lock, source = rebound_black(tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "astrally.cli", "mcp", "--root", str(tmp_path)],
    )

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            face = await client.call_tool(
                "astrally_face_edges", {"manifest": str(path.relative_to(tmp_path))}
            )
            result = await client.call_tool(
                "astrally_fit", {"lock": lock.name, "source": source.name}
            )
            assert not result.isError
            if gateway_mode:
                assert face.isError and "requires its gateway" in face.content[0].text
            else:
                assert not face.isError and not json.loads(face.content[0].text)["passed"]
            summary = json.loads(result.content[0].text)
            assert summary["exact"] and not summary["passed"]
            assert not summary["face_edges"]["passed"] and not summary["art_approved"]

    asyncio.run(exercise())


def test_turnaround_fails_closed_on_legacy_masks(tmp_path):
    from test_face_edges import evidence
    from test_turnaround import _design

    from astrally.production import reconstruct, turnaround

    spec = tmp_path / "board.json"
    design = _design(tmp_path)
    design["character_style"] = "anime"
    board.write_once(spec, design)
    lock = board.freeze(spec, diagnostic=True)
    state = board.checked(lock)
    with pytest.raises(ValueError, match="Eight-view verification failed"):
        reconstruct.reconstruct(lock, None, tmp_path / "model")
    (source,) = (tmp_path / "model").glob("assembly-*/model.json")
    assert not read_json(source.parent / "turnaround/report.json")["passed"]
    folder = source.with_name(source.name + ".fit") / "faces/lead"
    folder.mkdir(parents=True)
    path = evidence(folder, source, state.digest)
    data = read_json(path)
    for direction, row in data["views"].items():
        row["panel_sha256"] = sha256(tmp_path / f"lead-{direction}.png")
    path.write_text(json.dumps(data))
    report = turnaround.verify_turnaround(lock, source, tmp_path / "check")
    assert not report["passed"] and not report["face_edges"]["passed"]
    assert not report["subjects"]["lead"]["below_target"]


def test_forged_frame_mask_with_same_path_and_valid_self_hash(registered):
    path, _, _ = registered
    doc = read_json(path)
    pin = doc["views"]["front"]["capture_parts"]
    file = path.parent / pin["file"]
    with Image.open(file) as image:
        parts = fe.unpack(np.asarray(image))
    # A one-pixel movement would still pass the edge tolerance. Replay must be exact.
    parts["texture"] = np.roll(parts["texture"], 1, axis=1)
    Image.fromarray(fe.pack(parts)).save(file)
    pin["sha256"] = sha256(file)
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="reopened model"):
        fe.evaluate(path)


def test_registered_panels_must_match_board_direction(registered):
    path, lock, source = registered
    reg = read_json(path.parent / "registration.json")
    panels = {d: v["panel"]["sha256"] for d, v in reg["views"].items()}
    panels["front"] = panels["right"]
    folder = source.with_name(source.name + ".fit")
    captures = {}
    for d in fe.ANGLES:
        file = folder / f"lead-{d}.png"
        captures[d] = file, sha256(file)
    with pytest.raises(ValueError, match="direction or reference panel"):
        fe.evaluate(
            path,
            source=source,
            artwork=board.checked(lock).digest,
            actor="lead",
            panels=panels,
            captures=captures,
        )


def test_study_opening_and_mouth_line_keep_secondary_marks_on_face():
    from astrally.production.face_parts import coverage_labels, study_features

    names = [
        "Sclera.R",
        "Lash.mid.R",
        "Crease.R",
        "Mouth",
        "Lip lower",
        "Iris.L",
        "Lower glow.L",
        "Upper liner.L",
        "Lower lid.L",
        "Crease.L",
        "Brow.L",
    ]
    objects = study_features(names)
    assert objects["Crease.R"] == objects["Crease.L"] == "eyelid_crease"
    assert objects["Lip lower"] == "lower_lip_accent"
    ids = {name: f"{0x40000000 + i:08x}" for i, name in enumerate(names)}
    crypto = np.zeros((1, len(names), 16), np.float32)
    crypto[..., 0].view(np.uint32)[0] = [int(ids[name], 16) for name in names]
    crypto[..., 1] = 1
    rgba = np.ones((1, len(names), 4), np.float32)
    masks = fe.unpack(
        face_passes.extract(ids, rgba, crypto, coverage_labels(objects), contours=False, jaw_y=0)
    )
    assert masks["head"].all() and masks["face"].all()
    assert np.flatnonzero(masks["xl"]).tolist() == [0, 1]
    assert np.flatnonzero(masks["xr"]).tolist() == [5, 6, 7, 8]
    assert np.flatnonzero(masks["ir"]).tolist() == [5, 6]
    assert np.flatnonzero(masks["br"]).tolist() == [10]
    assert np.flatnonzero(masks["lip"]).tolist() == [3]


@pytest.mark.parametrize(
    "bad", ["Crease.L", "Lip lower", "Sclera.R", "Lash.mid.R", "Mouth", "reference"]
)
def test_mixed_study_labels_rejected_before_render(registered, monkeypatch, bad):
    from astrally.production.face_parts import STUDY_DEFINITION, study_features

    path, _, _ = registered
    reg = path.parent / "registration.json"
    data = read_json(reg)
    data["part_definition"] = STUDY_DEFINITION
    for view in data["views"].values():
        view["reference_parts"]["definition"] = STUDY_DEFINITION
    names = [
        "Mouth",
        "Lip lower",
        "Crease.L",
        "Crease.R",
        "Lash.mid.R",
        "Sclera.L",
        "Sclera.R",
        "Iris.L",
        "Iris.R",
        "Brow.L",
        "Brow.R",
    ]
    data["objects"] = {k: k for k in ("face", "nose", "hair", "texture", "jaw", "el", "er")}
    data["objects"].update(study_features(names))

    def load():
        reg.write_text(json.dumps(data))
        monkeypatch.setenv("ASTRALLY_FACE_PINS", sha256(reg))
        return face_replay._registration(reg)

    assert load()[0] == data
    if bad == "reference":
        del data["views"]["right"]["reference_parts"]["definition"]
    else:
        data["objects"][bad] = {
            "Crease.L": "xr",
            "Lip lower": "lip",
            "Sclera.R": "xr",
            "Lash.mid.R": "other",
            "Mouth": "face",
        }[bad]
    with pytest.raises(ValueError, match="definition"):
        load()


def test_uniform_rebound_stops_before_blender(registered, monkeypatch):
    path, _, _ = registered
    doc = read_json(path)
    row = doc["views"]["front"]
    img = path.parent / row["capture"]["file"]
    Image.new("RGBA", (55, 66), "black").save(img)
    row["capture"]["sha256"] = row["capture_parts"]["image_sha256"] = sha256(img)
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(face_replay, "_render", lambda *_: pytest.fail("unnecessary render"))
    with pytest.raises(ValueError, match="front.*uniform"):
        fe.evaluate(path)


def test_nonuniform_rebound_still_requires_render(registered, monkeypatch):
    path, _, _ = registered
    doc = read_json(path)
    row = doc["views"]["front"]
    img = path.parent / row["capture"]["file"]
    with Image.open(img) as im:
        im.putpixel((10, 10), (30, 104, 80, 255))
        im.save(img)
    row["capture"]["sha256"] = row["capture_parts"]["image_sha256"] = sha256(img)
    path.write_text(json.dumps(doc))
    calls = []
    render = face_replay._render

    def traced(temp):
        calls.append(temp)
        return render(temp)

    monkeypatch.setattr(face_replay, "_render", traced)
    with pytest.raises(ValueError, match="reopened model"):
        fe.evaluate(path)
    assert len(calls) == 1


def test_render_failure_after_first_frame_cannot_publish(registered, monkeypatch):
    path, _, _ = registered
    render = face_replay._render

    def interrupted(temp):
        render(temp)
        raise ValueError("Blender failed after writing frames")

    monkeypatch.setattr(face_replay, "_render", interrupted)
    with pytest.raises(ValueError, match="Blender failed"):
        fe.evaluate(path)


def test_review_is_bound_and_never_overwritten(registered):
    from astrally.production.face_review import write_review

    path, _, _ = registered
    result = fe.evaluate(path)
    out = path.parent / "review.html"
    write_review(path, result, out)
    text = out.read_text()
    raw = text.split('<script id="evidence" type="application/json">')[1].split("</script>")[0]
    data = json.loads(raw)
    assert data["manifest"] == sha256(path)
    assert tuple(data["views"]) == fe.ANGLES
    assert data["views"]["front"]["layers"]["xl"] is None
    assert data["views"]["front"]["layers"]["texture"]["missing"] == 0
    with pytest.raises(FileExistsError):
        write_review(path, result, out)
    path.write_text("{}")
    with pytest.raises(ValueError, match="unchanged"):
        write_review(path, result, path.parent / "stale.html")
