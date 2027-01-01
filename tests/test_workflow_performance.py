"""Guard equivalence of the shared Lispect and workflow fast paths."""

import hashlib
import json
import shutil
from subprocess import CompletedProcess

import pytest

from astrally.direct.shot import Asset
from astrally.docs import astra, production
from astrally.production import supervision, transitions
from astrally.scripts import cel_law


def test_batch_coverage_and_partial_failure(monkeypatch):
    monkeypatch.setattr(cel_law.os, "cpu_count", lambda: 4)
    source = transitions.source()
    prefix = source.partition("(defthm ")[0]
    batches = []

    def run(argv, **kwargs):
        program = kwargs["input"]
        if argv[2] == "check":
            assert program == source
            return CompletedProcess(argv, 0, stdout='{"ok":true,"theorems":7}')
        assert argv[2] == "verify" and program.startswith(prefix)
        batches.append(program.removeprefix(prefix))
        count = program.count("(defthm ")
        obligations = 2 * count - int("no-partial-finish" in program)
        return CompletedProcess(
            argv, 0, stdout=json.dumps(dict(ok=True, theorems=count, obligations=obligations))
        )

    monkeypatch.setattr(cel_law.lispect, "compiler", lambda **kw: "/usr/bin/lispect")
    monkeypatch.setattr(cel_law.subprocess, "run", run)
    with pytest.raises(ValueError, match="Incomplete"):
        cel_law.verify_program(source, 7)
    assert len(batches) == 4
    assert prefix + "".join(sorted(batches, key=source.index)) == source


def test_duplicate_names_across_batches_fail():
    law = transitions.source().replace("no-partial-finish", "no-shortcut")
    with pytest.raises(ValueError, match="Lispect"):
        cel_law.verify_program(law, 7)


def test_repeated_transition_reuses_only_the_identical_proof(tmp_path, monkeypatch):
    path = cel_law.tool_path()
    if not shutil.which("z3", path=path) or not cel_law.lispect.compiler(trusted_path=path):
        pytest.skip("Requires Lispect and Z3")
    args = ("advance", 0, 1, 1, 0, 0, 1)
    policy = tmp_path / "workflow.lisp"
    policy.write_text(transitions.source())
    monkeypatch.setattr(transitions, "POLICY", policy)
    transitions._proved_transition.cache_clear()
    decision, proof = transitions.evaluate(*args)
    assert decision == 1 and proof["status"] == "proved"
    proof["status"] = "changed"
    assert transitions.evaluate(*args)[1]["status"] == "proved"
    assert transitions._proved_transition.cache_info().hits == 1
    with pytest.raises(ValueError, match="Lispect"):
        transitions.evaluate(*args, claims="false")
    assert transitions.evaluate("advance", 0, 1, 1, 0, 0, 0)[0] == 0
    policy.write_text(policy.read_text() + "\n")
    with pytest.raises(ValueError, match="changed workflow policy"):
        transitions.evaluate(*args)


def test_catalog_edit_and_mutation(tmp_path):
    path = tmp_path / "cards.md"
    path.write_text(
        "\n## test\n**One**\n\nCues · term\n\n**Use** a\n\n**Build** b\n\n"
        "**Check** c\n\n**Repair** d\n\n[source](https://example.com)"
    )
    astra.read_cards(path)["test"]["title"] = "unexpected"
    assert astra.read_cards(path)["test"]["title"] == "One"
    path.write_text(path.read_text().replace("One", "Two"))
    assert astra.read_cards(path)["test"]["title"] == "Two"


def test_revision_and_panel_recheck(tmp_path):
    root = tmp_path.resolve()
    folder = root / "nested"
    folder.mkdir()
    panel = folder / "panel"
    panel.write_bytes(b"art")
    digest = hashlib.sha256(b"art").hexdigest()
    asset = Asset(file="nested/panel", sha256=digest)
    assert asset.read_verified(root) == b"art"
    assert supervision.files(root) == {asset.file: digest}
    panel.write_bytes(b"new")
    with pytest.raises(ValueError, match="stale"):
        asset.read_verified(root)
    (root / "shared").hardlink_to(panel)
    with pytest.raises(ValueError, match="Shared"):
        supervision.files(root)
    (root / "shared").unlink()
    (root / "linked").symlink_to(folder)
    with pytest.raises(ValueError, match="Linked"):
        supervision.files(root)


@pytest.mark.parametrize("link", ["skills", "example", "SKILL.md"])
def test_linked_guide_rejected(tmp_path, monkeypatch, link):
    root = tmp_path.resolve()
    (root / "skills.txt").write_text("example\n")
    monkeypatch.setattr(production, "__file__", str(root / "production.py"))
    path = root / ".agents/skills/example/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("guide")
    assert production.skill_paths(root) == {"example": path}
    target = next(p for p in [path, *path.parents] if p.name == link)
    target.rename(root / "original")
    target.symlink_to(root / "original")
    with pytest.raises(FileNotFoundError):
        production.skill_paths(root)


@pytest.mark.parametrize("size", [0, 1, 262143, 262144, 262145, 8 * 1024 * 1024 + 1])
def test_file_hash_boundaries(tmp_path, size):
    from astrally.movie.project import sha256

    raw = (bytes(range(256)) * (size // 256 + 1))[:size]
    path = tmp_path / "asset"
    path.write_bytes(raw)
    assert sha256(path) == hashlib.sha256(raw).hexdigest()
