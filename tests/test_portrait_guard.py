"""Synthetic evidence checks execution boundaries, never a real art decision."""

import asyncio
import copy
import json
import subprocess
import sys
from pathlib import Path
from runpy import run_path

import pytest
from PIL import Image
from test_character_art import _pin, _save, add_test_reviews
from test_turnaround import _design

from astrally import creation
from astrally.production import board, portrait_guard
from astrally.scripts import cel_law


def fixture(root, model=None, change=None):
    master, sheet, spec = add_test_reviews(root, _design(root))
    spec["character_style"] = "anime"
    marks = dict(
        top_y=4,
        chin_y=34,
        neck_base_y=41,
        face_x=[14, 46],
        shoulder_x=[6, 54],
        mouth=[[24, 27], [30, 27], [36, 27]],
    )
    for review in (master, sheet):
        review["portrait"] = dict(
            oblique="front_right", front=copy.deepcopy(marks), three_quarter=copy.deepcopy(marks)
        )
    sheet["master"] = _save(root / "master.json", master)
    ref = copy.deepcopy(sheet)
    original = root / "source-art.blend"
    original.write_bytes(b"separate design revision")
    ref["model"] = _pin(original)
    for view in ref["views"].values():
        view["model_sha256"] = ref["model"]["sha256"]
    spec["character_art"]["lead"] = _save(root / "reference.json", ref)
    _save(root / "board.json", spec)
    lock = board.freeze(root / "board.json")
    for i, (name, row) in enumerate({**sheet["views"], **sheet["studies"]}.items()):
        capture = root / f"capture-{name}.png"
        Image.new("RGB", (96, 96), (18, 81, i)).save(capture)
        if name in sheet["views"]:
            row["image"] = _pin(capture)
        else:
            sheet["studies"][name] = _pin(capture)
    if model:
        sheet["model"] = _pin(model)
        for view in sheet["views"].values():
            view["model_sha256"] = sheet["model"]["sha256"]
    if change:
        change(master, sheet)
    return dict(
        board=_pin(lock),
        actors={"performer": "lead"},
        candidate_reviews={"lead": _save(root / "sheet.json", sheet)},
    )


def recipe(root, change=None):
    return creation.Creation(
        version="astrally.creation/1",
        master="design.blend",
        character_art=fixture(root, change=change),
        parts={"performer": dict(kind="character", objects=["Actor"])},
    )


def test_cli_mcp_and_full_chain(tmp_path, gateway_mode):
    spec = recipe(tmp_path)
    assert creation.plan(spec)["art_guard"]["status"] == "pending"
    path = tmp_path / "parts.json"
    path.write_text(spec.model_dump_json(exclude_unset=True))
    args = [sys.executable, "-m", "astrally.cli", "--json", "create-3d", str(path), "--art-check"]
    guard = portrait_guard.verify(spec, tmp_path)["art_guard"]
    if gateway_mode:
        blocked = subprocess.run(args, capture_output=True, text=True)
        assert blocked.returncode == 2 and "Lispect gateway" in blocked.stderr
    else:
        assert json.loads(subprocess.check_output(args))["art_guard"] == guard
    assert guard["status"] == "proved" and guard["art_approved"] is False
    assert guard["actors"]["lead"]["obligations"] == 2
    from astrally.mcp import create_server

    pytest.importorskip("mcp")

    async def run():
        server = create_server(tmp_path)

        async def call():
            return await server.call_tool("astrally_art_check", {"recipe": "parts.json"})

        names = {t.name for t in await server.list_tools()}
        if gateway_mode:
            assert "astrally_gateway" in names
            assert "astrally_art_check" not in names
            with pytest.raises(ValueError, match="requires its gateway"):
                await call()
        else:
            assert "astrally_art_check" in names
            assert json.loads((await call())[0].text)["art_guard"] == guard
        (tmp_path / "design.blend").write_bytes(b"another revision")
        with pytest.raises(ValueError, match="stale"):
            portrait_guard.verify(spec, tmp_path)
        from mcp.server.fastmcp.exceptions import ToolError

        error = ValueError if gateway_mode else ToolError
        reason = "requires its gateway" if gateway_mode else "stale"
        with pytest.raises(error, match=reason):
            await call()

    asyncio.run(run())
    rejected = subprocess.run(args, capture_output=True, text=True)
    assert rejected.returncode == 2
    assert ("Lispect gateway" if gateway_mode else "stale") in rejected.stderr


@pytest.mark.parametrize("angle", ["front", "three_quarter"])
@pytest.mark.parametrize(
    "key,value", [("neck_base_y", 49), ("face_x", [14, 43]), ("shoulder_x", [6, 60])]
)
def test_one_mismatch_prevents_blender(tmp_path, monkeypatch, angle, key, value):
    spec = recipe(tmp_path, lambda _, s: s["portrait"][angle].update({key: value}))
    monkeypatch.setattr(creation, "ask_before_blender", lambda: pytest.fail("started Blender"))
    with pytest.raises(ValueError, match=angle):
        creation.assemble(spec, tmp_path, tmp_path / "new.blend", None, 15)
    assert not (tmp_path / "new.blend").exists()


