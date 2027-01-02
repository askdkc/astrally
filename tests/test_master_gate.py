"""Registration tests. Disposable keys and fixtures never confer production approval."""

import argparse
import copy
import os
import shutil
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PIL import Image, PngImagePlugin
from test_character_art import _pin, _save, add_test_reviews
from test_master import example, recipe
from test_turnaround import _design

from astrally.master import cli, gate
from astrally.master.schema import Asset, Select
from astrally.movie.project import fingerprint, read_json, sha256

BASE = dict(
    inventory="a" * 64, humanoit="b" * 64, bases=2, vertices=4636, radii=72, active=10, scale=90
)


def facts():
    errors = {f"{v}.{k}": 0 for v in ("front", "three_quarter") for k in gate.SEGMENTS}
    panels = {k: dict(score_ppm=1000000, different_pixels=0) for k in gate.PANELS}
    return errors, panels


def test_fixed_limits_no_averaging(monkeypatch):
    errors, panels = facts()
    monkeypatch.setattr(gate, "_verify", lambda *_: None)
    for group in errors:
        bad = {**errors, group: 20001}
        with pytest.raises(ValueError, match=group):
            gate.prove(BASE, bad, panels)
    for key in panels:
        for change in (dict(score_ppm=899999), dict(different_pixels=1)):
            bad = {**panels, key: {**panels[key], **change}}
            with pytest.raises(ValueError, match=key):
                gate.prove(BASE, errors, bad)
    with pytest.raises(ValueError, match="captures"):
        gate.prove(BASE, errors, {})
    with pytest.raises(ValueError, match="landmarks"):
        gate.prove(BASE, {}, panels)
    with pytest.raises(ValueError, match="Humanoit"):
        gate.prove({**BASE, "vertices": 0}, errors, panels)


def test_real_closed_proof():
    errors, panels = facts()
    if not shutil.which("lispect"):
        pytest.skip("requires Lispect")
    result = gate.prove(BASE, errors, panels)
    assert result["status"] == "proved" and result["theorems"] == 4 and result["obligations"] == 8


def test_absent_verifier(monkeypatch):
    monkeypatch.setattr(gate.cel_law, "tool_path", lambda: "/missing-lispect")
    monkeypatch.setattr(gate.cel_law.lispect, "native_binary", lambda: None)
    with pytest.raises(ValueError, match="Lispect and Z3"):
        gate.prove(BASE, *facts())


def test_missing_evidence_cannot_install_or_select(tmp_path, monkeypatch):
    scene = tmp_path / "a.blend"
    scene.write_bytes(b"example")
    raw = {**example(), "source_sha256": sha256(scene)}
    desc = tmp_path / "asset.json"
    _save(desc, raw)
    lib = tmp_path / "library"
    args = argparse.Namespace(operation="register", library=lib, scene=scene, descriptor=desc)
    monkeypatch.setattr(cli, "runner", lambda *_: pytest.fail("failed to block before Blender"))
    with pytest.raises(ValueError, match="signed master review"):
        cli.execute(args)
    assert not lib.exists()
    asset = Asset.model_validate(raw)
    choice = Select.model_validate(recipe(asset)["master"])
    folder = lib / choice.id / choice.revision
    folder.mkdir(parents=True)
    shutil.copyfile(scene, folder / "master.blend")
    shutil.copyfile(desc, folder / "asset.json")
    with pytest.raises(ValueError, match="unapproved"):
        cli.pinned_body(folder / "asset.json", folder / "master.blend")
    assert not cli.catalog(lib)["masters"]
    assert len(cli.catalog(lib)["unverified"]) == 1
    with pytest.raises(ValueError, match="unapproved"):
        cli.select(lib, choice)
    _save(folder / "approval.json", {"approved": True, "lispect": {"ok": True}})
    with pytest.raises(ValueError):
        cli.select(lib, choice)


