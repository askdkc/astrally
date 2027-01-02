"""A generated orbit, an approval field or an unrelated mesh cannot stand in for geometry."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from astrally import creation
from astrally.movie.project import read_json
from astrally.production import gate_proof, gates, model_guard
from astrally.production.gate_evidence import _notes, inspect_scene


def tetrahedron():
    points = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    return points[[[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]]]


def recipe():
    return creation.Creation(
        version="astrally.creation/1",
        master="source.blend",
        parts={"shell": {"kind": "prop", "objects": ["Shell"]}},
    )


def test_measurements_are_independent_of_position_and_uniform_scale():
    faces = tetrahedron()
    row = model_guard.measure(faces)
    assert min(model_guard.minima(row)) > 0
    assert len(row["projected_area_ppm"]) == 18 and len(row["separation_ppm"]) == 9
    shifted = model_guard.measure(faces * 0.25 + [23, 11, -50])
    for key in row:
        np.testing.assert_allclose(shifted[key], row[key], rtol=0, atol=1)
    assert min(model_guard.minima(model_guard.measure(faces[:, ::-1]))) < 0
    with pytest.raises(ValueError, match="degenerate"):
        model_guard.measure(faces * 0)
    faces[0, 0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        model_guard.measure(faces)


def test_plan_is_pending_and_open_surfaces_do_not_earn_a_volume_proof():
    spec = recipe()
    plan = creation.plan(spec)["model_guard"]
    assert plan["status"] == "pending" and plan["required_parts"] == ["shell"]
    assert sorted(v for pair in plan["opposing_pairs"][:-1] for v in pair) == [
        i * 22.5 for i in range(16)
    ]
    spec.parts["shell"].kind = "cloth"
    result = model_guard.verify(spec.parts, {"model_geometry": {}}, "a" * 64)
    assert result["status"] == "not_applicable"


def test_lispect_checks_actual_geometry_and_each_direction():
    parts = recipe().parts
    row = model_guard.measure(tetrahedron())
    saved = {"model_geometry": {"shell": row}}
    report = model_guard.verify(parts, saved, "a" * 64)
    assert report["status"] == "proved" and report["obligations"] == 2
    assert report["source_sha256"] == "a" * 64
    for field in ("projected_area_ppm", "separation_ppm"):
        values = row[field]
        for index, original in enumerate(values):
            values[index] = 0
            with pytest.raises(ValueError, match="Lispect rejected.*shell"):
                model_guard.verify(parts, saved, "a" * 64)
            values[index] = original
        row[field] = values[:-1]
        with pytest.raises(ValueError, match="Incomplete"):
            model_guard.verify(parts, saved, "a" * 64)
        row[field] = values
    row["normal_spread_ppm"] = True
    with pytest.raises(ValueError, match="invalid"):
        model_guard.verify(parts, saved, "a" * 64)
    with pytest.raises(ValueError, match="part measurements"):
        model_guard.verify(parts, {"model_geometry": {"other": row}}, "a" * 64)


def test_no_override_and_no_publish_without_lispect(tmp_path, monkeypatch):
    from astrally.scripts import cel_law

    spec = recipe()
    with pytest.raises(ValueError):
        creation.Creation(**spec.model_dump(), model_guard={"approved": True})
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(cel_law, "tool_path", lambda: str(tmp_path))
    monkeypatch.setattr(cel_law.lispect, "native_binary", lambda: None)
    monkeypatch.setattr(creation, "stage", lambda *args: ({}, {}))

    def worker(_script, args, **kwargs):
        from pathlib import Path

        Path(args[1]).write_bytes(b"draft")
        data = dict(scene_objects={}, model_geometry=dict(shell=model_guard.measure(tetrahedron())))
        Path(args[2]).write_text(json.dumps(data))
        return SimpleNamespace(success=True)

    monkeypatch.setattr(creation, "run_blender_script", worker)
    with pytest.raises(ValueError, match="Lispect and Z3"):
        creation.assemble(spec, tmp_path, tmp_path / "test.blend", None, 30)
    assert not list(tmp_path.glob("*.blend"))


def binding(origin="artwork", reference="front"):
    return dict(object="Shell", reference=reference, origin=origin, feature="rim", view="front")


def test_reference_origins_and_signed_observations(tmp_path, monkeypatch):
    from production_fixture import fixture

    fixture(tmp_path, monkeypatch, method="3d")
    path = tmp_path / "production.json"
    data = read_json(path)
    data["references"] = {"front": "shot.png", "alias": "shot.png", "orbit": "concept_a.png"}

    def load(**bindings):
        path.write_text(json.dumps(dict(data, model_bindings=bindings)))
        return gates.contract(tmp_path)

    with pytest.raises(ValueError, match="Generated views alone"):
        load(orbit=binding("generated", "orbit"))
    with pytest.raises(ValueError, match="Conflicting provenance"):
        load(front=binding(), orbit=binding("generated", "alias"))
    with pytest.raises(ValueError, match="Unknown model reference"):
        load(front=binding("observed", "missing"))
    spec, digest = load(front=binding(), orbit=binding("generated", "orbit"))
    notes = gates.Evidence(
        files={},
        observations=dict(
            editability="Separate rim",
            reference_comparison="Contour inspected",
            surface_detail="Bare edge checked under side light",
        ),
    )
    for stage in (6, 7):
        with pytest.raises(ValueError, match="model.orbit"):
            _notes(stage, notes, spec)
    notes.observations.update({"model.front": "Raised lip", "model.orbit": "Rear inferred"})
    _notes(6, notes, spec)
    (tmp_path / "concept_a.png").write_bytes(b"new reference")
    assert gates.contract(tmp_path)[1] != digest


def test_signed_stage_requires_each_protected_object_and_frame():
    plan = SimpleNamespace(
        method="3d",
        requires_cels=False,
        cast={},
        frames=3,
        model_bindings={"rim": gates.ModelBinding(**binding())},
    )
    proof = dict(frames=3, articulated=[], contacts=[], dynamic_hair=[], model_geometry={})

    def verify():
        program = gate_proof.stage_law(9, 8, gates.SIGNERS[8], plan, None, proof)
        return gate_proof.verify(program, 1)

    with pytest.raises(ValueError, match="coverage"):
        verify()
    row = dict(model_guard.measure(tetrahedron()), frames=3)
    proof["model_geometry"]["Shell"] = row
    assert verify()["status"] == "proved"
    row["frames"] = 2
    with pytest.raises(ValueError):
        verify()
    row["frames"] = 3
    row["separation_ppm"][4] = 0
    with pytest.raises(ValueError):
        verify()


@pytest.mark.blender
@pytest.mark.parametrize("kind", ["prop", "face"])
def test_saved_card_cannot_borrow_volume_from_another_mesh(tmp_path, monkeypatch, kind):
    from production_fixture import fixture

    from astrally.blender_bridge.runner import run_inline_script

    fixture(tmp_path, monkeypatch, method="3d", frames=3)
    plan = gates.contract(tmp_path)[0]
    plan.model_bindings = {"rim": gates.ModelBinding(**binding())}
    folder = tmp_path.with_name(tmp_path.name + "-draft")
    folder.mkdir()
    source = folder / "source.blend"
    animated = folder / "animated.blend"
    result = run_inline_script(f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
bpy.ops.mesh.primitive_plane_add()
obj = bpy.context.object
obj.name = "Shell"
obj.data.vertices.add(1)
obj.data.vertices[-1].co.z = 10
obj.rotation_euler = (0.3, 0.4, 0.5)
bpy.ops.wm.save_as_mainfile(filepath={str(source)!r})
bpy.data.objects.remove(obj, do_unlink=True)
bpy.ops.mesh.primitive_cube_add()
obj = bpy.context.object
obj.name = "Shell"
bpy.context.scene.frame_end = 3
bpy.context.scene.render.fps = 24
for frame, depth in [(1, 1), (2, 0), (3, 1)]:
    obj.scale.z = depth
    obj.keyframe_insert("scale", frame=frame)
bpy.ops.wm.save_as_mainfile(filepath={str(animated)!r})
""")
    assert result.success, result.stdout + result.stderr
    spec = recipe()
    spec.parts["shell"].kind = kind
    if kind == "face":
        from test_portrait_guard import fixture as review_fixture

        evidence = review_fixture(folder, source)
        evidence["actors"] = {"shell": "lead"}
        spec.character_art = creation.portrait_guard.Artwork.model_validate(evidence)
    spec.parts["shell"].objects.append("Cube")
    output = folder / "stage.blend"
    with pytest.raises(ValueError, match="Lispect rejected.*shell"):
        creation.assemble(spec, folder, output, None, 60)
    assert not output.exists()
    with pytest.raises(ValueError, match="Shell"):
        inspect_scene(source, plan, 6)
    assert inspect_scene(animated, plan, 6)["model_geometry"]["Shell"]["frames"] == 1
    with pytest.raises(ValueError, match="frame 2.*Shell"):
        inspect_scene(animated, plan, 9)
