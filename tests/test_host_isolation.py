"""Per-account host locks and a live macOS permission-boundary check."""

import json
import os
import sys

import pytest

from astrally.production import host_policy as host
from astrally.production.transitions import POLICY_SHA256


def install(tmp_path, monkeypatch):
    root = tmp_path / "production"
    root.mkdir()
    path = tmp_path / "host.json"
    config = dict(
        version="astrally.host/1",
        protected_roots=[str(root)],
        workflow_sha256=POLICY_SHA256,
        projects=[],
    )
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    monkeypatch.setattr(host, "USER_REGISTRY", path, raising=False)
    monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
    return root, path, config


def test_reserved_root_denies_even_when_there_are_no_jobs(tmp_path, monkeypatch):
    root, _, _ = install(tmp_path, monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "another-account"))
    host.enforce([tmp_path / "outside"])
    with pytest.raises(ValueError, match="Host-supervised"):
        host.enforce([root / "next" / "model.blend"])
    with pytest.raises(ValueError, match="Host-supervised"):
        host.enforce([tmp_path], server=True)
    with pytest.raises(ValueError, match="Host-supervised"):
        host.enforce([root], job=(root / "job.json", "a" * 64, root / "out", POLICY_SHA256))


def test_registration_must_match_whole_job(tmp_path, monkeypatch):
    root, path, config = install(tmp_path, monkeypatch)
    case = root / "prop"
    case.mkdir()
    item = dict(
        root=str(case),
        plan=str(case / "job.json"),
        out=str(case / "history"),
        pin="a" * 64,
        workflow_sha256=POLICY_SHA256,
    )
    config["projects"].append(item)
    path.write_text(json.dumps(config))
    job = case / "job.json", item["pin"], case / "history", POLICY_SHA256
    assert host.enforce([case / "job.json", case / "history"], job=job)
    for bad in [(case / "job.json", "0" * 64, *job[2:]), (*job[:2], case / "other", job[3])]:
        with pytest.raises(ValueError, match="Host-supervised"):
            host.enforce([case], job=bad)
    config["workflow_sha256"] = "0" * 64
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="policy"):
        host.enforce([case], job=job)


@pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("RUN_ASTRALLY_ISOLATION") != "1",
    reason="requires sandbox-exec outside the outer test sandbox",
)
def test_live_macos_worker_permissions(tmp_path):
    from astrally.production.host_isolation import isolated_run

    secret = tmp_path / "outside"
    secret.write_text("preserved")
    trial = tmp_path / "trial"
    trial.mkdir()
    work = trial / "work"
    work.mkdir()
    refs = trial / "references"
    refs.mkdir()
    (refs / "art").write_text("pinned")
    worker = tmp_path / "worker"
    worker.write_text(f"""#!{sys.executable}
from pathlib import Path
import json, subprocess, sys
p = json.load(sys.stdin)
assert Path("references/art").read_text() == "pinned"
for action in (
    lambda: Path(p["outside"]).read_bytes(),
    lambda: Path(p["outside"]).write_text("bad"),
    lambda: Path("references/art").write_text("bad"),
    lambda: subprocess.run(["/bin/sh", "-c", "true"], check=True),
):
    try:
        action()
    except PermissionError:
        continue
    raise RuntimeError("unrestricted worker")
if p["maker"]:
    Path("work/object").write_text("draft")
else:
    try:
        Path("work/object").write_text("new")
    except PermissionError:
        pass
    else:
        raise RuntimeError("inspector was able to change the candidate")
print("isolated")
""")
    worker.chmod(0o700)
    for writable in (True, False):
        request = dict(outside=str(secret), maker=writable)
        assert isolated_run(worker, trial, request, writable=writable).strip() == "isolated"
    assert secret.read_text() == "preserved"
    assert (refs / "art").read_text() == "pinned"
    assert (work / "object").read_text() == "draft"