def test_stock_identity_is_not_a_bypass(tmp_path):
    root = cli.BUNDLED["gym-fitness-hands"]
    desc = read_json(root / "asset.json")
    desc["provenance"] = "Different project"
    asset = Asset.model_validate(desc)
    choice = Select.model_validate(recipe(asset)["master"])
    folder = tmp_path / choice.id / choice.revision
    folder.mkdir(parents=True)
    shutil.copyfile(root / "master.blend", folder / "master.blend")
    _save(folder / "asset.json", desc)
    with pytest.raises(ValueError, match="unapproved"):
        cli.select(tmp_path, choice)


def sign_plan(tmp_path, monkeypatch, plan):
    keys = {role: Ed25519PrivateKey.generate() for role in gate.ROLES}
    names = dict(artist="maker", art_director="director", visual="qa")
    roles = {
        r: dict(
            name=names.get(r, "test-" + r), public_key=key.public_key().public_bytes_raw().hex()
        )
        for r, key in keys.items()
    }
    trust = tmp_path / "trust"
    trust.mkdir()
    monkeypatch.setattr(gate, "TRUST_DIRECTORY", trust)
    _save(trust / "lead.json", dict(roles=roles, plan_sha256=fingerprint(plan.model_dump())))
    return keys


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    master, sheet, _ = add_test_reviews(tmp_path, _design(tmp_path))
    for j, k in enumerate(("front", "three_quarter")):
        im = Image.new("RGBA", (96, 96), "white")
        im.putpixel((12, 15), (0, 0, 30 + j, 255))
        file = tmp_path / f"a-{k}.png"
        im.save(file)
        master["candidates"]["a"][k] = _pin(file)
    sheet["master"] = _save(tmp_path / "master.json", master)
    ref = _save(tmp_path / "sheet.json", sheet)
    points = {
        n: dict(object="Body", vertex=i, front=[10 + i, 12 + i], three_quarter=[10 + i, 15 + i])
        for i, n in enumerate(sorted(gate.LANDMARKS))
    }
    plan = gate.Review(
        version="astrally.master-review/1",
        actor="lead",
        sheet=ref,
        angled="front_left",
        cameras={k: k for k in gate.PANELS},
        points=points,
        humanoit="portrait",
        bases={name: "Inspected anatomy" for name in cli.BUNDLED},
        selection="Source anatomy compared",
        likeness="Eye corners checked",
        anatomy="Shoulder and hip spacing checked",
    )
    keys = sign_plan(tmp_path, monkeypatch, plan)
    args = argparse.Namespace(
        operation="prepare",
        scene=tmp_path / "scene.blend",
        descriptor=tmp_path / "asset.json",
        review=tmp_path / "review.json",
        library=tmp_path / "library",
        out=tmp_path / "prepare",
        signatures=tmp_path / "signatures.json",
    )
    _save(args.review, plan.model_dump())
    args.scene.write_bytes(b"fixture scene")
    asset = Asset.model_validate({**example(), "id": "lead", "source_sha256": sha256(args.scene)})
    _save(args.descriptor, asset.document())
    obs = dict(
        projected={
            k: {n: getattr(p, k) for n, p in plan.points.items()}
            for k in ("front", "three_quarter")
        },
        rig={},
        meshes={},
    )

    def fake_render(scene, work, asset, *, review):
        assert review["points"].keys() == gate.LANDMARKS
        (work / "captures").mkdir()
        for k in gate.PANELS:
            with Image.open(tmp_path / f"lead-{k}.png") as im:
                info = PngImagePlugin.PngInfo()
                info.add_text("synthetic", "fixture")
                im.save(work / "captures" / f"{k}.png", pnginfo=info)
        _save(work / "observed.json", obs)
        return obs

    monkeypatch.setattr(cli, "runner", fake_render)
    monkeypatch.setattr(gate, "base_evidence", lambda plan: BASE)
    if not shutil.which("lispect"):
        monkeypatch.setattr(gate, "_verify", lambda prog, n: dict(test_only=n))
    return SimpleNamespace(
        args=args,
        keys=keys,
        plan=plan,
        obs=obs,
        choice=Select.model_validate(recipe(asset)["master"]),
    )


def approved_request(fixture):
    args = fixture.args
    result = cli.execute(args)
    assert not result["approved"] and not args.library.exists()
    signed = {r: fixture.keys[r].sign(msg.encode()).hex() for r, msg in result["messages"].items()}
    _save(args.signatures, signed)
    args.operation = "register"
    return signed


