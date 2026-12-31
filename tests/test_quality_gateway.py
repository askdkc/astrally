"""Exercise the registered gateway with real Lispect, signed reviews and image comparisons."""

import base64
import io
import json
import os
import sys

import pytest
from PIL import Image
from test_agent_workflow import save
from test_quality_supervision import fixture

from astrally import cli
from astrally.movie.project import read_json, sha256
from astrally.production import gateway, host_isolation, host_policy, initialization, supervision
from astrally.production.project_resources import registered_resources


def still(value):
    image = Image.new("RGB", (32, 32), (value, 70, 80))
    image.paste((10, 120, 200), (4, 4, 18, 22))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def job(tmp_path, monkeypatch, *, generated=False, live=False, veto=False):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/registry.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    plan, programs = fixture(root)
    data = read_json(plan)
    data.update(
        version=gateway.VERSION,
        references={},
        views={"front": {"reference": "art/front.png"}, "side": {"reference": "art/side.png"}},
    )
    originals = {"art/front.png": still(78), "art/side.png": still(150)}
    if not generated:
        (root / "art").mkdir()
        for name, pixels in originals.items():
            (root / name).write_bytes(base64.b64decode(pixels))
            data["references"][name] = sha256(root / name)
    for role, code in {
        "designer": f"""
assert d["stage"] == "quality_board"
import base64
Path("work/art").mkdir()
for name, pixels in {originals!r}.items():
    (Path("work") / name).write_bytes(base64.b64decode(pixels))
""",
        "maker": """
assert Path("references/art/side.png").exists() and len(d["views"]) == 2
Path("work/model").write_text(str(d["trial"]))
""",
        "inspector": f"""
if d["operation"] == "capture":
    assert not Path("references").exists()
    bad = Path("work/model").read_text() == "0"
    print(json.dumps(dict(evidence=d["evidence"], captures=dict(front={still(79)!r},
        side={still(10)!r} if bad else {still(151)!r}))))
else:
    assert set(d["thresholds"]) == {{"front", "profile"}}
    assert Path("captures/side").exists() and Path("references/art/side.png").exists()
    print(json.dumps(dict(evidence=d["evidence"], measurements=dict(front=99,profile=99),
        diagnosis="Reopened the saved model.")))
""",
    }.items():
        program = programs[role]
        program.write_text(
            f"#!{sys.executable}\nimport json,sys\n"
            "from pathlib import Path\nd=json.load(sys.stdin)\n" + code
        )
    if veto:
        reviewer = programs["reviewer"]
        reviewer.write_text(reviewer.read_text().replace('"pass"', '"revise"'))
    data["programs"] = {k: sha256(p) for k, p in programs.items()}
    save(plan, data)
    out = root / "history"
    pin = sha256(plan)
    initialization.initialize(root, plan, pin, out)
    calls = []
    if not live:

        def run(program, folder, packet, *, writable):
            assert writable == (program.name in {"maker", "designer"})
            if program.name == "reviewer":
                if packet["payload"]["kind"] == "quality_board":
                    assert (folder / "work/art/front.png").exists()
                else:
                    assert (folder / "captures/side").exists()
            calls.append(packet.get("operation", program.name))
            return supervision.invoke(program, folder, packet)

        monkeypatch.setattr(host_isolation, "isolated_run", run)
    return plan, pin, out, programs, calls


@pytest.mark.parametrize("generated", [False, True])
def test_gateway_cli_and_replay(tmp_path, monkeypatch, capsys, generated):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch, generated=generated)
    args = ["astrally", "agent", "gateway", str(plan), str(out), "--pin", pin, "--budget", "1"]
    for role, program in programs.items():
        args += ["--" + role, str(program)]
    monkeypatch.setattr(sys, "argv", args)
    assert cli.main() == 1
    first = json.loads(capsys.readouterr().out)
    assert first["misses"] == {"view.side": 0}
    assert first["scores"]["view.front"] >= 950000 > first["scores"]["view.side"]
    assert first["quality_board"]["origin"] == ("generated" if generated else "pinned")
    assert first["quality_board"]["lispect"]["status"] == "proved"
    assert calls == (["designer"] if generated else []) + [
        "reviewer",
        "maker",
        "capture",
        "measure",
    ]
    calls.clear()
    assert cli.main() == 0
    final = json.loads(capsys.readouterr().out)
    assert final["status"] == "candidate" and not final["art_approved"]
    assert final["quality_board"] == first["quality_board"]
    assert calls == ["maker", "capture", "measure", "reviewer"]
    calls.clear()
    assert supervision.run(plan, pin, out, programs, 1) == final
    assert not calls
    prefix = "history/board/work/" if generated else ""
    assert registered_resources(plan.parent)["pinned_references"] == [
        prefix + name for name in ("art/front.png", "art/side.png")
    ]
    (out / "r000001/captures/side").write_bytes(base64.b64decode(still(149)))
    with pytest.raises(ValueError, match="comparison"):
        supervision.run(plan, pin, out, programs, 1)
    with pytest.raises(ValueError, match="comparison"):
        registered_resources(plan.parent)


def test_missing_pinned_reference_never_triggers_generation(tmp_path, monkeypatch):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch)
    (plan.parent / "art/side.png").unlink()
    with pytest.raises(ValueError, match="Missing"):
        supervision.run(plan, pin, out, programs, 1)
    assert calls == []


