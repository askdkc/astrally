"""World-space constraints and independent, screen-space evidence for camera moves."""

import argparse
import math
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.direct import cli, part_motion, world
from astrally.finish import cli as finish_cli
from astrally.finish import crop
from astrally.finish.storage import write
from astrally.movie.project import read_json, sha256

EXAMPLE = Path(__file__).parents[1] / "examples/world/part-motion.json"


def arguments(*items):
    parser = argparse.ArgumentParser()
    cli.register(parser.add_subparsers())
    return parser.parse_args(list(map(str, ("direct", *items))))


def stage(root, recipe, name="take", *options):
    path = root / (name + ".json")
    write(path, recipe)
    result = world.command(arguments("world", path, root / name, *options))
    return read_json(Path(result["report"]))


def test_camera_and_performance_are_independent(tmp_path):
    recipe = read_json(EXAMPLE)
    fixed = dict(recipe["camera"], position=[-0.16, 0, 2.2], lens_mm=43)
    first = stage(tmp_path, dict(recipe, camera=fixed), "static", "--native", 60, "--guides")
    moving = stage(
        tmp_path, recipe, "move", "--native", 60, "--camera-only-from", tmp_path / "static"
    )
    audit = moving["part_motion"]
    assert audit["samples"] == 120 and audit["sample_hz"] == 120
    assert audit["pose_sha256"] == first["part_motion"]["pose_sha256"]
    assert audit["maxima"]["hold.sing.slide"]["value"] < 1e-12
    assert len(moving["frames"]) == 60 and moving["review"] == "pending"
    assert len(list((tmp_path / "static/guides").glob("*.png"))) == 60
    for old, new in zip(first["frames"], moving["frames"], strict=True):
        ref = old["part_motion"]
        now = new["part_motion"]
        assert ref["world_m"] == now["world_m"]
        assert ref["projected"] == now["acting_only"]
        assert ref["camera_only"] == first["frames"][0]["part_motion"]["projected"]
        assert ref["measurements"] == now["measurements"]
    a, b = [moving["frames"][i]["part_motion"] for i in (0, -1)]
    assert a["camera_only"] != b["camera_only"]
    assert a["acting_only"] != b["acting_only"]
    assert a["projected"] != b["projected"]

    # Moving nearer legitimately changes the apparent size in pixels.
    def width(row):
        return math.dist(row["projected"]["prop.base"][:2], row["projected"]["prop.grille"][:2])

    assert abs(width(a) - width(b)) > 5
    with pytest.raises(ValueError, match="pose clock"):
        stage(tmp_path, recipe, "rate", "--native", 30, "--camera-only-from", tmp_path / "static")
    recipe["nodes"]["head"]["yaw"][0]["value"] += 1
    with pytest.raises(ValueError, match="changed acting"):
        stage(
            tmp_path,
            recipe,
            "moved-head",
            "--native",
            60,
            "--camera-only-from",
            tmp_path / "static",
        )
    assert not (tmp_path / "moved-head").exists()


@pytest.mark.parametrize(
    "defect,message",
    [
        ("stretch", "arm.right.upper"),
        ("slide", "hold.sing.slide"),
        ("turn", "hold.sing.turn"),
        ("lip", "gap.voice"),
        ("accent", "protected root"),
        ("flat", "non-collinear"),
        ("wrong-owner", "one character"),
        ("detached", "hand root"),
    ],
)
def test_world_rejects_invalid_part_motion(tmp_path, defect, message):
    recipe = read_json(EXAMPLE)
    spec = recipe["part_motion"]
    nodes = recipe["nodes"]
    if defect == "stretch":
        nodes["elbow"]["position"][1] -= 0.02
    if defect == "slide":
        nodes["mic"]["position"][0] = [dict(frame=0, value=0.02), dict(frame=41, value=0.023)]
    if defect == "turn":
        nodes["mic"]["yaw"] = [dict(frame=0, value=0), dict(frame=47, value=2)]
    if defect == "lip":
        nodes["lip"]["position"][2] += 0.10
    if defect == "accent":
        recipe["characters"]["lead"]["accents"] = [
            dict(joint="wrist", start=3, endExclusive=5, offset_px=[3, 1], reason="drift")
        ]
    if defect == "flat":
        spec["parts"]["face"]["marks_m"]["nose"] = [0, 0.01, 0.047]
    if defect == "wrong-owner":
        recipe["characters"]["lead"]["joints"].remove("elbow")
    if defect == "detached":
        spec["parts"]["hand"]["root"] = "lip"
    with pytest.raises(ValueError, match=message):
        stage(tmp_path, recipe)
    assert not (tmp_path / "take").exists()


def test_between_frames_and_release(tmp_path):
    recipe = read_json(EXAMPLE)
    recipe["nodes"]["mic"]["position"][0] = [
        dict(frame=10, value=0.02, velocity=1.0),
        dict(frame=11, value=0.02, velocity=-1.0),
    ]
    # The source frame values agree exactly. Hermite interpolation slips at t=10.5.
    stage(tmp_path, recipe, "source")
    with pytest.raises(ValueError, match=r"hold.sing.slide at frame 21"):
        stage(tmp_path, recipe, "native", "--native", 60)
    recipe["part_motion"]["holds"]["sing"]["endExclusive"] = 10
    stage(tmp_path, recipe, "release", "--native", 60)