def test_init_cli_binds_the_project_without_trusting_its_files(tmp_path, monkeypatch, capsys):
    from astrally.cli import main

    root = tmp_path / "art"
    root.mkdir()
    monkeypatch.chdir(root)
    config = tmp_path / "account" / "supervision.json"
    monkeypatch.setattr(host, "USER_REGISTRY", config)
    monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
    monkeypatch.setattr(sys, "argv", ["astrally", "init"])
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["protected"] and result["workflow_sha256"] == POLICY_SHA256
    assert (root / "AGENTS.md").is_file() and (root / "ASTRALLY-AI-USAGE.md").is_file()
    assert config.stat().st_mode & 0o777 == 0o600
    assert main() == 0
    assert len(json.loads(config.read_text())["protected_roots"]) == 1
    marker = root / ".astrally" / "guard.json"
    marker.write_text('{"protected":false}')
    assert main() == 2
    marker.unlink()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "astrally",
            "agent",
            "run",
            "--task",
            "Create a lamp",
            "--",
            sys.executable,
            "-c",
            "raise SystemExit(7)",
        ],
    )
    assert main() == 2
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="Host-supervised"):
        host.enforce([root / "other"])
    monkeypatch.setattr(sys, "argv", ["astrally", "init", str(root)])
    assert main() == 0
    assert marker.exists()
    config.rename(tmp_path / "saved.json")
    with pytest.raises(ValueError, match="Host-supervised"):
        host.enforce([root / "new"])


@pytest.mark.usefixtures("standalone_install")
def test_pinned_project_rejects_replacement_and_nested_init(tmp_path, monkeypatch):
    from test_quality_supervision import fixture

    from astrally.movie.project import sha256
    from astrally.production import initialization

    root = tmp_path / "source"
    root.mkdir()
    config = tmp_path / "config" / "supervision.json"
    monkeypatch.setattr(host, "USER_REGISTRY", config)
    monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
    plan, _ = fixture(root)
    initialization.initialize(root)
    initialization.initialize(root, plan, sha256(plan), root / "out")
    pinned = config.read_bytes()
    bad = plan.read_text().replace('"profile": 95', '"profile": 10')
    plan.write_text(bad)
    with pytest.raises(ValueError, match="pinned"):
        initialization.initialize(root, plan, sha256(plan), root / "out")
    sub = root / "sub"
    sub.mkdir()
    with pytest.raises(ValueError, match="overlap"):
        initialization.initialize(sub)
    assert config.read_bytes() == pinned


@pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("RUN_ASTRALLY_ISOLATION") != "1",
    reason="requires sandbox-exec outside the outer test sandbox",
)
def test_live_macos_registered_job(tmp_path, monkeypatch):
    from test_quality_gateway import job
    from test_quality_supervision import fixture

    from astrally.movie.project import sha256
    from astrally.production import initialization, supervision

    monkeypatch.setattr(supervision, "invoke", lambda *_: pytest.fail("unisolated worker"))
    # Use the actual host interpreter and its matching sandbox library paths.
    if host.gateway_required():
        plan, pin, out, programs, _ = job(tmp_path, monkeypatch, live=True)
        result = supervision.run(plan, pin, out, programs, 1)
        assert result["misses"] == {"view.side": 0}
        winner = "r000001"
    else:
        root = tmp_path / "art"
        root.mkdir()
        monkeypatch.setattr(host, "USER_REGISTRY", tmp_path / "config" / "supervision.json")
        monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
        plan, programs = fixture(root)
        out = root / "history"
        pin = sha256(plan)
        initialization.initialize(root, plan, pin, out)
        result = supervision.run(plan, pin, out, programs, 2)
        assert result["next"] == "compare"
        winner = "r000004"
    assert result["status"] == "pending"
    result = supervision.run(plan, pin, out, programs, 5)
    assert result["status"] == "candidate" and result["certified"] is False
    assert result["best"] == winner
    assert "sandbox" in json.loads((out / winner / "result.json").read_text())


def test_already_running_mcp_observes_new_guard(tmp_path, monkeypatch, gateway_mode):
    import asyncio

    from astrally.mcp import create_server
    from astrally.production.initialization import initialize

    root = tmp_path / "art"
    root.mkdir()
    monkeypatch.setattr(host, "USER_REGISTRY", tmp_path / "config" / "supervision.json")
    monkeypatch.setattr(host, "REGISTRY", tmp_path / "system.json")
    server = create_server(root)
    assert "astrally_face_inventory" in {t.name for t in asyncio.run(server.list_tools())}
    initialize(root)
    if gateway_mode:
        names = {t.name for t in asyncio.run(server.list_tools())}
        assert {"astrally_plan", "astrally_gateway"} <= names
        assert "astrally_face_inventory" not in names
        assert asyncio.run(server.call_tool("astrally_plan", {"brief": "Create a lamp"}))
    else:
        with pytest.raises(ValueError, match="Host-supervised"):
            asyncio.run(server.call_tool("astrally_plan", {"brief": "Create a lamp"}))
    with pytest.raises(ValueError, match="Host-supervised"):
        asyncio.run(server.call_tool("astrally_face_inventory", {}))
