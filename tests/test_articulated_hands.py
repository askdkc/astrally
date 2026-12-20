"""From a pinned study to a wrist-local JAPANIMATION guide."""

import argparse
import os
import shutil
from argparse import Namespace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.direct import cli, world
from astrally.finish.storage import write
from astrally.hand.cli import STUDIES, register, review
from astrally.hand.projection import edges, raster
from astrally.master.cli import BUNDLED, execute
from astrally.master.schema import Asset, Fit
from astrally.movie.project import fingerprint, read_json, sha256

ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples/body-masters"
NAME = "gym-fitness-hands"


def test_bundled_hands_pin():
    folder = BUNDLED[NAME]
    asset = Asset.model_validate(read_json(folder / "asset.json"))
    assert sha256(folder / "master.blend") == asset.source_sha256
    assert set(STUDIES.values()) <= set(asset.poses)
    recipe = Fit.model_validate(read_json(EXAMPLES / f"{NAME}.json"))
    assert recipe.master.pin == fingerprint(asset.document())
    recipe.validate_for(asset)
    assert BUNDLED["gym-fitness-ladies"] != folder


def test_stray_depth_sample_does_not_ink_a_smooth_palm():
    z = np.full((12, 20), 0.45)
    z[6, 10] += 0.0021
    z[6, 11] += 0.001
    z[7, 10] += 0.001
    assert np.asarray(edges(z, 3)).min() == 255
    z[:, 15:] += 0.003
    assert np.asarray(edges(z, 3))[:, 15].max() == 0


def test_reciprocal_depth_in_wide_camera():
    # At x=4.5 y=.5, barycentrics are 1/2,1/4,1/4. Linear z would put
    # the first triangle behind the flat second triangle.
    v = np.array([[4, 0, 1], [6, 0, 4], [4, 2, 4], [4, 0, 2], [6, 0, 2], [4, 2, 2]], float)
    depth, ids, _ = raster(v, np.arange(6).reshape(2, 3), [2, 7], (3, 8), perspective=True)
    assert depth[0, 4] == pytest.approx(1.6)
    assert ids[0, 4] == 2 and np.isnan(depth[0, 0])


def draw(tmp_path, report, name, *opts):
    parser = argparse.ArgumentParser()
    cli.register(parser.add_subparsers())
    args = parser.parse_args(
        [
            "direct",
            "world",
            str(tmp_path / "world.json"),
            str(tmp_path / name),
            "--guides",
            "--hand-guide",
            "wrist_r",
            "r",
            str(report),
            *opts,
        ]
    )
    return read_json(Path(world.command(args)["report"]))


def test_guides_move_in_world_and_reject_stale_evidence(tmp_path):
    scene = read_json(EXAMPLES / "hand-world.json")
    scene["endExclusive"] = 2
    scene["size"] = [280, 120]
    scene["nodes"]["wrist_r"]["position"][0] = [dict(frame=0, value=0), dict(frame=1, value=0.02)]
    write(tmp_path / "world.json", scene)
    root = tmp_path / "study"
    folder = root / "000027/r"
    folder.mkdir(parents=True)
    mesh = folder / "guide.npz"
    np.savez(
        mesh,
        vertices=np.array([[0, 0, 0], [0, 0.1, 0], [0.06, 0.04, 0]]),
        faces=np.array([[0, 1, 2]]),
        ids=np.array([2]),
        joints=np.zeros((21, 3)),
    )
    record = dict(
        frame=27,
        side="r",
        body="Anatomy",
        blend_sha256="b" * 64,
        guide_mesh_sha256=sha256(mesh),
        rig_review="passed",
        joint_axis_review="pending",
        bone_length_review="passed",
        joint_connection_review="passed",
        self_collision_review="passed",
        bone_containment_review="passed",
    )
    write(folder / "review.json", record)
    report = root / "review.json"
    write(
        report,
        dict(
            version="astrally.hand-review/1",
            settings=dict(
                guide_mesh=True,
                body="Anatomy",
                blend_sha256="b" * 64,
                props=[],
                frames=[27],
                sides="r",
            ),
            reviews=[dict(frame=27, side="r")],
        ),
    )
    result = draw(tmp_path, report, "ok", "--native", "60")
    assert len(result["frames"]) == 2
    for row in result["frames"]:
        attached = row["hand_guides"]["wrist_r"]
        assert attached["joints_xy_depth"][0] == pytest.approx(
            row["characters"]["lead"]["joints"]["wrist_r"]
        )
        assert attached["artwork_review"] == "pending"
        guide = tmp_path / "ok/guides" / f"frame-{row['frame']:06d}.png"
        assert sha256(guide) == row["guide_sha256"]
        with Image.open(guide) as image:
            assert image.mode == "RGBA" and (np.array(image)[:, :, 3] > 0).sum() > 100
    assert result["frames"][0]["guide_sha256"] != result["frames"][1]["guide_sha256"]
    manifest = read_json(report)
    broken = dict(manifest, settings=dict(manifest["settings"], frames=[27, 28]))
    write(report, broken)
    with pytest.raises(ValueError, match="coverage"):
        draw(tmp_path, report, "missing")
    write(report, manifest)
    write(folder / "review.json", dict(record, bone_containment_review="flagged"))
    with pytest.raises(ValueError, match="Unresolved"):
        draw(tmp_path, report, "reject")
    assert not (tmp_path / "reject").exists()
    write(folder / "review.json", record)
    mesh.write_bytes(b"stale")
    with pytest.raises(ValueError, match="changed"):
        draw(tmp_path, report, "stale")


@pytest.mark.blender
def test_named_studies(tmp_path):
    result = execute(Namespace(operation="install", template=NAME, library=tmp_path / "library"))
    assert result["rig"]["bones"] == 46
    base = tmp_path / "library" / NAME / result["revision"]
    body = read_json(base / "observed.json")["invariants"]["meshes"]["Anatomy"]
    assert body["bound"] == body["vertices"] == 42342
    assert len(body["keys"]) == 9
    model = base / "master.blend"
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers())
    shutil.copyfile(EXAMPLES / "hand-world.json", tmp_path / "world.json")
    lispect = os.getenv("LISPECT") or shutil.which("lispect")
    for key, frame in STUDIES.items():
        args = [
            "hand",
            "review",
            str(model),
            str(tmp_path / key),
            "--study",
            key,
            "--size",
            "160",
            "--guide-mesh",
        ]
        if lispect:
            args.extend(["--lispect", lispect])
        rows = review(parser.parse_args(args))["reviews"]
        assert {r["side"] for r in rows} == {"l", "r"}
        for item in rows:
            checked = read_json(tmp_path / key / item["report"])
            assert item["frame"] == frame and item["outside"] == 0 and len(checked["samples"]) == 75
            assert checked["bone_containment_review"] == "passed"
            assert not checked["body_self_pairs"]
            assert not checked["production_approved"] and checked["grip_review"] == "pending"
            if key in ("microphone", "pen", "hold"):
                name = f"Study.{key}.{item['side']}"
                assert checked["prop_collision_review"] == "passed"
                regions = checked["prop_nearest"][name]
                targets = ["thumb", "index", "middle"]
                if key != "pen":
                    targets.extend(["palm", "ring"])
                if key == "microphone":
                    targets.append("pinky")
                assert max(regions[d]["distance_mm"] for d in targets) < 1
        result = draw(tmp_path, tmp_path / key / "review.json", f"guide-{key}")
        assert result["frames"][0]["hand_guides"]["wrist_r"]["source_frame"] == frame
    assert sha256(model) == sha256(BUNDLED[NAME] / "master.blend")
