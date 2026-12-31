"""Exercise the bootstrap and session launcher without installing system tools."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o755)


def test_standalone_and_local_setup(tmp_path):
    folder = tmp_path / "New project"
    folder.mkdir()
    installer = shutil.copy(ROOT / "setup.sh", folder)
    script(folder / "uname", "echo 'Darwin arm64'")
    script(
        folder / "git",
        """test "$1" = clone
test "$2" = https://github.com/askdkc/astrally.git
mkdir "$3"
mkdir "$3/tools"
cp setup.sh "$3/"
cp builder "$3/tools/setup-macos.sh"
""",
    )
    script(folder / "builder", 'echo "$0" "$@"')
    env = dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}")
    checkout = folder / "astrally"
    for path in (installer, checkout / "setup.sh"):
        output = subprocess.check_output(
            ["sh", path, "--skip-brew", "--extras"], cwd=folder, text=True, env=env
        )
        assert output.strip() == f"{checkout}/tools/setup-macos.sh --skip-brew --extras"


def test_session_uses_current_project_and_installed_python(tmp_path, gateway_mode):
    project = tmp_path / 'CG "作品"'
    project.mkdir()
    script(
        tmp_path / "codex",
        'pwd; printf "%s\\n" "$@"',
    )
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")
    result = subprocess.check_output(
        [sys.executable, "-I", "-m", "astrally.cli"], cwd=project, env=env, text=True
    ).splitlines()
    assert result[:2] == [str(project), "-c"]
    assert len(result) == 3
    config = result[2]
    assert config.startswith("mcp_servers.astrally={required=true,")
    command, args = config.split("command=", 1)[1].split(",args=", 1)
    # Python can normalize ".." on re-exec. Do not resolve symlinks here:
    # two virtual environments may share a binary but have different policies.
    assert os.path.normpath(json.loads(command)) == os.path.normpath(sys.executable)
    expected = ["global-stdio"] if gateway_mode else ["--root", str(project)]
    assert json.loads(args[:-1]) == ["-I", "-m", "astrally.cli", "mcp", *expected]
    for name in ("AGENTS.md", "ASTRALLY-AI-USAGE.md"):
        if gateway_mode:
            assert not (project / name).exists()
        else:
            assert (project / name).stat().st_size > 0

    for args in (["version"], ["--help"], ["mcp", "--help"]):
        output = subprocess.check_output(
            [sys.executable, "-I", "-m", "astrally.cli", *args], cwd=project, env=env, text=True
        )
        assert "mcp_servers.astrally" not in output
