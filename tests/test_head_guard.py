import numpy as np
import pytest

from astrally.face import head_guard as guard
from astrally.face.head_check import VIEWS


def clean():
    return dict(
        coverage={n: dict(shared=300, visible_hair=400, delta=1, union=1000) for n in VIEWS},
        contacts=0,
        root_um=10,
        global_counts={
            name: {
                part: dict(intersection=(950 if name in guard.PRIMARY else 900), union=1000)
                for part in (["subject", "head"] if name == "back" else ["subject", "head", "face"])
            }
            for name in VIEWS
        },
        failed=set(),
        regressed=set(),
        contradictions=0,
        reviewed=True,
    )


def test_exact_gate_and_no_skips():
    d = guard.decision(**clean())
    assert d["lispect"]["status"] == "proved" and d["texture_allowed"]
    assert (d["primary_passed"], d["supplemental_passed"]) == (33, 61)
    assert d["blockers"] == []


@pytest.mark.parametrize(
    "gate", ["assembly", "whole", "primary", "supplemental", "conflicts", "regression", "review"]
)
def test_one_miss_blocks_advance_with_real_lispect(gate):
    facts = clean()
    if gate == "assembly":
        facts["contacts"] = 1
    if gate == "whole":
        facts["global_counts"]["oblique"]["face"]["intersection"] -= 1
    if gate == "primary":
        facts["failed"] = {"front.ear_r"}
    if gate == "supplemental":
        facts["failed"] = {"side_l.nose"}
    if gate == "conflicts":
        facts["contradictions"] = 1
    if gate == "regression":
        facts["failed"] = facts["regressed"] = {"oblique.hairline"}
    if gate == "review":
        facts["reviewed"] = False
    d = guard.decision(**facts)
    assert gate in d["blockers"]
    assert d["lispect"]["status"] == "proved"
    assert not d["texture_allowed"]


def test_incomplete_or_false_evidence():
    facts = clean()
    del facts["coverage"]["back"]
    with pytest.raises(ValueError):
        guard.decision(**facts)
    facts = clean()
    facts["coverage"]["oblique"]["delta"] = 2
    assert not guard.decision(**facts)["texture_allowed"]
    facts = clean()
    del facts["global_counts"]["oblique"]["face"]
    with pytest.raises(ValueError):
        guard.decision(**facts)
    with pytest.raises(ValueError):
        guard.decision(**dict(clean(), contacts=False))


def test_unavailable_verifier_blocks(monkeypatch):
    def unavailable(*args, **kwargs):
        raise ValueError("No verifier")

    monkeypatch.setattr(guard, "verify_program", unavailable)
    with pytest.raises(ValueError, match="No verifier"):
        guard.decision(**clean())


def test_review_bound_to_scene_and_lock():
    review = dict(
        source_sha256="a",
        reference_lock="b",
        reviewer="independent",
        checks=dict.fromkeys(
            ["identity", "hair_attachment", "ear_contact", "profile", "orbit", "whole"], "pass"
        ),
    )
    assert guard.review_complete(review, "a", "b")
    with pytest.raises(ValueError):
        guard.review_complete(review, "changed", "b")
    with pytest.raises(ValueError):
        guard.review_complete(review, "a", "changed")
    review["checks"]["identity"] = "pending"
    assert not guard.review_complete(review, "a", "b")
    assert not guard.review_complete(None, "a", "b")


def test_actual_triangles_not_dominant_vertices():
    from astrally.face.head_template import Raster

    raster = Raster(dict(mesh=(6, np.array([[0, 1, 2, 3], [1, 4, 5, 2]], "i"))))
    p = np.float32([[0, 0, 1], [10, 0, 1], [10, 20, 1], [0, 20, 1], [20, 0, 1], [20, 20, 1]])
    ids, _, faces = raster(p, (20, 20), faces=True)
    assert ids[0, 9] == ids[0, 10]
    assert (faces[:, :10] == 0).all() and (faces[:, 10:] == 1).all()


def test_mixed_surface_no_borrowed_overlap():
    art = np.array([[1, 2], [1, 2]], "uint8")
    observed = np.array([[2, 1], [2, 1]], "uint8")
    w = guard.whole(art, observed)
    assert w["subject"]["iou"] == w["head"]["iou"] == 1
    assert w["face"]["iou"] == 0


def test_detached_roots_are_not_a_valid_assembly():
    assert "assembly" in guard.decision(**dict(clean(), root_um=11))["blockers"]


def test_orphaned_ear_is_rejected_even_if_all_scores_pass():
    d = guard.decision(**dict(clean(), contacts=8))
    assert d["next_action"] == "repair_assembly"
    assert not d["texture_allowed"]


def test_reject_stale_or_missing_layer(tmp_path):
    import json

    from PIL import Image

    from astrally.movie.project import sha256

    cameras = {n: dict(width=24, height=24) for n in VIEWS}
    (tmp_path / "cameras.json").write_text(json.dumps(cameras))
    contact = dict(
        intersections={
            n: dict(ear_r=0, ear_l=0) for n in ["Bob", "Lining", "Fringe.L", "Fringe.R", "Locks"]
        },
        locks_to_head=dict(max_mm=0.0001, count=294),
    )
    (tmp_path / "contact.json").write_text(json.dumps(contact))
    hashes = {}
    for i, name in enumerate(VIEWS):
        for j, layer in enumerate(("hair", "head", "assembly")):
            file = tmp_path / f"{name}-{layer}.png"
            im = Image.new("RGBA", (24, 24), (i, j, 0, 0))
            im.paste((i, j, 0, 255), [(0, 0, 14, 24), (6, 0, 24, 24), (0, 0, 24, 24)][j])
            im.save(file)
            hashes[file.name] = sha256(file)
    report = dict(scene="scene", hashes=hashes, contact=contact, views=cameras)
    (tmp_path / "layers.json").write_text(json.dumps(report))
    coverage, hits, gap = guard.check_layers(tmp_path, "scene", cameras)
    assert hits == 0 and gap == 1 and coverage["front"]["delta"] == 0
    with pytest.raises(ValueError, match="Stale"):
        guard.check_layers(tmp_path, "other", cameras)
    (tmp_path / "front-hair.png").write_bytes((tmp_path / "front-head.png").read_bytes())
    with pytest.raises(ValueError, match="Changed"):
        guard.check_layers(tmp_path, "scene", cameras)


def test_lattice_rejects_unsound_steps():
    from astrally.face.head_primary import apply

    vertices = np.zeros((1, 3), "f")
    with pytest.raises(ValueError, match="Invalid deformation"):
        apply(vertices, np.ones(1), [(2.0, np.zeros((1, 4), int), np.ones((1, 3)) * 4)])
