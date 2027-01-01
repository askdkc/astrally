"""Run against the real offline CPU bridge and Lispect, including negative replays."""

import asyncio
import json
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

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


def test_mio_pre_fix_contact():
    # Inner strips (columns 5–6, rows 3–9) of both original tails, frames 1–3.
    # mio-r3 solver/cache.json SHA-256
    # af989ec23f429c524c06b52bddce048c33bf6c0bbef80f969e2cae3b7a7a7b29
    fixture = Path(__file__).parent / "fixtures/mio-scarf-contact.json"
    _, report, rows, _ = garment.measure(fixture.read_bytes(), True)
    assert not report["technical_pass"] and report["failed_frame"] == 1
    assert rows[0]["minimum_m"][1] == pytest.approx(0.000255159, abs=1e-9)
    assert rows[0]["gap_m"][1] < 0 and not rows[0]["sample_ok"]
    assert rows[1]["minimum_m"][1] == pytest.approx(0.0007, abs=1e-9)
    assert rows[1]["frame"] == 1.25 and rows[1]["sample_ok"]
    assert rows[1]["sample_contact"] == "pass"
    assert not rows[1]["interval_ok"]  # starts in penetration
    assert rows[4]["sample_ok"] and rows[5]["sample_ok"]
    assert rows[5]["frame"] == 2.25 and not rows[5]["interval_ok"]
    assert not any(any(r["hits"] + r["swept"]) for r in rows)
    assert report["contact"]["thickness"] == [0, 22, 0]
    assert report["contact"]["thickness_swept"] == [0, 27, 0]


def triangles(a, b):
    d = shot()
    d["layers"] = [
        dict(
            name=name,
            triangles=[[0, 1, 2]],
            samples=samples,
            pins=[],
            fabric=dict(thickness=0.0005),
        )
        for name, samples in (("A", [a] * len(b)), ("B", b))
    ]
    return d


@pytest.mark.parametrize("height,valid", [(0.00025, False), (0.0005, True), (0.0006, True)])
def test_vertex_inside_face(height, valid):
    a = [[-1, -1, 0], [1, -1, 0], [0, 1, 0]]
    b = [[0, 0, height], [0.01, 0, 1], [0, 0.01, 1]]
    d = triangles(a, [b, b])
    _, report, rows, _ = garment.measure(garment.encode(d), True)
    assert report["technical_pass"] == valid
    assert rows[0]["minimum_m"][1] == pytest.approx(height)
    assert rows[0]["thickness"][1] == int(not valid)
    assert not any(rows[0]["hits"])


@pytest.mark.parametrize(
    "height,status", [(0.0003, "penetration"), (0.0006, "below_target"), (0.0008, "pass")]
)
def test_edge_interior_ccd_without_crossing(height, status, tmp_path):
    valid = status != "penetration"
    # At y=0 the moving edge has z=height+q**2. Only its interior
    # approaches the fixed edge, off the midpoint, near t=0.317.
    a = [[-1, 0, 0], [1, 0, 0], [0, 0, -1]]

    def edge(q):
        return [[0, q - 1, height + q], [0, q + 1, height - q], [0, q, height + 1]]

    d = triangles(a, [edge(-0.317), edge(0.683)])
    d["max_strain"] = 1
    out = tmp_path / "edge"
    report = garment.run(save(tmp_path, d), out, audit=True)
    rows = json.loads((out / "cache.json").read_bytes())[1]
    assert all(r["sample_contact"] == "pass" and r["sample_ok"] for r in rows)
    assert all(r["minimum_m"][1] > 0.0007 for r in rows)
    assert rows[1]["interval_contact"] == report["contact"]["status"] == status
    assert rows[1]["below_target_swept"][1] == int(status != "pass")
    if valid:
        assert report["playback_contact"] == report["contact"]
    assert not any(rows[1]["swept"])
    assert rows[1]["thickness_swept"][1] == int(not valid)
    assert report["technical_pass"] == valid
    _, _, rows, _ = garment.measure(garment.encode(triangles(a, [edge(0)])), True)
    assert rows[0]["minimum_m"][1] == pytest.approx(height)
    assert rows[0]["sample_contact"] == status
    assert rows[0]["thickness"][1] == int(not valid)


