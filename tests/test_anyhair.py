"""Exercise standalone conversion without requiring the optional native solver."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

from astrally import anyhair
from astrally.movie.project import sha256


def options(root, *args):
    parser = argparse.ArgumentParser()
    anyhair.register(parser.add_subparsers())
    hair = root / "hair shell.glb"
    hair.write_bytes(b"hair")
    return parser.parse_args(["anyhair", str(hair), "-o", str(root / "out"), *args])


def test_bundled_cli_uses_source_checkout(monkeypatch, tmp_path):
    upstream = tmp_path / "upstream"
    package = upstream / "anyhair"
    package.mkdir(parents=True)
    (package / "__main__.py").write_text("")
    monkeypatch.setattr(anyhair, "BUNDLED_ROOT", upstream)
    args = options(tmp_path, "--plan")
    called = {}

    def inspect(cmd, **kwargs):
        called.update(cmd=cmd, kwargs=kwargs)
        return subprocess.CompletedProcess(cmd, 0, '{"ok":true,"dry_run":true}')

    monkeypatch.setattr(subprocess, "run", inspect)
    assert anyhair.convert(args)["dry_run"]
    assert called["cmd"][:3] == [sys.executable, "-m", "anyhair"]
    assert called["kwargs"]["cwd"] == upstream


def test_read_only_plan(monkeypatch, tmp_path):
    scalp = tmp_path / "scalp.obj"
    scalp.write_bytes(b"scalp")
    args = options(tmp_path, "--plan", "--part", "Side locks", "--scalp", str(scalp))

    def inspect(cmd, **kwargs):
        assert "--dry-run" in cmd and "--part=Side locks" in cmd
        assert cmd[cmd.index("--scalp") + 1] == str(scalp.resolve())
        assert cmd[cmd.index("--backend") + 1] == "standalone"
        assert "--card-format" not in cmd
        return subprocess.CompletedProcess(cmd, 0, '{"ok":true,"dry_run":true}')

    monkeypatch.setattr(anyhair, "_cli", lambda: ["anyhair"])
    monkeypatch.setattr(subprocess, "run", inspect)
    assert anyhair.convert(args)["dry_run"]
    assert not args.out.exists()


@pytest.mark.parametrize("target", ["groom", "cards", "both"])
def test_verified_export_and_no_overwrite(monkeypatch, tmp_path, target):
    args = options(tmp_path, "--target", target)

    def solve(cmd, **kwargs):
        assert "--dry-run" not in cmd
        assert ("--groom-format" in cmd) == (target != "cards")
        assert ("--card-format" in cmd) == (target != "groom")
        out = Path(cmd[cmd.index("-o") + 1])
        artifacts = []
        for kind, fmt in anyhair.TARGETS[target].items():
            path = out / kind
            path.write_bytes(b"result")
            artifacts.append(
                dict(path=str(path), kind=kind, format=fmt, bytes=6, sha256=sha256(path))
            )
        data = dict(
            schema="anyhair.manifest.v1", anyhair="1.4.1", dry_run=False, artifacts=artifacts
        )
        (out / "manifest.json").write_text(json.dumps(data))
        return subprocess.CompletedProcess(cmd, 0, '{"ok":true,"dry_run":false,"input":{}}')

    monkeypatch.setattr(anyhair, "_cli", lambda: ["anyhair"])
    monkeypatch.setattr(subprocess, "run", solve)
    report = anyhair.convert(args)
    assert report["visual_review"] == "pending"
    assert report["input_sha256"]["hair"] == sha256(args.mesh)
    with pytest.raises(ValueError, match="new AnyHair output"):
        anyhair.convert(args)
    file = Path(report["artifacts"][0]["path"])
    file.write_bytes(b"broken")
    with pytest.raises(ValueError, match="mismatched"):
        anyhair._check_outputs(args.out.resolve(), target)


def test_missing_tool_and_solver_error(monkeypatch, tmp_path):
    args = options(tmp_path, "--plan")
    monkeypatch.setattr(anyhair, "BUNDLED_ROOT", tmp_path / "no-bundled-anyhair")
    monkeypatch.setattr(anyhair, "find_spec", lambda _: None)
    monkeypatch.setattr(anyhair.shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="docs prompts anyhair"):
        anyhair.convert(args)
    monkeypatch.setattr(anyhair.shutil, "which", lambda _: "/bin/anyhair")
    failure = subprocess.CompletedProcess([], 3, '{"ok":false,"error":"unknown mesh"}', "")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: failure)
    with pytest.raises(ValueError, match="unknown mesh"):
        anyhair.convert(args)
    assert not args.out.exists()
