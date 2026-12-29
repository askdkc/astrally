"""Offline field guide invariants and public entry points."""

import json
import re
import shutil
import subprocess
import sys

import pytest

from astrally import creation
from astrally.docs import field_guide as guide
from astrally.docs import game_oss
from astrally.scripts.cel_law import verify_program

COUNTS = [15, 24, 16, 19, 14, 25, 12, 10, 26, 6, 20, 6, 12, 23]


def test_repository_inventory():
    names = [repo for _, repos in guide.GROUPS.values() for repo in repos]
    assert [len(repos) for _, repos in guide.GROUPS.values()] == COUNTS
    assert len(names) == len(set(x.casefold() for x in names)) == 228
    assert all(re.fullmatch(r"[\w.-]+/[\w.-]+", repo) for repo in names)
    assert len(guide.TASKS) == 42
    assert not guide.TASKS.keys() & guide.GROUPS.keys()
    for key, (group, check) in guide.TASKS.items():
        assert group in guide.GROUPS
        assert guide.lookup(key)["tasks"] == {key: dict(group=group, check=check)}
    assert guide.lookup("接地")["tasks"]["foot"]["group"] == "characters"
    assert guide.lookup("not-a-guide-repo")["repositories"] == {}
    assert guide.lookup("ＣＡＤ")["repositories"]["FreeCAD/FreeCAD"]["group"] == "cad"


def test_creation_routes():
    assert guide.BY_KIND.keys() == creation.REVIEWS.keys()
    for kind in creation.REVIEWS:
        result = guide.plan([kind])
        assert result["suggestions"] and result["status"] == "reference_only"
        assert set(result["common"]) <= guide.TASKS.keys()
    recipe = creation.Creation(
        version="astrally.creation/1", parts={"link": {"kind": "mechanical"}}
    )
    steps = creation.plan(recipe)["field_guide"]["suggestions"]
    assert "roundtrip" in steps and "foot" not in steps


def test_cli():
    for args in ([], ["Three.JS"], ["blind"], ["game-oss"]):
        raw = subprocess.check_output(
            [
                sys.executable,
                "-m",
                "astrally.cli",
                "--json",
                "docs",
                "astra",
                "--field-guide",
                *args,
            ]
        )
        assert json.loads(raw) == guide.lookup(args[0] if args else "")


@pytest.mark.skipif(
    not (shutil.which("lispect") and shutil.which("z3")), reason="Lispect and Z3 required"
)
def test_inventory_proof():
    counts = [len(repos) for _, repos in guide.GROUPS.values()]
    unique = len({r.casefold() for _, repos in guide.GROUPS.values() for r in repos})
    total = "0"
    for size in counts:
        total = f"(+ {total} {size})"
    game = guide.lookup("game-oss")["repositories"]
    shared = set(game) & {r for _, repos in guide.GROUPS.values() for r in repos}
    program = f"""(defthm guide-counts ((n i64))
    (requires (= n {total}))
    (and (= n 228) (= n {unique}) (= {len(counts)} 14) (= {len(guide.TASKS)} 42)
         (= {len(game)} 32) (= {len(shared)} 4)
         (= (- (+ n {len(game)}) {len(shared)}) 256)))
"""
    assert verify_program(program, 1, subject="guide counts")["status"] == "proved"


def test_game_oss_search_and_routes():
    inventory = guide.lookup("game-oss")
    assert inventory["source"] == game_oss.SOURCE
    rows = inventory["repositories"]
    assert len(rows) == len({o.name for o in game_oss.OPTIONS}) == 32
    assert len({key.casefold() for key in rows}) == 32
    assert len(game_oss.GROUPS) == 8
    counts = [len(guide.lookup("game-" + key)["repositories"]) for key in game_oss.GROUPS]
    assert counts == [4, 3, 5, 5, 4, 3, 4, 4]
    for repo, row in rows.items():
        assert row["url"] == "https://github.com/" + repo
        assert row["use"] and row["skip"] and row["check"]
        assert repo in guide.lookup(row["name"])["repositories"]
    for key, branches in inventory["routes"].items():
        expected = {name for branch in branches.values() for name in branch}
        selected = guide.lookup(key)["repositories"]
        assert {r["name"] for r in selected.values()} == expected
    assert "donmccurdy/glTF-Transform" in guide.lookup("ＧＬＢが重い")["repositories"]
    assert "Mesh2Motion/mesh2motion-app" in guide.lookup("棒立ち")["repositories"]
    overlap = guide.lookup("unirig")["repositories"]
    assert list(overlap) == ["VAST-AI-Research/UniRig"]
    assert overlap["VAST-AI-Research/UniRig"]["game_oss"]["source"] == game_oss.SOURCE


def test_game_oss_protects_mechanical_parts():
    parts = guide.plan(creation.REVIEWS)["game_oss"]["parts"]
    assert "CurioMesh" in parts["nature"]["candidates"]
    for kind in ("mechanical", "vehicle"):
        assert "CurioMesh" not in parts[kind]["candidates"]
        assert "穴径" in parts[kind]["check"]
    names = {item.name for item in game_oss.OPTIONS}
    assert all(set(row["candidates"]) <= names for row in parts.values())
