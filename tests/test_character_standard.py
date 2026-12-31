"""Policy and provenance tests. Fixture panels exercise the data contract only."""

import pytest
from PIL import Image
from test_character_art import _pin, _save, add_test_reviews
from test_turnaround import _design

from astrally.movie.project import read_json
from astrally.production import (
    automatic,
    board,
    host_policy,
    live_sessions,
    studio_forge,
    studio_job,
    studio_master,
    supervision,
)
from astrally.production import character_standard as standard


def pack():
    return dict(
        heads={k: "head_" + k for k in board.TURNAROUND},
        crown="crown",
        hand_back="hand_back",
        palm="palm",
        shoe_side="shoe_side",
        sole="sole",
        layers_inside_out=["blouse", "coat"],
        details=dict(
            collar="collar", cuffs="cuffs", fastener_front="buttons", fastener_back="back_buttons"
        ),
        absent=dict(hair_tie="Short loose hair"),
    )


def test_curated_metrics():
    rows = standard.profiles()["fab"]
    assert len(rows) == 10 and not {"girl", "hina", "crate", "anime-hair", "hair-03"} & rows.keys()
    assert rows["ears"]["lod_triangles"] == [31, 117, 382, 1532]
    assert rows["anime-head"]["quads"] == 2562
    assert rows["paladin"]["deform_bones"] == 75 and rows["witch"]["skinned_meshes"] == 16
    assert "CheshireMew" in standard.handoff()["character_3d"]


def test_design_job_stops_before_sculpt(tmp_path, monkeypatch):
    monkeypatch.setattr(host_policy, "USER_REGISTRY", tmp_path / "host/supervision.json")
    monkeypatch.setattr(host_policy, "REGISTRY", tmp_path / "system.json")
    project = tmp_path / "lead"
    automatic.produce(
        project,
        task="Create an original character for a game",
        engine="character",
        humanoit="portrait",
        prepare_only=True,
    )
    plan = supervision.Plan.model_validate(read_json(project / "job.json"))
    assert plan.studio.drafting and not plan.studio.scratch and live_sessions.required(plan)
    assert set(plan.views) == set(studio_master.PAIRS) and list(plan.stages) == ["master"]
    with pytest.raises(ValueError, match="GO"):
        automatic.produce(project, go="a" * 64)
    with pytest.raises(ValueError, match="Rig"):
        automatic.produce(project, rig_go="a" * 64)


def test_complete_construction():
    item = standard.Construction.model_validate(pack())
    assert len(item.studies()) == 19
    del item.details["fastener_back"]
    with pytest.raises(ValueError, match="every construction"):
        item.studies()
    item.absent["fastener_back"] = "occluded"
    with pytest.raises(ValueError, match="both sides"):
        item.studies()


def test_width_trials():
    inputs = pack()
    inputs.update(
        width_choice="original",
        width_trials=[
            dict(panel=f"p{i}", cheek_px=i, eye_px=22, pupils_px=53, nose_px=10, mouth_px=25)
            for i in (110, 108, 105)
        ],
    )
    item = standard.Construction.model_validate(inputs)
    assert item.studies()["width_2"] == "p105"
    item.width_trials[-1].eye_px = 20
    with pytest.raises(ValueError, match="feature sizes"):
        item.studies()


