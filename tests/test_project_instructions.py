"""Use the real production initializer in disposable projects, including test sessions."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from astrally.docs.production import agent_context
from astrally.project_instructions import BLOCK, USAGE, ensure_project

ROOT = Path(__file__).resolve().parents[1]


def run(root, *args):
    return subprocess.run(
        [sys.executable, "-I", "-m", "astrally.cli", *args],
        cwd=root,
        text=True,
        capture_output=True,
        timeout=20,
    )


def test_readme_and_runtime_use_the_same_instructions():
    readme = (ROOT / "README.md").read_text()
    assert f"```\n{BLOCK}\n```" in readme
    context = agent_context()
    assert context["instructions"].count(BLOCK) == 1
    assert context["usage"] == (ROOT / USAGE).read_text()


def test_preserve_existing_project_and_parallel_starts(tmp_path):
    agents = tmp_path / "AGENTS.md"
    original = "# 作品\r\nKeep local rules".encode()
    agents.write_bytes(original)
    (tmp_path / USAGE).write_text("Director's copy")
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(ensure_project, [tmp_path] * 12))
    assert agents.read_bytes().startswith(original + b"\r\n\r\n")
    assert agents.read_text().count(BLOCK) == 1
    assert (tmp_path / USAGE).read_text() == "Director's copy"
    before = agents.stat().st_mtime_ns
    ensure_project(tmp_path)
    assert agents.stat().st_mtime_ns == before


@pytest.mark.parametrize("name", ["AGENTS.md", USAGE])
def test_never_follow_links(tmp_path, name):
    other = tmp_path / "unrelated"
    other.write_text("protected")
    (tmp_path / name).symlink_to(other)
    with pytest.raises(ValueError, match="unlinked"):
        ensure_project(tmp_path)
    assert other.read_text() == "protected"


@pytest.mark.usefixtures("standalone_install")
def test_command_and_handoff_initialize_real_test_projects(tmp_path):
    for args in (["version"], ["--help"], ["agent", "preflight", "--task", "What is this?"]):
        run(tmp_path, *args)
    assert not list(tmp_path.iterdir())
    script = (
        "import pathlib; assert all(pathlib.Path(p).is_file() "
        "for p in ('AGENTS.md','ASTRALLY-AI-USAGE.md'))"
    )
    result = run(
        tmp_path, "agent", "run", "--task", "Create a prop", "--", sys.executable, "-c", script
    )
    assert result.returncode == 0, result.stderr
    assert BLOCK in (tmp_path / "AGENTS.md").read_text()
    project = tmp_path / "assembly"
    project.mkdir()
    (project / "parts.json").write_text(
        json.dumps({"version": "astrally.creation/1", "parts": {"lamp": {"kind": "prop"}}})
    )
    result = run(project, "--json", "create-3d", "parts.json", "--plan")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["model_guard"]["status"] == "pending"
    assert (project / "AGENTS.md").read_text().strip() == BLOCK
    assert (project / USAGE).read_bytes() == (ROOT / USAGE).read_bytes()