@pytest.mark.parametrize("kind", ["character", "face", "hair"])
def test_no_board_no_staging(tmp_path, kind):
    spec = creation.Creation(version="astrally.creation/1", parts={"p": dict(kind=kind)})
    with pytest.raises(ValueError, match="character_art"):
        creation.assemble(spec, tmp_path, tmp_path / "new.blend", None, 15)


def test_scale_and_two_pixel_boundary(tmp_path, monkeypatch):
    def scale(_, s):
        for key in ("front", "three_quarter"):
            s["portrait"][key].update(
                chin_y=49, neck_base_y=62, face_x=[16, 64], shoulder_x=[8, 80]
            )

    spec = recipe(tmp_path, scale)
    report = portrait_guard.verify(spec, tmp_path)["art_guard"]
    assert report["actors"]["lead"]["measurements"]["front"]["error_px"]["neck"] < 2
    monkeypatch.setattr(cel_law, "tool_path", lambda: str(tmp_path))
    monkeypatch.setattr(cel_law.lispect, "native_binary", lambda: None)
    with pytest.raises(ValueError, match="Lispect"):
        portrait_guard.verify(spec, tmp_path)


def test_binding_rejects_unrelated_master(tmp_path):
    spec = recipe(tmp_path)
    spec.master = "other.blend"
    (tmp_path / spec.master).write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="different Blender"):
        portrait_guard.verify(spec, tmp_path)
    spec.character_art.actors["performer"] = "wrong"
    with pytest.raises(ValueError, match="Unreviewed"):
        portrait_guard.verify(spec, tmp_path)


def test_hair_requires_selected_pair(tmp_path):
    pytest.importorskip("cv2")
    pytest.importorskip("scipy")
    from test_hair_reconstruction import cli

    example = Path(__file__).resolve().parents[1] / "examples/fiber/hair_views.py"
    path = run_path(str(example))["create"](tmp_path / "refs")
    data = json.loads(path.read_text())
    del data["diagnostic"]
    _save(path, data)
    assert cli("reconstruct", path, tmp_path / "missing") == 2
    assert not (tmp_path / "missing").exists()
    fixture(path.parent)
    data["character_master"] = _pin(path.parent / "master.json")
    _save(path, data)
    assert cli("reconstruct", path, tmp_path / "fit") == 0
    report = json.loads((tmp_path / "fit/report.json").read_text())
    assert report["art_guard"]["status"] == "proved"
    (path.parent / "a-front.png").write_bytes(b"replaced")
    assert cli("reconstruct", path, tmp_path / "changed") == 2
    assert not (tmp_path / "changed").exists()


