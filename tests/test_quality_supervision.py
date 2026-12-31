import asyncio
import json
from types import SimpleNamespace

import pytest
from test_agent_workflow import RUN, SOURCES, STATUS, options, prepare_candidate, save, setup

from astrally import creation, workflow_mcp
from astrally.movie.project import read_json, sha256
from astrally.production.workflow import Job


def test_unsigned_name_cannot_authorize_texture(tmp_path, monkeypatch):
    from astrally.face import head_fit, workflow

    monkeypatch.setattr(
        head_fit, "load_pack", lambda *_: (SimpleNamespace(humanoit="portrait"), {})
    )
    monkeypatch.setattr(head_fit, "conflicts", lambda *_: {"conflicts": []})
    monkeypatch.setattr(workflow, "preflight", lambda *_: pytest.fail("self-attestation accepted"))
    lock = save(tmp_path / "lock.json", {})
    source = tmp_path / "portrait.blend"
    source.write_bytes(b"clay")
    guard = save(tmp_path / "guard.json", {})
    pins = dict(source_sha256=sha256(source), reference_lock=sha256(lock))
    save(
        tmp_path / "report.json",
        dict(**pins, shape_passed=True, blockers=["review"], guard_sha256=sha256(guard)),
    )
    save(
        tmp_path / "visual-review.json",
        dict(
            **pins,
            reviewer="Someone Else",
            checks=dict.fromkeys(
                ["identity", "hair_attachment", "ear_contact", "profile", "orbit", "whole"], "pass"
            ),
        ),
    )
    with pytest.raises(ValueError, match="independent"):
        head_fit.before_texture(tmp_path, lock, sha256(lock), tmp_path / "next")


@pytest.mark.usefixtures("standalone_install")
def test_interrupted_workflow_resumes_exact_request(tmp_path, monkeypatch):
    from mcp.server.fastmcp.exceptions import ToolError

    setup(tmp_path)
    calls = []

    def assemble(spec, root, target, *args, **kwargs):
        calls.append(target)
        assert (root / spec.parts["block"].source).read_text() == SOURCES["block.sculta"]
        if len(calls) == 1:
            target.write_bytes(b"interrupted")
            raise TimeoutError("interrupted")
        target.write_bytes(b"reopened")
        return dict(model_guard=dict(status="proved", source_sha256=sha256(target)))

    monkeypatch.setattr(creation, "assemble", assemble)

    async def exercise():
        server = workflow_mcp.create_server(Job(options(tmp_path)))
        token = await prepare_candidate(server, sculta=SOURCES)
        with pytest.raises(ToolError, match="interrupted"):
            await server.call_tool(RUN, {"candidate_sha256": token})
        server = workflow_mcp.create_server(Job(options(tmp_path)))
        status = json.loads((await server.call_tool(STATUS, {}))[0].text)
        assert status["next"] == "astrally_context" and status["resuming"]
        await prepare_candidate(server, sculta=SOURCES)
        await server.call_tool(RUN, {"candidate_sha256": token})
        assert read_json(tmp_path / "take/workflow.json")["visual_review"] == "pending"
        assert any(p.read_bytes() == b"interrupted" for p in tmp_path.rglob("stage.blend"))
        assert len(calls) == 2

    asyncio.run(exercise())


def test_no_project_selected_production_verifier(tmp_path, monkeypatch):
    from astrally.production import gate_proof

    program = tmp_path / "fake"
    program.write_text('#!/bin/sh\necho \'{"ok":true,"theorems":1,"obligations":2}\'\n')
    program.chmod(0o700)
    monkeypatch.setenv("LISPECT", str(program))
    with pytest.raises(ValueError):
        gate_proof.verify("(defthm rejected ((n i64)) (requires (= n 1)) (= n 2))", 1)