def test_sheet_assembly_and_revalidation(tmp_path):
    _, _, data = add_test_reviews(tmp_path, _design(tmp_path))
    data.pop("cast")
    data["version"] = "astrally.character-board-input/1"
    data["sheets"] = data.pop("character_art")
    data["construction"] = {"lead": pack()}
    data["panels"] = [p for p in data["panels"] if p["role"] == "shot"]
    for i, item in enumerate(standard.Construction.model_validate(pack()).studies().values()):
        path = tmp_path / (item + ".png")
        image = Image.new("RGB", (96, 96), (i, 25, 40))
        image.putpixel((i, 20), (55, 80, 1))
        image.save(path)
        data["panels"].append(
            dict(id=item, role="detail", image=_pin(path), preserve=["test study"], direction=item)
        )
    manifest = tmp_path / "input.json"
    _save(manifest, data)
    lock = studio_master.assemble(manifest, data["request"])
    assert studio_master.assemble(manifest, data["request"]) == lock
    sources = {}
    spec = studio_job.configure(
        "character",
        sources,
        [],
        scene=None,
        artwork=lock,
        humanoit="portrait",
        audio=None,
        frames=None,
        fps=None,
        samples=32,
    )
    assert spec.scratch and len(sources) == 13
    assert "performance" in spec.stages()["rig"] and "topology" in spec.stages()["sculpt"]
    assert len(standard.references(spec)[1]) == 19
    (tmp_path / "palm.png").write_bytes((tmp_path / "sole.png").read_bytes())
    with pytest.raises(ValueError):
        spec.check()


def test_counts_cannot_override_topology():
    mesh = dict(
        faces=2858,
        triangles=5420,
        quads=2562,
        uv_maps=1,
        degenerate_faces=0,
        edges_over_two_faces=0,
        loose_vertices=0,
        finite=True,
    )
    audit = dict(topology={"head": mesh}, rigs={})
    assert standard.comparison(audit, False)["passed"]
    assert not standard.comparison(audit, True)["passed"]
    for key in ("degenerate_faces", "loose_vertices", "edges_over_two_faces"):
        mesh[key] = 1
        assert standard.comparison(audit, False)["issues"] == ["head"]
        mesh[key] = 0
    mesh["uv_maps"] = 0
    assert not standard.comparison(audit, False)["passed"]


def test_invalid_part_and_unmeasured_motion():
    with pytest.raises(ValueError, match="non-flat"):
        studio_forge.Component(
            name="mouth",
            role="lip",
            vertices=[[0, 0, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]],
            faces=[[0, 1, 2], [0, 2, 3]],
            color=[1, 0, 0],
        )
    controls = [dict(bone=k, axis="X", degrees=[0, 25, 0]) for k in ("a", "b", "c", "d")]
    test = standard.Performance(
        rig="lead-armature", smile=controls[:1], run=controls, wave=controls[:2]
    )
    test.validate_controls(["a", "b", "c", "d"])
    with pytest.raises(ValueError, match="Invalid run"):
        test.validate_controls(["a", "b", "c"])
    test.smile[0].degrees = [0, 0, 0]
    with pytest.raises(ValueError, match="Invalid smile"):
        test.validate_controls(["a", "b", "c", "d"])


def test_character_cannot_use_generic_adapter():
    for engine in ("blender", "still"):
        with pytest.raises(ValueError, match="Character work"):
            studio_job.route("3Dキャラクター制作", engine)


def test_mask_and_neck_evidence():
    with pytest.raises(ValueError, match="reviewed_by"):
        standard.FaceMask.model_validate({})
    model = dict(
        actor="lead",
        silhouette="test",
        expression="test",
        test_action="test",
        brushes=[],
        garments=[],
        joints=[
            dict(
                name=name,
                parent="ROOT",
                head=[0, 0, 0],
                tail=[0, 0, 1],
                axis="X",
                radius=0.1,
                flex=10,
            )
            for name in ("a", "b")
        ],
        components=[
            dict(
                name="head",
                role="face",
                color=[0.3, 0.3, 0.3],
                vertices=[[0, 0, 0.8], [0, 1, 0.9], [1, 0, 0.9], [0, 0, 1]],
                faces=[[0, 1, 2], [0, 2, 3], [1, 2, 3], [0, 1, 3]],
            )
        ],
    )
    with pytest.raises(ValueError, match="neck cut"):
        studio_forge.Design.model_validate(model)
    model["neck_cut_z"] = 0.85
    studio_forge.Design.model_validate(model)
