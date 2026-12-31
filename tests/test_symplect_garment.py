"""Run against the real offline CPU bridge and Lispect, including negative replays."""

import asyncio
import json
import shutil
import subprocess
from copy import deepcopy

import pytest

from astrally import garment
from astrally.mcp import create_server
from astrally.scripts.cel_law import tool_path


@pytest.fixture(scope="module", autouse=True)
def build_native():
    cargo = shutil.which("cargo", path=tool_path())
    if (
        not cargo
        or not shutil.which("lispect", path=tool_path())
        or not shutil.which("z3", path=tool_path())
    ):
        pytest.skip("needs Cargo, Lispect and Z3")
    subprocess.run(
        [
            cargo,
            "build",
            "--release",
            "--locked",
            "--offline",
            "--manifest-path",
            garment.CRATE / "Cargo.toml",
        ],
        cwd=garment.UPSTREAM,
        check=True,
    )


def panel(name, y):
    v = [[0, y, 0], [1, y, 0], [0, y, -1], [1, y, -1]]
    return dict(
        name=name,
        triangles=[[0, 1, 2], [1, 3, 2]],
        samples=[v, deepcopy(v)],
        pins=[0, 1],
        fabric=dict(thickness=0.001),
    )


def shot():
    return dict(version="astrally.garment/1", first=11, fps=60, layers=[panel("outer", 0)])


def body(y):
    v = [[0.2, y, -0.2], [0.5, y, -0.2], [0.2, y + 0.1, -0.2], [0.2, y, -0.5]]
    return dict(
        name="body",
        triangles=[[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]],
        samples=[v, deepcopy(v)],
    )


def save(root, d):
    p = root / "shot.json"
    p.write_bytes(garment.encode(d))
    return p


@pytest.mark.parametrize("case", ["grid", "irregular", "body", "layers", "self_contact"])
def test_routes(tmp_path, case):
    d = shot()
    m = d["layers"][0]
    if case == "irregular":
        for v in m["samples"]:
            v[-1][0] = 0.9
    if case == "body":
        d["body"] = body(1)
        for v in d["body"]["samples"][1]:
            v[1] -= 0.01
    if case == "layers":
        d["layers"].append(panel("lining", 0.2))
    if case == "self_contact":
        m["self_contact"] = True
    for v in m["samples"][1]:
        v[0] += 0.0001
    out = tmp_path / "take"
    source = save(tmp_path, d)
    report = garment.run(source, out)
    assert report["solver"] == ("Cloth" if case == "grid" else "LayeredClothWorld")
    assert report["technical_pass"] and report["art_review"] == "pending"
    assert report["lispect"]["status"] == "proved"
    assert report["last_good"] == 12
    with pytest.raises(FileExistsError):
        garment.run(source, out)


@pytest.mark.parametrize("case", ["body", "body-sweep", "layers", "self", "pin", "stretch"])
def test_rejected_samples_keep_previous(tmp_path, case):
    d = shot()
    m = d["layers"][0]
    if case.startswith("body"):
        d["body"] = body(-0.5)
        d["body"]["samples"][1] = body(0.1 if case == "body-sweep" else -0.05)["samples"][0]
    if case == "layers":
        other = panel("lining", -0.2)
        other["samples"][1] = panel("lining", 0.3)["samples"][0]
        d["layers"].append(other)
    if case == "self":
        m["triangles"] += [[4, 5, 6], [5, 7, 6]]
        for i, y in enumerate([-0.2, 0.3]):
            m["samples"][i] += panel("flap", y)["samples"][i]
    if case == "pin":
        m["targets"] = [deepcopy(v[:2]) for v in m["samples"]]
        m["targets"][1][0][0] = 0.01
    if case == "stretch":
        m["samples"][1][3][0] = 1.25
    for layer in d["layers"]:
        layer.setdefault("targets", [deepcopy(v[:2]) for v in layer["samples"]])
    out = tmp_path / "rejected"
    source = save(tmp_path, d)
    result = garment.run(source, out, audit=True)
    assert not result["technical_pass"] and result["failed_frame"] == 12
    assert json.loads((out / "last-good.json").read_bytes())["frame"] == 11
    bad = json.loads((out / "cache.json").read_bytes())[1][-1]
    if case == "body":
        assert bad["hits"][0]
    if case in ("body-sweep", "layers", "self"):
        assert not any(bad["hits"]) and bad["swept"][["body-sweep", "layers", "self"].index(case)]
    if case == "pin":
        assert bad["pin"] > 0.009
    if case == "stretch":
        assert bad["strain"] > 0.2
    with pytest.raises(ValueError, match="replay failed"):
        garment.verify(source, out, audit=True)