def test_all_cards_have_full_supervision_and_face_order():
    from astrally.production import supervision as q

    for key in q.catalog():
        assert q.route(key)[key]["check"] and q.route(key)[key]["repair"]
    stages = q.head_stages()
    assert list(stages) == [
        "base",
        "skull",
        "hair",
        "assembly",
        "whole",
        "detail",
        "texture",
        "appearance",
    ]
    assert len([k for k in stages["detail"] if k.endswith(".iou")]) == 94
    assert stages["detail"]["side_l.ear_l.iou"] == 950000
    assert stages["whole"]["back.head"] == 900000
    assert stages["appearance"]["appearance.front.nose.ssim"] == 950000
    assert len([k for k in stages["appearance"] if k.startswith("orbit.")]) == 24


@pytest.mark.usefixtures("standalone_install")
def test_supervised_repair_and_blind_redesign(tmp_path):
    from astrally.production import supervision as q

    contract, programs = fixture(tmp_path)
    root = tmp_path / "history"

    def run(n):
        return q.run(contract, sha256(contract), root, programs, n)

    first = run(2)
    assert first["status"] == "pending" and first["next"] == "compare"
    assert first["misses"] == {"profile": 1}
    assert first["best"] == "r000000"
    assert first["lost"] == ["front"]
    result = run(2)
    assert result["next"] == "independent_redesign" and result["misses"]["profile"] == 3
    final = run(3)
    assert final["status"] == "candidate" and not final["certified"] and not final["art_approved"]
    assert final["best"] == "r000004"
    assert final["lispect"]["status"] == "proved"
    assert run(1) == final
    (root / final["best"] / "work/model").write_text("changed")
    with pytest.raises(ValueError, match="Changed"):
        run(1)


def fixture(root):
    import sys

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    art = root / "original"
    art.write_bytes(b"reference")
    scripts = {
        "maker": """
i = d["trial"]
# Only the second stage has an approved repair base.
if d["stage"] == "light":
    assert Path("base/model").read_text() == "0"
else:
    assert not Path("base").exists()
Path("work/model").write_text(str(i))
""",
        "designer": """
assert "base" not in d and "trial" not in d and "diagnosis" not in d
assert not Path("base").exists()
Path("work/model").write_text("new")
""",
        "inspector": """
model = Path("work/model").read_text()
a,b = {"0": (99,30), "1": (80,99), "2": (99,50), "3": (99,70),
       "5": (99,75), "new": (99,99), "6": (99,80)}[model]
print(json.dumps(dict(evidence=d["evidence"], measurements={"front":a,"profile":b},
                      diagnosis="Profile edge falls inside the fixed mask")))
""",
        "reviewer": """
assert "diagnosis" not in d and "trial" not in d and "agent_context" not in d
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import hashlib
review = dict(review_id=d["review_id"],reviewer="External",
   checks=dict.fromkeys(d["payload"]["checks"],"pass"),
   observations=dict.fromkeys(d["payload"]["checks"],"Checked both edges against the reference"))
key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex("PRIVATE"))
digest = hashlib.sha256(json.dumps(review,sort_keys=True,separators=(",",":")).encode()).hexdigest()
review["signature"] = key.sign(("astrally.visual/1 "+digest).encode()).hex()
print(json.dumps(review))
""",
    }
    scripts["reviewer"] = scripts["reviewer"].replace("PRIVATE", key.private_bytes_raw().hex())
    programs = {}
    for name, code in scripts.items():
        p = root / name
        p.write_text(
            f"#!{sys.executable}\nimport json,sys\n"
            "from pathlib import Path\nd=json.load(sys.stdin)\n" + code
        )
        p.chmod(0o700)
        programs[name] = p
    plan = save(
        root / "job.json",
        dict(
            version="astrally.supervise/1",
            task="Create a lighting test block.",
            producer="Maker",
            profile="general",
            review_key=key.public_key().public_bytes_raw().hex(),
            references={"original": sha256(art)},
            stages={"shape": {"front": 95, "profile": 95}},
            programs={k: sha256(v) for k, v in programs.items()},
        ),
    )
    return plan, programs