@pytest.mark.parametrize(
    "height,status", [(0.0003, "penetration"), (0.0006, "below_target"), (0.0008, "pass")]
)
def test_off_center_vertex_face_ccd(height, status):
    # A fast point passes over a very small triangle, staying above its plane.
    a = [[-0.001, -0.001, 0], [0.001, -0.001, 0], [0, 0.001, 0]]

    def tip(x):
        return [[x, 0, height], [x, 1, 1], [x, -1, 1]]

    d = triangles(a, [tip(-2.713), tip(7.287)])
    _, report, rows, _ = garment.measure(garment.encode(d), True)
    assert all(r["sample_contact"] == "pass" and r["sample_ok"] for r in rows)
    assert rows[1]["interval_contact"] == report["contact"]["status"] == status
    assert report["technical_pass"] == (status != "penetration")
    assert not any(rows[1]["swept"])
    assert (rows[1]["thickness_swept"][1] > 0) == (status == "penetration")
    assert (rows[1]["below_target_swept"][1] > 0) == (status != "pass")


def test_playback_rechecks_submicron_drift():
    a = [[-1, -1, 0], [1, -1, 0], [0, 1, 0]]
    b = [[0, 0, 0.0007], [0.01, 0, 1], [0, 0.01, 1]]
    s, report, rows, _ = garment.measure(garment.encode(triangles(a, [b, b])), True)
    assert report["contact"]["status"] == "pass"
    playback = [r["xyz"] for r in rows]
    playback[1][1][0][2] = 0.0005002
    contact = garment.protocol.replay(
        garment.ENGINE, report["settings"], *garment.mesh_data(s), playback
    )
    assert contact["status"] == "below_target"
    # 0.4 microns is inside Blender's coordinate tolerance but crosses the floor.
    playback[1][1][0][2] -= 0.0000004
    with pytest.raises(ValueError, match="playback failed"):
        garment.protocol.replay(garment.ENGINE, report["settings"], *garment.mesh_data(s), playback)


def test_grid_restarts_with_self_contact():
    d = shot()
    a = d["layers"][0]
    # Fold the two halves of a regular rest grid almost onto each other.
    a["rest"] = [[x, 0, -z] for z in range(3) for x in range(2)]
    a["triangles"] += [[2, 3, 4], [3, 5, 4]]
    for vertices in a["samples"]:
        vertices.extend([[0, 0.0004, 0], [1, 0.0004, 0]])
    s, report, rows, _ = garment.measure(garment.encode(d), False)
    assert s.columns() == 2 and report["solver"] == "LayeredClothWorld"
    assert report["technical_pass"] and rows[0]["minimum_m"][2] >= 0.001


def test_project_free_sheet_but_never_pins():
    d = shot()
    d["layers"].append(panel("lining", 0.00025))
    a, b = d["layers"]
    a["fabric"]["thickness"], b["fabric"]["thickness"] = 0.0003, 0.0007
    a["pins"], b["pins"] = list(range(4)), []
    _, report, rows, _ = garment.measure(garment.encode(d), False)
    assert report["technical_pass"]
    assert rows[0]["minimum_m"][1] == pytest.approx(0.0007, abs=1e-9)
    assert rows[0]["gap_m"][1] == pytest.approx(0.0002, abs=1e-9)
    assert all(r["xyz"][0] == a["samples"][0] and r["pin"] == 0 for r in rows)
    b["pins"] = list(range(4))
    _, report, rows, _ = garment.measure(garment.encode(d), False)
    assert not rows and not report["technical_pass"] and "thickness" in report["error"]
    # Even within max_pin_m the solver may not shorten a prescribed pin path.
    b["samples"] = [panel("lining", y)["samples"][0] for y in [0.0007, 0.00049]]
    _, report, rows, _ = garment.measure(garment.encode(d), False)
    assert len(rows) == 1 and not report["technical_pass"]