def test_existing_world_is_compatible_but_not_a_pass(tmp_path):
    recipe = read_json(EXAMPLE)
    del recipe["part_motion"]
    old = stage(tmp_path, recipe)
    assert "part_motion" not in old and "part_motion" not in old["recipe"]
    with pytest.raises(ValueError, match="Declare part_motion"):
        stage(tmp_path, recipe, "required", "--require-parts")


def test_measured_deformation_and_missing_evidence(tmp_path):
    recipe = read_json(EXAMPLE)
    report = stage(tmp_path, recipe)
    # Synthetic calibration captures. Deliberately shear just one landmark.
    art = tmp_path / "source.png"
    Image.new("RGB", (1280, 720)).save(art)
    samples = [
        dict(
            frame=r["frame"], points_px={k: q[:2] for k, q in r["part_motion"]["projected"].items()}
        )
        for r in report["frames"]
    ]
    data = dict(
        world_sha256=sha256(tmp_path / "take/report.json"),
        source=art.name,
        source_sha256=sha256(art),
        frames=samples,
    )

    def check(name):
        path = tmp_path / (name + ".json")
        write(path, data)
        return part_motion.check(
            arguments("check-projection", tmp_path / "take", path, tmp_path / name)
        )

    assert check("ok")["checked"] == 60 * 12
    samples[31]["points_px"]["prop.rim"][0] += 5
    fail = check("shear")
    assert fail["status"] == "flagged" and fail["violations"] == 1
    assert fail["worst"]["mark"] == "prop.rim" and fail["worst"]["frame"] == 31
    assert read_json(tmp_path / "shear/report.json")["failures"][0]["error_px"] == 5
    samples[31]["points_px"]["prop.rim"] = None
    assert check("occluded")["status"] == "pending"
    samples[31]["points_px"]["prop.rim"] = [-3, 30]
    assert check("outside")["status"] == "pending"
    del samples[31]["points_px"]["prop.rim"]
    with pytest.raises(ValueError, match="Missing or unknown"):
        check("missing")
    samples.pop()
    with pytest.raises(ValueError, match="every display"):
        check("truncated")
    art.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="evidence"):
        check("changed")


def cel_recipe(art):
    data = read_json(EXAMPLE)
    spec = data["part_motion"]
    # A planar held drawing in its own pixel frame. The XY origin is its wrist.
    data["nodes"]["wrist"]["yaw"] = 0.0
    data["nodes"]["shoulder"]["yaw"] = 0.0
    data["nodes"]["elbow"]["yaw"] = 0.0
    data["camera"].update(
        position=[0, 0, 2.2], lens_mm=[dict(frame=0, value=43), dict(frame=59, value=50)]
    )
    points = {}
    for key, offset in (("hand", [0, 0]), ("prop", [0.02, 0.055])):
        for mark, pos in spec["parts"][key]["marks_m"].items():
            pos[2] = 0
            points[key + "." + mark] = [
                50 + 1000 * (pos[0] + offset[0]),
                200 - 1000 * (pos[1] + offset[1]),
            ]
    spec["cels"] = {"grip": dict(source_sha256=sha256(art), points_px=points, max_error_px=0.01)}
    return data


def test_tilt_requires_another_view_instead_of_shear(tmp_path):
    art = tmp_path / "cel.png"
    Image.new("RGBA", (120, 224)).save(art)
    recipe = cel_recipe(art)
    recipe["nodes"]["wrist"]["yaw"] = [dict(frame=0, value=0), dict(frame=59, value=60)]
    recipe["part_motion"]["gaps"] = {}
    with pytest.raises(ValueError, match="cel.grip"):
        stage(tmp_path, recipe)
    assert not (tmp_path / "take").exists()


def test_source_locked_crop(tmp_path):
    if not shutil.which("lispect") or not shutil.which("z3"):
        pytest.skip("Lispect and Z3 required")
    cv = pytest.importorskip("cv2")
    art = tmp_path / "cel.png"
    image = np.zeros((224, 120, 4), np.uint8)
    image[30:180, 65:75] = 255
    Image.fromarray(image).save(art)
    report = stage(tmp_path, cel_recipe(art))
    parser = argparse.ArgumentParser()
    finish_cli.register(parser.add_subparsers())

    def render(name, frame):
        opts = parser.parse_args(
            [
                "finish",
                "crop",
                str(art),
                str(tmp_path / name),
                "--world",
                str(tmp_path / "take"),
                "--frame",
                str(frame),
                "--cel",
                "grip",
            ]
        )
        return crop.run(opts)

    for n in [0, 59]:
        record = render("frame" + str(n), n)
        m = np.array(record["source_to_output"])
        assert np.allclose(m[:, :2].T @ m[:, :2], np.eye(2) * np.linalg.det(m[:, :2]))
        target = report["frames"][n]["part_motion"]["projected"]["prop.grille"][:2]
        assert np.allclose(m @ [70, 15, 1], target)
        output = cv.imread(str(tmp_path / f"frame{n}/crop.png"), -1)
        assert output.shape == (720, 1280, 4)
        assert np.allclose(
            np.argwhere(output[:, :, 3] > 32767).mean(0)[::-1], m @ [69.5, 104.5, 1], atol=0.6
        )
    with pytest.raises(ValueError, match="outside"):
        render("out", 60)
    Image.new("RGBA", (120, 224)).save(art)
    with pytest.raises(ValueError, match="artwork"):
        render("wrong", 1)