def test_registered_project_guards_cli_and_mcp(tmp_path, monkeypatch, gateway_mode):
    import sys

    from astrally import cli, mcp
    from astrally.production import host_policy, transitions

    project = tmp_path / "protected"
    project.mkdir()
    plan, _ = fixture(project)
    out = tmp_path / "protected-history"
    reg = dict(
        root=str(project),
        plan=str(plan),
        pin=sha256(plan),
        out=str(out),
        workflow_sha256=transitions.POLICY_SHA256,
    )
    monkeypatch.setattr(host_policy, "REGISTRY", save(tmp_path / "registry", dict(projects=[reg])))
    host_policy.enforce([project], job=(plan, sha256(plan), out, transitions.POLICY_SHA256))
    with pytest.raises(ValueError, match="Host-supervised"):
        host_policy.enforce([project], job=(plan, "0" * 64, out, transitions.POLICY_SHA256))
    if gateway_mode:
        server = mcp.create_server(tmp_path)
        tools = {t.name for t in asyncio.run(server.list_tools())}
        assert "astrally_gateway" in tools and "astrally_check" not in tools
        with pytest.raises(ValueError, match="Host-supervised"):
            asyncio.run(server.call_tool("astrally_check", {"files": ["plan.json"]}))
    else:
        with pytest.raises(ValueError, match="Host-supervised"):
            mcp.create_server(tmp_path)
    monkeypatch.chdir(project)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "astrally",
            "agent",
            "run",
            "--task",
            "Create a prop",
            "--",
            sys.executable,
            "-c",
            "raise SystemExit(4)",
        ],
    )
    assert cli.main() == 2


def test_lisp_is_executed_and_bound_to_installed_source(tmp_path, monkeypatch):
    from astrally.production import transitions as t

    assert t.next_tool("astrally_context", True, {"panel"}) == "astrally_face_inventory"
    assert t.next_tool("astrally_workflow_artwork", False, {"panel"}) == "astrally_workflow_artwork"
    with pytest.raises(ValueError, match="blocked"):
        t.next_tool("astrally_workflow_prepare", False, {"panel"})
    assert t.evaluate("strategy", 1, 3, 1, 0)[0] == 5
    assert t.evaluate("finish", 7, 8, 0)[0] == 0
    assert t.evaluate("advance", 5, 6, 1, 0, 0, 0)[0] == 0
    path = tmp_path / "changed.lisp"
    path.write_text(t.POLICY.read_text().replace("(>= misses 3)", "(>= misses 4)"))
    monkeypatch.setattr(t, "POLICY", path)
    with pytest.raises(ValueError, match="changed workflow"):
        t.evaluate("strategy", 1, 3, 1, 0)


def test_primary_deformation_cannot_skip_whole_or_assembly():
    from astrally.face.head_guard import require_detail

    for blocker in ("assembly", "whole", "conflicts", "regression"):
        with pytest.raises(ValueError, match="before detail"):
            require_detail(dict(blockers=[blocker], lispect=dict(status="proved")))