def test_first_sample_keeps_body_and_pins(tmp_path):
    d = shot()
    d["first"] = 0
    a = d["layers"][0]
    a["samples"] = a["samples"][:1]
    d["body"] = body(0.00025)
    d["body"]["samples"] = d["body"]["samples"][:1]
    d["clearance_m"] = 0.0001
    d["body_clearance_m"] = 0.0004
    _, report, rows, _ = garment.measure(garment.encode(d), False)
    assert report["technical_pass"] and len(rows) == 1
    first = rows[0]
    assert first["pin"] == 0 and first["xyz"][0][:2] == a["samples"][0][:2]
    assert first["minimum_m"][0] >= 0.0005
    assert first["minimum_m"][0] - first["gap_m"][0] == pytest.approx(0.0005)
    assert first["xyz"][0] != a["samples"][0]
    a["pins"] = list(range(4))
    result = garment.run(save(tmp_path, d), tmp_path / "fixed")
    assert not result["technical_pass"] and result["failed_frame"] == 0
    assert result["checked"] == 0 and "thickness" in result["error"]


def test_body_clearance_is_independent():
    d = shot()
    d["layers"][0]["pins"] = []
    d["body"] = body(0.0006)
    d["clearance_m"] = 0.00001
    for margin, status in [(0.0002, "below_target"), (0.00005, "pass")]:
        d["body_clearance_m"] = margin
        _, report, rows, _ = garment.measure(garment.encode(d), True)
        assert report["technical_pass"] and report["contact"]["status"] == status
        assert rows[0]["gap_m"][0] == pytest.approx(0.0001)
        assert rows[1]["interval_contact"] == status
    del d["body"]
    d["layers"].append(panel("lining", 0.0011))
    d["layers"][1]["pins"] = []
    d["body_clearance_m"] = 0.005
    _, report, rows, _ = garment.measure(garment.encode(d), True)
    assert report["contact"]["status"] == "pass"
    assert rows[0]["gap_m"][1] == pytest.approx(0.0001)


def test_first_pin_target_must_match_even_inside_tolerance():
    d = shot()
    a = d["layers"][0]
    a["targets"] = [deepcopy(v[:2]) for v in a["samples"]]
    a["targets"][0][0][0] += 0.000001
    _, report, rows, _ = garment.measure(garment.encode(d), False)
    assert not report["technical_pass"] and not rows and "initial placement" in report["error"]


def test_body_and_self_offsets():
    d = shot()
    a = d["layers"][0]
    a["pins"] = []
    d["body"] = body(0.0004)
    _, report, rows, _ = garment.measure(garment.encode(d), True)
    assert not report["technical_pass"] and rows[0]["thickness"][0]
    assert rows[0]["gap_m"][0] == pytest.approx(-0.0001)
    del d["body"]
    a["triangles"] += [[4, 5, 6], [5, 7, 6]]
    for sample in a["samples"]:
        sample.extend(panel("fold", 0.0009)["samples"][0])
    _, report, rows, _ = garment.measure(garment.encode(d), True)
    assert not report["technical_pass"] and rows[0]["thickness"][2]
    assert rows[0]["gap_m"][2] == pytest.approx(-0.0001)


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
    shot_file = work / "shot.json"
    background([source], bridge, "export", config, shot_file)
    out = work / "new"
    report = garment.run(shot_file, out)
    assert report["technical_pass"] and report["checked"] == 237
    contact = report["contact"]
    assert contact["intervals"] == 236
    assert not any(contact["thickness"] + contact["thickness_swept"])
    assert contact["minimum_m"][1] >= 0.0005
    rows = json.loads((out / "cache.json").read_bytes())[1]
    assert rows[0]["minimum_m"][1] == pytest.approx(0.0007, abs=1e-8)
    assert rows[0]["sample_contact"] == "pass"
    assert all(r["pin"] == 0 for r in rows)
    background([source], bridge, "apply", shot_file, out, work / "review")
    receipt = json.loads((work / "review/reopened.json").read_bytes())
    assert receipt["cache_sha256"] == report["cache_sha256"]
    assert receipt["max_error_m"] <= 1e-6
    assert receipt["playback_contact"] == report["playback_contact"] == contact
    assert contact["status"] == "below_target"
    assert original == garment.digest(source.read_bytes())
