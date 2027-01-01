import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image
from production_fixture import authorize, fixture
from test_cel_overlay_guard import artwork
from test_finish_cel_guard import recipe

from astrally import agent
from astrally.finish.cel_plan import verify_plan
from astrally.movie.project import read_json
from astrally.production import gates
from astrally.production.cel_evidence import audit_edit, inventory
from astrally.scripts import cel_law


def valid():
    return dict(cel_law.measurements(), frames=4, expected_pairs=3, checked_pairs=3, copies=2)


@pytest.mark.parametrize(
    "change",
    [
        dict(unknown=1),
        dict(warps=1),
        dict(drifting=1),
        dict(frames=3),
        dict(checked_pairs=2),
        dict(copies=4),
        dict(unknown=True),
        dict(warps=2**63),
        dict(unknown="0) true"),
    ],
)
def test_real_solver_rejects_bad_or_incomplete_evidence(change):
    with pytest.raises(ValueError, match="Lispect|Invalid cel"):
        cel_law.prove_cels(dict(valid(), **change), 4)


def test_proof_is_independent_of_project_tool_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("LISPECT", str(tmp_path / "fake"))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert cel_law.prove_cels(valid(), 4)["obligations"] == 8
    monkeypatch.setattr(cel_law, "LAW", cel_law.LAW.replace("(= relative 0)", "true"))
    with pytest.raises(ValueError, match="no-drifting-copy"):
        cel_law.prove_cels(valid(), 4)
    monkeypatch.setattr(cel_law, "tool_path", lambda: str(tmp_path))
    with pytest.raises(ValueError, match="Lispect and Z3"):
        cel_law.prove_cels(valid(), 4)


def test_guard_never_treats_partial_proof_as_success(monkeypatch):
    mock = SimpleNamespace(returncode=0, stdout='{"ok":true,"theorems":4,"obligations":7}')
    monkeypatch.setattr(cel_law.lispect, "compiler", lambda **kw: "/usr/bin/lispect")
    monkeypatch.setattr(cel_law.subprocess, "run", lambda *a, **kw: mock)
    with pytest.raises(ValueError, match="Incomplete"):
        cel_law.prove_cels(valid(), 4)


def test_native_proof_checks_closed_domain_without_z3(tmp_path, monkeypatch):
    if not cel_law.lispect.native_binary():
        pytest.skip("requires bundled native Lispect")
    program = "(defthm square ((n i64)) (requires (= n -3)) (= (* n n) 9))"
    expected = cel_law.verify_program(program, 1)
    monkeypatch.setattr(cel_law, "tool_path", lambda: str(tmp_path))
    assert cel_law.verify_program(program, 1) == expected
    with pytest.raises(ValueError, match="square is false"):
        cel_law.verify_program(program.replace(") 9)", ") 8)"), 1)
    for unsupported in (
        program.replace("(= n -3)", "(> n -3)"),
        program.replace("(* n n)", "(/ n n)"),
        program + "\n" + program,
    ):
        with pytest.raises(ValueError, match="Lispect and Z3"):
            cel_law.verify_program(unsupported, 2 if unsupported.count("defthm") == 2 else 1)


def test_standrig_blocks_coexposed_mask_before_blender():
    files = {}
    parts = []
    for key, pixels in zip(("a", "b"), artwork(), strict=True):
        buf = io.BytesIO()
        Image.fromarray(pixels).save(buf, format="PNG")
        files[key] = buf.getvalue()
        parts.append(dict(id=key, image=key, bounds=[0, 0, 64, 32], keys=[[1, 0, 0, True]]))
    plan = dict(parts=parts, frames=7, size=[64, 32])
    parts[1]["keys"].extend([[2, 4, 0, False], [5, 0, 0, True]])
    assert verify_plan(plan, files)["theorems"] == 4
    parts[1]["keys"][2][1] = 2
    with pytest.raises(ValueError, match="Masked duplicate.*frame 5"):
        verify_plan(plan, files)


def test_signed_cel_contract_rejects_downgrade_and_arbitrary_launch(tmp_path, monkeypatch, capsys):
    keys = fixture(tmp_path, monkeypatch, cels=True)
    plan, _ = gates.contract(tmp_path)
    assert plan.requires_cels
    authorize(tmp_path, 1, keys)
    args = SimpleNamespace(
        action="run",
        operation="auto",
        task=plan.request,
        target=None,
        prior_task=None,
        program=["never-execute"],
        production=tmp_path,
    )
    assert agent.dispatch(args) == 2
    assert "cannot launch arbitrary" in capsys.readouterr().err
    path = tmp_path / "production.json"
    path.write_text(json.dumps(dict(read_json(path), workflow="non-cel")))
    with pytest.raises(ValueError, match="intent"):
        gates.check(tmp_path, 1)


def test_removed_workflow_and_renamed_sequence_cannot_be_admitted(tmp_path):
    with pytest.raises(ValueError, match="reviewed cel"):
        inventory({})
    data = recipe()
    data.pop("workflow")
    data["clips"][0].pop("cel_scene")
    data["clips"][0]["nodes"][0]["source"] = "new/{frame}.png"
    path = tmp_path / "edit.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="japanimation-cel"):
        audit_edit(None, dict(recipe=path), set())


def test_signed_production_requires_inventory_then_measured_motion(tmp_path, monkeypatch):
    from production_fixture import populate

    from astrally.finish.render import run

    keys = fixture(tmp_path, monkeypatch, cels=True)
    edit = tmp_path / "cut.json"
    unguarded = recipe()
    unguarded.pop("workflow")
    unguarded["clips"][0].pop("cel_scene")
    unguarded["clips"][0]["nodes"][0]["source"] = "ordinary/{frame}.png"
    edit.write_text(json.dumps(unguarded))
    populate(tmp_path, edit, edit, edit)
    for n in range(1, 8):
        authorize(tmp_path, n, keys)
    with pytest.raises(ValueError, match="reviewed cel"):
        gates.check(tmp_path, 8, prepare=True)
    for n, entries in [(8, {"cel.base": "shot.png"}), (9, {"recipe": "cut.json"})]:
        path = tmp_path / f"gates/{n:02}.json"
        record = read_json(path)
        record["files"].update(entries)
        path.write_text(json.dumps(record))
    authorize(tmp_path, 8, keys)
    with pytest.raises(ValueError, match="japanimation-cel"):
        gates.check(tmp_path, 9, prepare=True)
    with pytest.raises(ValueError, match="japanimation-cel"):
        run(edit, tmp_path / "proxy", proxy=True)
    assert not (tmp_path / "proxy").exists()
