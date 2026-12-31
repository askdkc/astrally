"""Portrait worker boundary and frozen acceptance checks."""

import pytest

from astrally.production import _portrait_edit, blender_gateway, face_replay, supervision


def test_pose_boundaries():
    edit = dict(
        mesh="Helix r", view="right", center=[0, 0, 1], sigma=[0.02] * 3, delta=[0.001, 0, 0]
    )
    _portrait_edit.validate([edit])
    for bad in (
        dict(view="unknown"),
        dict(delta=[float("nan")] * 3),
        dict(delta=[1] * 3),
        dict(sigma=[0] * 3),
        dict(code="foo"),
        dict(center=[0]),
    ):
        with pytest.raises(ValueError):
            _portrait_edit.validate([{**edit, **bad}])


def test_no_global_face_pin(tmp_path, monkeypatch):
    p = tmp_path / "registration.json"
    p.write_text("{}")
    monkeypatch.delenv("ASTRALLY_FACE_PINS", raising=False)
    assert face_replay._gateway_registration.get() is None
    with pytest.raises(ValueError, match="Missing verifier pin"):
        face_replay._registration(p)


def test_each_direction_and_part_is_required():
    limits = blender_gateway.thresholds()["portrait"]
    for k in blender_gateway.ANGLES:
        for part in blender_gateway.PARTS:
            for metric in ("rgb", "f1"):
                assert limits[f"{k}.{part}.{metric}"] == 980000
    assert limits["lashes"] == 980000
    assert limits["pixel_match"] == 1000000
    with pytest.raises(ValueError, match="Incomplete Blender checks"):
        supervision.Plan(
            version="astrally.gateway/1",
            task="check",
            producer="team",
            references={},
            review_key="0" * 64,
            programs={},
            profile="general",
            blender={"x": "1" * 64},
            views={"front": dict(reference="a.png", minimum=980000)},
            stages={"portrait": limits},
        )


def test_rejected_measurement_is_proved_without_promotion():
    scores = blender_gateway.thresholds()["portrait"]
    scores["right.xr.f1"] = 979999
    program, result = blender_gateway.prove(scores)
    assert "(< 979999 980000)" in program
    assert result["status"] == "proved" and result["theorems"] == len(scores)


@pytest.mark.parametrize("white", [False, True])
def test_native_measurements_and_overlays(tmp_path, white):
    import numpy as np
    from PIL import Image

    from astrally.production import face_edges

    folder = tmp_path / "replay"
    folder.mkdir()
    report = dict(provenance_verified=True, passed=False, views={})
    for k in blender_gateway.ANGLES:
        ref = np.zeros((56, 56, 4), dtype=np.uint8)
        ref[5:46, 10:40] = (30, 25, 54, 255)
        candidate = ref.copy()
        if white:
            ref[ref[:, :, 3] == 0] = 255
        mask = np.zeros((56, 56), dtype=np.uint16)
        mask[5:46, 10:40] = 1 << face_edges.PARTS.index("hair")
        if k == "right":
            candidate[30:40, 12:35, :3] = 190
        else:
            candidate[5, 10, 0] = 31
        for name, data in (
            ("capture", candidate),
            ("reference", ref),
            ("parts", mask),
            ("reference-parts", mask),
        ):
            Image.fromarray(data).save(folder / f"{k}-{name}.png")
        report["views"][k] = dict.fromkeys(blender_gateway.PARTS)
        report["views"][k]["hair"] = {"f1": 1.0}
    scores = blender_gateway.metrics(tmp_path, report, {}, white=white)
    if white:
        from astrally.movie.project import read_json

        assert read_json(tmp_path / "front/final.json")["different_pixels"] == 1
        assert read_json(tmp_path / "right/final.json")["different_pixels"] == 230
    assert scores["right.hair.rgb"] < 980000
    assert scores["front.hair.rgb"] >= 980000
    assert scores["right.lower_hair.f1"] == 1000000
    assert scores["pixel_match"] == scores["face_replay"] == 0
    assert all((tmp_path / k / "overlay-50.png").is_file() for k in blender_gateway.ANGLES)
    assert (tmp_path / "overlay.png").is_file()