@pytest.mark.parametrize("field", ["frame", "xyz", "pin", "source"])
def test_no_substitution(tmp_path, field):
    d = shot()
    p = save(tmp_path, d)
    out = tmp_path / "cache"
    garment.run(p, out)
    cache = out / "cache.json"
    data = json.loads(cache.read_bytes())
    if field == "source":
        d["layers"][0]["name"] = "other"
        save(tmp_path, d)
    elif field == "xyz":
        data[1][-1]["xyz"][0][2][1] += 0.0001
    else:
        data[1][-1][field] += 1
    cache.write_bytes(garment.encode(data))
    with pytest.raises(ValueError, match="Lispect"):
        garment.verify(p, out)


def test_scoped_mcp(tmp_path, gateway_mode):
    async def exercise():
        server = create_server(tmp_path)
        name = "astrally_symplect3d_garment"
        assert (name in {t.name for t in await server.list_tools()}) is not gateway_mode
        args = dict(source="shot.json", out="cache")
        if gateway_mode:
            with pytest.raises(ValueError, match="gateway"):
                await server.call_tool(name, args)
            return
        save(tmp_path, shot())
        for action in ("simulate", "verify"):
            result = await server.call_tool(name, dict(args, action=action))
            assert json.loads(result[0].text)["lispect"]["status"] == "proved"

    asyncio.run(exercise())


def test_audit_subframe_and_recovery(tmp_path):
    d = shot()
    m = d["layers"][0]
    d["samples_per_frame"] = 2
    m["samples"].append(deepcopy(m["samples"][0]))
    with pytest.raises(ValueError, match="independent pin targets"):
        garment.run(save(tmp_path, d), tmp_path / "missing", audit=True)
    m["targets"] = [deepcopy(v[:2]) for v in m["samples"]]
    m["targets"][1][1][2] = 0.002
    result = garment.run(save(tmp_path, d), tmp_path / "take", audit=True)
    assert result["checked"] == 3 and result["failed_frame"] == 11.5
    assert result["last_good"] == 11 and not result["technical_pass"]


def test_report_tamper(tmp_path):
    p = save(tmp_path, shot())
    out = tmp_path / "take"
    report = garment.run(p, out)
    report["art_review"] = "accepted"
    (out / "report.json").write_bytes(garment.encode(report))
    with pytest.raises(ValueError, match="report differs"):
        garment.verify(p, out)


def test_invalid_body_and_pin(tmp_path):
    d = shot()
    d["layers"][0]["pins"] = [4]
    with pytest.raises(ValueError, match="pin IDs"):
        garment.run(save(tmp_path, d), tmp_path / "bad")
    d = shot()
    d["body"] = body(1)
    d["body"]["triangles"].pop()
    result = garment.run(save(tmp_path, d), tmp_path / "open")
    assert not result["technical_pass"] and "closed" in result["error"]
    assert not (tmp_path / "open" / "last-good.json").exists()


@pytest.mark.blender
def test_blender_garment_roundtrip(tmp_path):
    """Preserve binding and playback on a fresh rigged copy, including subframes."""
    blender = shutil.which("blender")
    if not blender:
        pytest.skip("needs Blender")
    root = garment.CRATE.parents[1]
    base = root / "examples/symplect3d/scarf.py"
    bridge = root / "src/astrally/costume/symplect_blender.py"
    work = tmp_path / "scarf"
    source = work / "scarf.blend"

    def background(scene, script, *args):
        subprocess.run(
            [
                blender,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                *scene,
                "--python-exit-code",
                "1",
                "-P",
                script,
                "--",
                *args,
            ],
            check=True,
            timeout=90,
        )

    background([], base, work)
    original = garment.digest(source.read_bytes())
    config = work / "scarf-config.json"
    short = json.loads(config.read_bytes())
    short["last"] = 3
    config.write_bytes(garment.encode(short))
    shot_file = work / "shot.json"
    background([source], bridge, "export", config, shot_file)
    out = work / "new"
    report = garment.run(shot_file, out)
    assert report["technical_pass"] and report["checked"] == 9
    background([source], bridge, "apply", shot_file, out, work / "review")
    receipt = json.loads((work / "review/reopened.json").read_bytes())
    assert receipt["cache_sha256"] == report["cache_sha256"]
    assert receipt["max_error_m"] <= 1e-6
    assert original == garment.digest(source.read_bytes())