def test_review_interrupt_then_changed_board(tmp_path, monkeypatch):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch, generated=True)
    original = host_isolation.isolated_run

    def interrupt(program, *args, **kwargs):
        if program.name == "reviewer":
            raise TimeoutError
        return original(program, *args, **kwargs)

    monkeypatch.setattr(host_isolation, "isolated_run", interrupt)
    with pytest.raises(TimeoutError):
        supervision.run(plan, pin, out, programs, 1)
    assert calls == ["designer"]
    monkeypatch.setattr(host_isolation, "isolated_run", original)
    supervision.run(plan, pin, out, programs, 1)
    assert calls == ["designer", "reviewer", "maker", "capture", "measure"]
    (out / "board/work/art/side.png").write_bytes(base64.b64decode(still(155)))
    with pytest.raises(ValueError, match="quality board"):
        supervision.run(plan, pin, out, programs, 1)
    assert calls.count("maker") == 1


@pytest.mark.parametrize("fault", ["missing", "override", "copy", "signature"])
def test_no_fabricated_pass(tmp_path, monkeypatch, fault):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch)
    original = host_isolation.isolated_run

    def tamper(program, folder, packet, **kwargs):
        raw = original(program, folder, packet, **kwargs)
        if program.name == "reviewer" and fault == "signature":
            return json.dumps(dict(json.loads(raw), signature="00"))
        if program.name != "inspector":
            return raw
        data = json.loads(raw)
        if packet["operation"] == "capture" and fault == "override":
            return raw
        if fault == "missing":
            del data["captures"]["side"]
        elif fault == "override":
            data["measurements"]["view.side"] = 1000000
        else:
            data["captures"]["side"] = still(150)
        return json.dumps(data)

    monkeypatch.setattr(host_isolation, "isolated_run", tamper)
    with pytest.raises(ValueError, match="captures|override|independent"):
        supervision.run(plan, pin, out, programs, 1)
    assert calls.count("reviewer") == 1 and not (out / "r000000").exists()
    if fault == "signature":
        assert "maker" not in calls


def test_cannot_downgrade_or_skip_gateway(tmp_path):
    plan, programs = fixture(tmp_path)
    out = tmp_path / "history"
    with pytest.raises(ValueError, match="gateway"):
        supervision.run(plan, sha256(plan), out, programs, 1, require_gateway=True)
    data = read_json(plan)
    data.update(version=gateway.VERSION, views={"front": {"reference": "original"}})
    save(plan, data)
    with pytest.raises(ValueError, match="Register"):
        supervision.run(plan, sha256(plan), out, programs, 1)
    data["views"]["front"]["minimum"] = 949999
    with pytest.raises(ValueError, match="950000"):
        supervision.Plan.model_validate(data)
    assert not out.exists()


@pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("RUN_ASTRALLY_ISOLATION") != "1",
    reason="requires sandbox-exec outside the test sandbox",
)
def test_live_isolated_gateway(tmp_path, monkeypatch):
    plan, pin, out, programs, _ = job(tmp_path, monkeypatch, generated=True, live=True)
    result = supervision.run(plan, pin, out, programs, 2, require_gateway=True)
    assert result["status"] == "candidate" and result["accepted_base"] == "r000001"


def test_signed_board_veto_blocks_maker_and_duplicate(tmp_path, monkeypatch):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch, generated=True, veto=True)
    with pytest.raises(ValueError, match="rejected"):
        supervision.run(plan, pin, out, programs, 1)
    assert calls == ["designer", "reviewer"]
    assert len(list(out.glob("rejected-board-*/rejected.json"))) == 1
    with pytest.raises(ValueError, match="resubmit"):
        supervision.run(plan, pin, out, programs, 1)
    assert calls == ["designer", "reviewer", "designer"]
    assert not (out / "board/lock.json").exists()


def test_lispect_failure_precedes_sample(tmp_path, monkeypatch):
    plan, pin, out, programs, calls = job(tmp_path, monkeypatch, generated=True)

    def reject(*args, **kwargs):
        raise ValueError("Missing Lispect")

    monkeypatch.setattr(gateway, "verify_program", reject)
    with pytest.raises(ValueError, match="Lispect"):
        supervision.run(plan, pin, out, programs, 1)
    assert not calls


def test_gateway_view_coverage_and_cumulative_thresholds(tmp_path):
    path, _ = fixture(tmp_path)
    data = read_json(path)
    data.update(
        version=gateway.VERSION,
        references={},
        views={
            "front": dict(reference="a.png"),
            "rear": dict(reference="b.png", stage="finish", minimum=995000),
        },
    )
    data["stages"]["finish"] = {"lights": 980000}
    stages = supervision.policy(supervision.Plan.model_validate(data))
    assert supervision.limits(stages, 0)["view.front"] == 950000
    assert "view.rear" not in supervision.limits(stages, 0)
    assert supervision.limits(stages, 1)["view.front"] == 950000
    assert supervision.limits(stages, 1)["view.rear"] == 995000
    data["references"] = {"a.png": "0" * 64}
    with pytest.raises(ValueError, match="exactly one"):
        supervision.policy(supervision.Plan.model_validate(data))


def test_reject_blank_or_repeated_targets(tmp_path):
    a = tmp_path / "front.png"
    b = tmp_path / "side.png"
    a.write_bytes(base64.b64decode(still(50)))
    Image.new("RGB", (32, 32)).save(b)
    with pytest.raises(ValueError, match="Blank"):
        gateway.validate_artwork(tmp_path, [a.name, b.name])
    b.write_bytes(a.read_bytes())
    with pytest.raises(ValueError, match="Repeated"):
        gateway.validate_artwork(tmp_path, [a.name, b.name])