def test_blender_edit_preserves_topology(tmp_path):
    import os
    import subprocess

    from astrally.blender_bridge.runner import resolve_blender

    if os.getenv("RUN_BLENDER") != "1":
        pytest.skip("Requires a desktop session")
    scene = tmp_path / "fixture.blend"
    script = tmp_path / "fixture.py"
    script.write_text("""
import bpy, sys
path=sys.argv[-1]
if sys.argv[-2]=='create':
    mesh=bpy.data.objects['Cube'].data
    mesh.attributes.new('turn_right','FLOAT_VECTOR','POINT')
    mesh.attributes.new('turn_front','FLOAT_VECTOR','POINT')
    bpy.ops.wm.save_as_mainfile(filepath=path)
else:
    bpy.ops.wm.open_mainfile(filepath=path,use_scripts=False)
    mesh=bpy.data.objects['Cube'].data
    assert len(mesh.vertices)==8 and len(mesh.polygons)==6
    assert all(v.vector.length==0 for v in mesh.attributes['turn_front'].data)
    assert abs(max(v.vector.x for v in mesh.attributes['turn_right'].data)-.002)<1e-6
""")

    def run(stage):
        subprocess.run(
            [
                resolve_blender(),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "-P",
                str(script),
                "--",
                stage,
                str(scene),
            ],
            check=True,
            cwd=tmp_path,
        )

    run("create")
    _portrait_edit.apply(
        scene,
        [dict(mesh="Cube", view="right", center=[1, 1, 1], sigma=[0.5] * 3, delta=[0.002, 0, 0])],
    )
    run("verify")


def test_white_comparison_preserves_transparent_source(tmp_path):
    from PIL import Image

    source = tmp_path / "raw.png"
    composite = tmp_path / "white.png"
    image = Image.new("RGBA", (3, 1))
    image.putdata([(23, 34, 90, 0), (40, 80, 102, 128), (9, 18, 24, 255)])
    image.save(source)
    raw = source.read_bytes()
    values = blender_gateway.composite_white(source, composite)
    assert source.read_bytes() == raw
    assert values.tolist() == [[[255, 255, 255, 255], [147, 167, 178, 255], [9, 18, 24, 255]]]
    with pytest.raises(FileExistsError):
        blender_gateway.composite_white(source, composite)


def test_pose_loader_rejects_ambiguous_data(tmp_path):
    from astrally.production.automatic import load_pose

    p = tmp_path / "pose.json"
    p.write_text('[{"mesh":"lid","channel":"turn","view":"left","offsets":[[3,0,0,0.002]]}]')
    assert load_pose(p)[0]["offsets"][0][0] == 3
    p.write_text('[{"view":"left","view":"right"}]')
    with pytest.raises(ValueError, match="Repeated pose"):
        load_pose(p)


def test_exposure_keys_and_midpoint(tmp_path):
    from PIL import Image, ImageDraw

    views = {}
    for i, k in enumerate(blender_gateway.ANGLES):
        img = Image.new("RGB", (160, 160), "white")
        draw = ImageDraw.Draw(img)
        for start in (10, 28):
            draw.rectangle((20, start, 39 + i * 2, start + 6), fill=(231, 157, 60))
        img.save(tmp_path / f"{k}.png")
        views[k] = tmp_path / f"{k}.png"
    record = blender_gateway.exposure_plan(views)
    assert record["measured"][0] == [20, 20]
    assert record["target_yaw_upper_lower"][2] == [22.5, 21, 21]
    assert record["target_yaw_upper_lower"][30] == [337.5, 27, 27]


def test_attachment_and_far_drop_cannot_be_averaged():
    from PIL import Image, ImageDraw

    ref = Image.new("RGB", (400, 400), "white")
    draw = ImageDraw.Draw(ref)
    draw.ellipse((85, 183, 101, 216), fill=(235, 153, 32))
    candidate = ref.copy()
    draw.ellipse((284, 185, 300, 217), fill=(235, 153, 32))
    assert blender_gateway.compare_drops(ref, ref)["score"] == 1000000
    assert blender_gateway.compare_drops(ref, candidate)["score"] == 0
    limits = blender_gateway.thresholds([12, 27])["portrait"]
    assert all(limits[k + ".earring.f1"] == 980000 for k in blender_gateway.ANGLES)
    assert limits["earring_binding"] == 1000000