def test_independent_channel_rechecks_every_capture(tmp_path, monkeypatch):
    from astrally.face.head_check import VIEWS
    from astrally.production import visual

    folder = tmp_path / "scene"
    for name in ("reopened", "layers"):
        (folder / name).mkdir(parents=True)
    for name in ["guard.json", "reopened/shape.json", "layers/layers.json", "layers/contact.json"]:
        save(folder / name, {})
    for v in VIEWS:
        for suffix in ("", "-ids"):
            (folder / "reopened" / f"{v}{suffix}.png").write_bytes(b"clay")
        for layer in ("head", "hair", "assembly"):
            (folder / "layers" / f"{v}-{layer}.png").write_bytes(b"layer")
    for i in range(24):
        (folder / "reopened" / f"orbit-{i:02}.png").write_bytes(b"frame")
    q = visual.head_request(folder, "scene", "art")
    save(folder / "review-request.json", q)
    monkeypatch.setattr(visual, "REVIEWS", tmp_path / "host")
    visual.REVIEWS.mkdir()
    receipt = dict(
        review_id=q["review_id"],
        reviewer="External",
        checks=dict.fromkeys(visual.HEAD, "pass"),
        observations=dict.fromkeys(visual.HEAD, "Examined all eight directions"),
    )
    save(folder / "visual-review.json", receipt)
    with pytest.raises(ValueError, match="independent"):
        visual.approved_head(folder, "scene", "art")
    save(visual.REVIEWS / (q["review_id"] + ".json"), receipt)
    assert visual.approved_head(folder, "scene", "art")["reviewer"] == "External"
    (folder / "reopened/orbit-23.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        visual.approved_head(folder, "scene", "art")


@pytest.mark.usefixtures("standalone_install")
def test_interruption_and_forged_visual_evidence(tmp_path, monkeypatch):
    from astrally.production import supervision as q

    contract, programs = fixture(tmp_path)
    root = tmp_path / "history"
    original = q.invoke
    calls = []

    def invoke(program, folder, packet):
        calls.append(program.name)
        if calls == ["maker", "inspector"]:
            raise TimeoutError("incomplete inspection")
        if program.name == "inspector":
            return json.dumps(
                dict(
                    evidence=packet["evidence"],
                    measurements=dict(front=99, profile=99),
                    diagnosis="Measured both views.",
                )
            )
        return original(program, folder, packet)

    monkeypatch.setattr(q, "invoke", invoke)
    with pytest.raises(TimeoutError):
        q.run(contract, sha256(contract), root, programs, 1)
    assert q.run(contract, sha256(contract), root, programs, 1)["status"] == "candidate"
    assert calls == ["maker", "inspector", "inspector", "reviewer"]
    record = root / "r000000/result.json"
    data = read_json(record)
    data["review"]["reviewer"] = "Another"
    save(record, data)
    with pytest.raises(ValueError, match="signature"):
        q.run(contract, sha256(contract), root, programs, 1)


def test_head_limits_and_full_lispect_check():
    from astrally.production import supervision as q

    fixed = q.head_stages()
    plan = SimpleNamespace(stages=fixed, profile="head")
    thresholds = q.limits(q.policy(plan), 7)
    assert q.prove(8, 7, thresholds, thresholds, [], True)[0]
    failed = dict(thresholds)
    failed["side_l.ear_l.iou"] -= 1
    assert not q.prove(8, 7, thresholds, failed, [], True)[0]
    del failed["side_l.ear_l.iou"]
    with pytest.raises(ValueError, match="Missing"):
        q.prove(8, 7, thresholds, failed, [], True)
    fixed["detail"]["side_l.ear_l.iou"] -= 1
    with pytest.raises(ValueError, match="relax"):
        q.policy(plan)
    del fixed["whole"]
    with pytest.raises(ValueError, match="reorder"):
        q.policy(plan)


@pytest.mark.usefixtures("standalone_install")
def test_cumulative_inspection_blocks_stage_regression(tmp_path, monkeypatch):
    from astrally.production import supervision as q

    path, programs = fixture(tmp_path)
    root = tmp_path / "history"
    plan = read_json(path)
    plan["stages"]["light"] = {"rim": 90}
    save(path, plan)
    pin = sha256(path)
    original = q.invoke

    def invoke(program, folder, packet):
        if program.name == "inspector":
            shape = packet["stage"] == "shape"
            metrics = dict(front=99, profile=98) if shape else dict(front=94, profile=99, rim=96)
            assert set(packet["thresholds"]) == set(metrics)
            return json.dumps(
                dict(
                    evidence=packet["evidence"],
                    measurements=metrics,
                    diagnosis="Measure the outline again after relighting.",
                )
            )
        return original(program, folder, packet)

    monkeypatch.setattr(q, "invoke", invoke)
    result = q.run(path, pin, root, programs, 2)
    assert result["stage"] == 1 and result["status"] == "pending"
    assert result["lost"] == ["front"] and result["best"] == "r000000"
    assert not read_json(root / "r000001/result.json")["review"]
    (tmp_path / "original").write_text("replacement")
    with pytest.raises(ValueError, match="Changed"):
        q.run(path, pin, root, programs, 2)