@pytest.mark.parametrize(
    "bad", ["plan", "scene", "role", "point", "unmeasured", "receipt", "pixels", "trust"]
)
def test_signature_chain_and_replay(fixture, bad):
    args = fixture.args
    signed = approved_request(fixture)
    if bad == "plan":
        _save(args.review, {**fixture.plan.model_dump(), "anatomy": "now changed"})
    if bad == "role":
        _save(args.signatures, {**signed, "visual": signed["artist"]})
    if bad == "scene":
        args.scene.write_bytes(b"second revision")
        _save(args.descriptor, {**read_json(args.descriptor), "source_sha256": sha256(args.scene)})
    if bad == "point":
        fixture.obs["projected"]["front"]["nose_tip"] = [5, 5]
    if bad == "unmeasured":
        del fixture.obs["projected"]["front"]["chin"]
    if bad == "trust":
        path = gate.TRUST_DIRECTORY / "lead.json"
        data = read_json(path)
        data["roles"]["visual"]["public_key"] = data["roles"]["modeler"]["public_key"]
        _save(path, data)
    folder = args.library / "lead" / "2.0.0"
    if bad in ("receipt", "pixels"):
        assert cli.execute(args)["approved"]
        assert cli.select(args.library, fixture.choice)[1] == folder / "master.blend"
        assert len(cli.catalog(args.library)["masters"]) == 1
        if bad == "receipt":
            _save(folder / "observed.json", {**fixture.obs, "meshes": {"x": {}}})
        else:
            img = folder / "captures" / "back.png"
            with Image.open(img) as im:
                modified = im.copy()
            modified.putpixel((0, 0), (1, 2, 3, 0))
            modified.save(img)
        with pytest.raises(ValueError):
            cli.select(args.library, fixture.choice)
        assert not cli.catalog(args.library)["masters"]
    else:
        with pytest.raises(ValueError):
            cli.execute(args)
        assert not folder.exists()


def test_review_schema_no_policy_override(fixture):
    raw = fixture.plan.model_dump()
    for k in ("threshold", "approved", "program", "skip"):
        with pytest.raises(ValueError):
            gate.Review.model_validate({**raw, k: True})
    for k in ("points", "cameras"):
        edited = copy.deepcopy(raw)
        edited[k].popitem()
        with pytest.raises(ValueError):
            gate.Review.model_validate(edited)


