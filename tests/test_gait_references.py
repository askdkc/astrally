import hashlib
import json
import subprocess
import sys
from pathlib import Path


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", "--json", "docs", "gait", *args],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_gait_catalog_delivers_all_five_primary_reference_clips():
    result = cli()
    assert result.returncode == 0, result.stderr
    catalog = json.loads(result.stdout)
    assert [entry["id"] for entry in catalog["clips"]] == [f"runway-s{i}" for i in range(1, 6)]
    assert catalog["kind"] == "frontal-2d-study-reconstruction"
    assert catalog["daily_walking"]["bundled_motion"] is False
    assert catalog["source"]["doi"] == "10.3390/s24123865"
    for entry in catalog["clips"]:
        result = cli(entry["id"])
        assert result.returncode == 0, result.stderr
        clip = json.loads(result.stdout)
        assert clip["id"] == entry["id"]
        assert clip["frames"] == 51
        assert hashlib.sha256(Path(clip["path"]).read_bytes()).hexdigest() == clip["sha256"]


def test_unknown_gait_is_not_interpreted_as_a_file_path():
    result = cli("../JAPANIMATION-WORKFLOW.md")
    assert result.returncode == 2
    assert not result.stdout