def test_tracking_camera_control_can_lose_the_subject(tmp_path):
    recipe = read_json(EXAMPLE)
    for node in [recipe["nodes"]["chest"], recipe["camera"]]:
        z = node["position"][2]
        node["position"][2] = [dict(frame=0, value=z), dict(frame=59, value=z - 4)]
    recipe["camera"]["target"][2] = [dict(frame=0, value=0), dict(frame=59, value=-4)]
    report = stage(tmp_path, recipe)
    assert report["part_motion"]["unavailable_control_marks"]["camera_only"] > 0
    assert all(v[2] > 0 for v in report["frames"][-1]["part_motion"]["projected"].values())
    assert report["frames"][-1]["part_motion"]["camera_only"]["prop.rim"] is None


def test_lip_accent_cannot_change_a_protected_distance(tmp_path):
    recipe = read_json(EXAMPLE)
    recipe["characters"]["lead"]["accents"] = [
        dict(joint="lip", start=3, endExclusive=5, offset_px=[120, 0], reason="stress")
    ]
    with pytest.raises(ValueError, match="protected root"):
        stage(tmp_path, recipe)


def test_face_cannot_share_held_cel(tmp_path):
    art = tmp_path / "source.png"
    Image.new("RGBA", (120, 224)).save(art)
    recipe = cel_recipe(art)
    marks = recipe["part_motion"]["cels"]["grip"]["points_px"]
    marks.update({"face.nose": [33, 21], "face.left": [15, 10], "face.right": [50, 10]})
    with pytest.raises(ValueError, match="share a cel"):
        stage(tmp_path, recipe)


def test_production_plan_lists_camera_checks():
    from astrally.docs.japanimation import REFERENCES, plan, plan_template
    from astrally.docs.production import production_root

    folder = production_root() / REFERENCES
    for key in ("world-first", "sing", "give", "cel-cg"):
        assert "part-motion" in plan(folder, [key])["techniques"]
    assert "part_motion" in plan_template(folder, ["sing"])


def test_whole_plate_requires_locked_matte(tmp_path):
    pytest.importorskip("cv2")
    art = tmp_path / "art.png"
    Image.new("RGB", (120, 224), "white").save(art)
    recipe = cel_recipe(art)
    stage(tmp_path, recipe)
    parser = argparse.ArgumentParser()
    finish_cli.register(parser.add_subparsers())

    def invoke(stage_name, *opts):
        args = parser.parse_args(
            [
                "finish",
                "crop",
                str(art),
                str(tmp_path / "extracted"),
                "--world",
                str(tmp_path / stage_name),
                "--frame",
                "0",
                "--cel",
                "grip",
                *opts,
            ]
        )
        return crop.run(args)

    with pytest.raises(ValueError, match="Separate"):
        invoke("take")
    mask = tmp_path / "matte.png"
    Image.new("L", (120, 224)).save(mask)
    recipe["part_motion"]["cels"]["grip"]["matte_sha256"] = sha256(mask)
    stage(tmp_path, recipe, "locked")
    Image.new("L", (120, 224), 255).save(mask)
    with pytest.raises(ValueError, match="matte differs"):
        invoke("locked", "--mask", str(mask))


def test_shared_warp_fails_even_when_face_and_grip_origin_match(tmp_path):
    # Reproduce a deformation field leaking from a portrait to its handheld prop.
    recipe = read_json(EXAMPLE)
    report = stage(tmp_path, recipe)
    rows = []
    for row in report["frames"]:
        points = {k: q[:2] for k, q in row["part_motion"]["projected"].items()}
        if row["frame"] == 22:
            pivot = points["hand.base"][1]
            for name, xy in points.items():
                if name.startswith(("prop.", "hand.")):
                    xy[0] += 0.18 * (xy[1] - pivot)
        rows.append(dict(frame=row["frame"], points_px=points))
    source = tmp_path / "synthetic-tracking.json"
    write(source, {"frames": rows})
    path = tmp_path / "measurements.json"
    write(
        path,
        dict(
            source=source.name,
            source_sha256=sha256(source),
            world_sha256=sha256(tmp_path / "take/report.json"),
            frames=rows,
        ),
    )
    result = part_motion.check(
        arguments("check-projection", tmp_path / "take", path, tmp_path / "qa")
    )
    assert result["status"] == "flagged"
    fails = read_json(tmp_path / "qa/report.json")["failures"]
    assert {r["mark"].split(".")[0] for r in fails} == {"hand", "prop"}
    assert {r["frame"] for r in fails} == {22}