def test_changed_art_before_publication(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from astrally import creation_mcp

    spec = recipe(tmp_path)

    async def inventory(*args):
        return {}

    def worker(_, paths, **kwargs):
        (tmp_path / "a-front.png").write_bytes(b"changed after preflight")
        Path(paths[1]).write_bytes(b"draft")
        Path(paths[2]).write_text('{"scene_objects":{}}')
        return SimpleNamespace(success=True)

    monkeypatch.setattr(creation, "ask_before_blender", lambda: None)
    monkeypatch.setattr(creation_mcp, "enabled", lambda required: False)
    monkeypatch.setattr(creation_mcp, "check_recipe", inventory)
    monkeypatch.setattr(creation, "run_blender_script", worker)
    monkeypatch.setattr(creation.model_guard, "verify", lambda *args: {})
    target = tmp_path / "out.blend"
    with pytest.raises(ValueError, match="stale"):
        creation.assemble(spec, tmp_path, target, None, 10)
    assert not target.exists() and not list(tmp_path.glob(".astrally-*.blend"))


def test_legacy_sheet_is_not_a_stage_pass(tmp_path):
    spec = recipe(tmp_path, lambda m, s: (m.pop("portrait"), s.pop("portrait")))
    with pytest.raises(ValueError, match="landmarks"):
        portrait_guard.verify(spec, tmp_path)


def test_reviewers_are_normalized_for_proof(tmp_path):
    spec = recipe(tmp_path, lambda m, s: s.update(reviewer="ＭＡＫＥＲ"))
    with pytest.raises(ValueError, match="Lispect"):
        portrait_guard.verify(spec, tmp_path)


def test_reference_cannot_stage_itself_or_fit_under_an_alias(tmp_path):
    from astrally.production import fit

    spec = recipe(tmp_path)
    duplicate = tmp_path / "renamed.blend"
    duplicate.write_bytes((tmp_path / "source-art.blend").read_bytes())
    spec.master = duplicate.name
    with pytest.raises(ValueError, match="Lispect rejected self-reference"):
        portrait_guard.verify(spec, tmp_path)
    state = board.checked(tmp_path / "board.lock.json")
    with pytest.raises(ValueError, match="Lispect rejected self-reference"):
        fit._report(state, tmp_path, duplicate)


def test_candidate_proof_is_required(tmp_path):
    spec = recipe(tmp_path)
    spec.character_art.candidate_reviews.clear()
    with pytest.raises(ValueError, match="candidate_reviews"):
        portrait_guard.verify(spec, tmp_path)


@pytest.mark.parametrize(
    "slot", ["front", "back_left", "hair_texture", "eye_shape", "nose_shape", "mouth_shape"]
)
def test_reencoded_reference_is_not_a_candidate(tmp_path, slot):
    def reuse(_, sheet):
        capture = tmp_path / "renamed.png"
        with Image.open(tmp_path / f"lead-{slot}.png") as im:
            im.save(capture, compress_level=0)
        if slot in sheet["views"]:
            sheet["views"][slot]["image"] = _pin(capture)
        else:
            sheet["studies"][slot] = _pin(capture)

    spec = recipe(tmp_path, reuse)
    with pytest.raises(ValueError, match="distinct visible"):
        portrait_guard.verify(spec, tmp_path)


def test_invalid_technical_review_cannot_freeze(tmp_path):
    recipe(tmp_path)
    spec = json.loads((tmp_path / "board.json").read_text())
    ref = json.loads((tmp_path / "reference.json").read_text())
    ref["portrait"]["front"]["neck_base_y"] += 7
    spec["character_art"]["lead"] = _save(tmp_path / "reference.json", ref)
    _save(tmp_path / "bad.json", spec)
    with pytest.raises(ValueError, match="Lispect rejected.*front.neck"):
        board.freeze(tmp_path / "bad.json")
    assert not (tmp_path / "bad.lock.json").exists()


@pytest.mark.parametrize("offset", [4, 5])
def test_master_neck_intervals_checked_before_modeling(tmp_path, offset):
    from astrally.production.art import check_file

    fixture(tmp_path)
    path = tmp_path / "master.json"
    data = json.loads(path.read_text())
    data["portrait"]["three_quarter"]["neck_base_y"] += offset
    _save(path, data)
    if offset == 4:
        assert check_file(path)["lispect"]["status"] == "proved"
    else:
        with pytest.raises(ValueError, match="incompatible master neck"):
            check_file(path)


def test_reused_source_through_render_recipe(tmp_path):
    from astrally.production import fit

    recipe(tmp_path)
    state = board.checked(tmp_path / "board.lock.json")
    shot = tmp_path / "shot.json"
    _save(
        shot,
        dict(
            version="astrally.render/1",
            backend="blender",
            reference=_pin(tmp_path / "a-front.png"),
            direction="test",
            origin="test",
            source=dict(kind="blend", scene=_pin(tmp_path / "source-art.blend")),
            width=256,
            height=256,
            fps=24,
            pivot=[0, 0, 0],
            yaw=[0],
        ),
    )
    with pytest.raises(ValueError, match="Lispect rejected self-reference"):
        fit._report(state, tmp_path, shot)


def test_projection_reused_as_front_art_is_rejected(tmp_path):
    from astrally.production.art import check_file

    fixture(tmp_path)
    master = json.loads((tmp_path / "master.json").read_text())
    sheet = json.loads((tmp_path / "sheet.json").read_text())
    master["candidates"]["a"]["front"] = sheet["views"]["front"]["image"]
    sheet["master"] = _save(tmp_path / "master.json", master)
    _save(tmp_path / "sheet.json", sheet)
    with pytest.raises(ValueError, match="distinct visible"):
        check_file(tmp_path / "sheet.json")


@pytest.mark.parametrize("defect", ["missing", "raised", "partial"])
def test_new_anime_lock_needs_neutral_mouth(tmp_path, defect):
    fixture(tmp_path)
    spec = json.loads((tmp_path / "board.json").read_text())
    ref = json.loads((tmp_path / "reference.json").read_text())
    if defect == "missing":
        master = json.loads((tmp_path / "master.json").read_text())
        for item in (master, ref):
            for angle in ("front", "three_quarter"):
                del item["portrait"][angle]["mouth"]
        ref["master"] = _save(tmp_path / "previous.json", master)
    elif defect == "partial":
        del ref["portrait"]["three_quarter"]["mouth"]
    else:
        ref["portrait"]["three_quarter"]["mouth"][2][1] -= 6
    spec["character_art"]["lead"] = _save(tmp_path / "proposal.json", ref)
    _save(tmp_path / "new.json", spec)
    with pytest.raises(ValueError, match="mouth"):
        board.freeze(tmp_path / "new.json")
    assert not (tmp_path / "new.lock.json").exists()