@pytest.mark.blender
def test_real_blender_capture_and_registration(tmp_path, monkeypatch):
    """Calibrate a synthetic test pair against a disposable bundled control, then reopen."""
    if not shutil.which("lispect"):
        pytest.skip("requires Lispect")
    source = cli.BUNDLED["gym-fitness-ladies"]
    asset = Asset.model_validate({**read_json(source / "asset.json"), "id": "lead", "poses": [1]})
    master, sheet, _ = add_test_reviews(tmp_path, _design(tmp_path))
    cameras = {}
    sizes = {}
    for name, az in gate.TURNAROUND.items():
        cameras[name] = f"Ortho {az % 360:03d}"
        sizes[name] = [84, 150]
        sheet["views"][name].update(target=[0, 0, 0.82], scale=1.8)
    for i, name in enumerate(sorted(sheet["studies"])):
        cameras[name] = "Ortho 000"
        sizes[name] = [86 + 2 * i, 150]
    points = {
        k: dict(object="Anatomy", vertex=13 * i) for i, k in enumerate(sorted(gate.LANDMARKS))
    }
    calibrate = tmp_path / "calibration"
    calibrate.mkdir()
    request = dict(
        cameras=cameras, sizes=sizes, views=sheet["views"], angled="front_left", points=points
    )
    projected = cli.runner(source / "master.blend", calibrate, asset, review=request)["projected"]
    for k, p in points.items():
        p.update({v: row[k] for v, row in projected.items()})
    for name in gate.PANELS:
        file = tmp_path / f"lead-{name}.png"
        with Image.open(calibrate / "captures" / f"{name}.png") as im:
            im.save(file, compress_level=1)
        if name in gate.TURNAROUND:
            sheet["views"][name]["image"] = _pin(file)
        else:
            sheet["studies"][name] = _pin(file)
    # Independent synthetic landmark charts, not copies of the subject captures.
    from PIL import ImageDraw

    for key in ("front", "three_quarter"):
        chart = Image.new("RGB", (84,150), "white")
        draw = ImageDraw.Draw(chart)
        for point in points.values():
            x,y = point[key]
            draw.ellipse((x-1,y-1,x+1,y+1),fill="black")
        file = tmp_path / f"chart-{key}.png"
        chart.save(file)
        master["candidates"]["a"][key] = _pin(file)
    sheet["master"] = _save(tmp_path / "master.json", master)
    plan = gate.Review(
        version="astrally.master-review/1",
        actor="lead",
        sheet=_save(tmp_path / "sheet.json", sheet),
        cameras=cameras,
        angled="front_left",
        points=points,
        humanoit="portrait",
        bases={name: "Fixture sample" for name in cli.BUNDLED},
        selection="Test fixture only",
        likeness="Synthetic match",
        anatomy="Synthetic pose",
    )
    keys = sign_plan(tmp_path, monkeypatch, plan)
    args = argparse.Namespace(
        operation="prepare",
        scene=source / "master.blend",
        descriptor=tmp_path / "asset.json",
        review=tmp_path / "review.json",
        library=tmp_path / "library",
        out=tmp_path / "prepare",
        signatures=tmp_path / "signatures.json",
    )
    _save(args.review, plan.model_dump())
    _save(args.descriptor, asset.document())
    if not os.getenv("ASTRALLY_HUMANOIT_HOME"):
        monkeypatch.setattr(gate, "base_evidence", lambda plan: BASE)
    approved_request(SimpleNamespace(args=args, keys=keys))
    result = cli.execute(args)
    assert result["approved"]
    assert cli.catalog(args.library)["masters"][0]["pin"] == result["pin"]


@pytest.mark.usefixtures("standalone_install")
def test_mcp_dispatches_to_same_gate(fixture, monkeypatch):
    import asyncio

    pytest.importorskip("mcp")
    from astrally.face import gate as face_gate
    from astrally.mcp import create_server

    args = fixture.args
    signed = approved_request(fixture)

    async def ping(_session):
        return {"connected": True}

    monkeypatch.setattr(face_gate, "preflight", ping)
    server = create_server(args.scene.parent)
    monkeypatch.setattr(server, "get_context", lambda: SimpleNamespace(session=object()))
    inputs = {
        k: getattr(args, k).name for k in ("descriptor", "scene", "library", "review", "signatures")
    }

    async def exercise():
        _save(args.signatures, {**signed, "visual": signed["artist"]})
        from mcp.server.fastmcp.exceptions import ToolError

        with pytest.raises(ToolError, match="signature"):
            await server.call_tool("astrally_master_register", inputs)
        assert not (args.library / "lead" / "2.0.0").exists()
        _save(args.signatures, signed)
        with pytest.raises(ToolError, match="relative"):
            await server.call_tool(
                "astrally_master_register", dict(inputs, scene="../outside.blend")
            )
        await server.call_tool("astrally_master_register", inputs)
        assert cli.select(args.library, fixture.choice)[0].id == "lead"

    asyncio.run(exercise())


def test_reject_old_direct_surface_paths(tmp_path):
    from astrally.surface import fiber_stage, shoulder_fit

    src = tmp_path / "master.blend"
    src.write_bytes(b"unreviewed")
    desc = tmp_path / "asset.json"
    _save(desc, {**example(), "source_sha256": sha256(src)})
    with pytest.raises(ValueError, match="unapproved"):
        fiber_stage.body_study(desc, "Body", "Root", tmp_path, tmp_path / "out")
    assert shoulder_fit.run(SimpleNamespace(asset=desc, scene=src)) == 2
    assert not (tmp_path / "out").exists()


def test_proof_does_not_use_project_executable(monkeypatch, tmp_path):
    if not shutil.which("lispect"):
        pytest.skip("requires Lispect")
    monkeypatch.setenv("LISPECT", str(tmp_path / "fake"))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert gate.prove(BASE, *facts())["obligations"] == 8
