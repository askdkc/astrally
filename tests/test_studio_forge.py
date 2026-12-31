"""Seed-free integration fixture: orthographic masks, a branched skeleton and physical checks."""

import asyncio
import os
from collections import Counter

import numpy as np
import pytest

from astrally.production import studio_adapter, studio_character, studio_forge, studio_job
from astrally.production.volume import View, fuse


def analytic_views():
    # Unit-test measurements only. The solver receives silhouettes, never source geometry.
    segments = [
        ("pelvis", "ROOT", (0, 0, 0.44), (0, 0, 0.52), 0.092),
        ("spine", "pelvis", (0, 0, 0.52), (0, 0, 0.66), 0.097),
        ("neck", "spine", (0, 0, 0.66), (0, 0, 0.77), 0.047),
        ("head", "neck", (0, 0, 0.77), (0, -0.012, 0.86), 0.088),
    ]
    for side, x in [("L", 1), ("R", -1)]:
        segments.extend(
            [
                (f"clavicle.{side}", "spine", (0, 0, 0.66), (x * 0.115, 0, 0.66), 0.054),
                (
                    f"upper_arm.{side}",
                    f"clavicle.{side}",
                    (x * 0.115, 0, 0.66),
                    (x * 0.248, 0, 0.59),
                    0.046,
                ),
                (
                    f"forearm.{side}",
                    f"upper_arm.{side}",
                    (x * 0.248, 0, 0.59),
                    (x * 0.37, -0.02, 0.53),
                    0.036,
                ),
                (
                    f"hand.{side}",
                    f"forearm.{side}",
                    (x * 0.37, -0.02, 0.53),
                    (x * 0.425, -0.02, 0.51),
                    0.033,
                ),
                (f"thigh.{side}", "pelvis", (x * 0.055, 0, 0.44), (x * 0.079, -0.01, 0.255), 0.059),
                (
                    f"shin.{side}",
                    f"thigh.{side}",
                    (x * 0.079, -0.01, 0.255),
                    (x * 0.087, 0, 0.072),
                    0.043,
                ),
                (
                    f"foot.{side}",
                    f"shin.{side}",
                    (x * 0.087, 0, 0.072),
                    (x * 0.087, -0.073, 0.052),
                    0.038,
                ),
            ]
        )
    grid = np.mgrid[:192, :192][::-1].transpose(1, 2, 0) + 0.5
    views = {}
    masks = {}
    for angle in range(0, 360, 45):
        view = View(azimuth=angle, target=[0.0, 0.0, 0.5], width=1.12)
        d = np.full(grid.shape[:2], np.inf)
        for _, _, a, b, radius in segments:
            u, v = view.project(np.array([a, b]), [192, 192])
            axis = v - u
            t = np.clip((grid - u) @ axis / max(1e-16, axis @ axis), 0, 1)
            d = np.minimum(
                d, np.linalg.norm(grid - u - t[..., None] * axis, axis=2) - radius * 192 / 1.12
            )
        views[f"v{angle}"] = view
        masks[f"v{angle}"] = np.clip(0.5 - d, 0, 1)
    return segments, views, masks


def unseeded():
    segments, views, masks = analytic_views()
    mesh = fuse(views, masks, [0, 0, 0.5], 1.12, 80, {}, device="cpu")
    points = np.array(mesh["vertices"])

    def project(p):
        return ((np.array(p) - points.min(0)) / np.ptp(points, axis=0)).clip(0, 1).tolist()

    bones = [
        dict(
            name=n,
            parent=parent,
            head=project(a),
            tail=project(b),
            radius=r,
            axis="X" if n.startswith(("thigh", "shin")) else "Y",
            flex=30.0,
        )
        for n, parent, a, b, r in segments
    ]
    setup = studio_forge.Design(
        actor="probe",
        silhouette="Neutral front",
        expression="Neutral",
        test_action="Flex all joints independently",
        brushes=[],
        garments=[],
        joints=bones,
    )
    actor = dict(
        mesh=mesh,
        color=[40, 128, 176],
        views={
            k: dict(azimuth=v.azimuth, elevation=0, target=v.target, scale=v.width)
            for k, v in views.items()
        },
    )
    return dict(actors={"probe": actor}, design={"probe": setup.model_dump()}), masks


def test_joint_graph_and_surface():
    recipe, _ = unseeded()
    design = recipe["design"]["probe"]
    assert len(recipe["actors"]["probe"]["mesh"]["vertices"]) > 1000
    faces = recipe["actors"]["probe"]["mesh"]["faces"]
    edges = Counter((face[i - 1], v) for face in faces for i, v in enumerate(face))
    assert all(n == edges[b, a] == 1 for (a, b), n in edges.items())
    assert len(design["joints"]) == 18
    design["joints"][0]["parent"] = "spine"
    with pytest.raises(ValueError, match="cycle"):
        studio_forge.Design.model_validate(design)


@pytest.mark.skipif(os.getenv("RUN_BLENDER") != "1", reason="Requires Blender and Humanoit")
def test_new_mesh_and_rig(tmp_path):
    connection = asyncio.run(studio_character._connect(tmp_path, "portrait"))
    assert connection["humanoit"]["fit_proof"]["result"]["ok"]
    recipe, masks = unseeded()
    source = tmp_path / "clay"
    bound = tmp_path / "bound"
    source.mkdir()
    bound.mkdir()
    # A geometry/rig unit, not a character approval. No synthetic board credentials.
    settings = studio_job.Studio.model_construct(
        kind="character", scene=None, frames=1, samples=4, fps=24, timeline={k: 1 for k in masks}
    )
    studio_adapter.blender(settings, "sculpt", source, recipe=recipe, size=[192, 192])
    studio_adapter.blender(settings, "bind", bound, source=source / "scene.blend", recipe=recipe)
    report = studio_adapter.blender(
        settings, "audit", bound, source=bound / "scene.blend", recipe=recipe, stage="rig"
    )
    print(report["geometry"]["pass"], report["geometry"]["errors"][:3])
    assert report["geometry"]["pass"]
    assert report["topology"]["probe"]["edges_over_two_faces"] == 0
    assert report["geometry"]["objects"]["probe"]["inconsistent_normals_edges"] == 0
    assert report["rigs"]["probe-armature"]["pass"]
    assert len(report["stress"]["probe"]) == 36
    assert min(x["displacement"] for x in report["stress"]["probe"].values()) > 0


@pytest.mark.skipif(
    os.getenv("RUN_BLENDER") != "1" or os.getenv("RUN_ASTRALLY_CODEX") != "1",
    reason="Requires Blender and a live Codex session",
)
def test_live_automatic_skin(tmp_path):
    from PIL import Image

    from astrally.production import live_sessions

    connection = asyncio.run(studio_character._connect(tmp_path, "portrait"))
    assert connection["humanoit"]["fit_proof"]["result"]["ok"]
    shape, masks = unseeded()
    images = []
    for name, mask in masks.items():
        path = tmp_path / (name + ".png")
        Image.fromarray(np.uint8(255 * mask)).save(path)
        images.append((name, path))
    subject = shape["actors"]["probe"]
    mesh = subject["mesh"]
    points = np.array(mesh["vertices"])
    context = dict(
        probe=dict(
            bounds=[points.min(0).tolist(), points.max(0).tolist()],
            vertices=len(points),
            views=list(masks),
        )
    )
    with live_sessions.collect() as calls:
        plan = studio_forge.propose(
            "maker",
            "Technical rig unit. Infer the joints from eight measured orthographic silhouettes "
            "of an uncostumed articulated test fixture. The white mask is the solid volume. "
            "No separate clothes, digits, eyes or facial features exist on this fixture. Do "
            "not add them. v0 is front, v90 is side from +X. Keep geometry intact. Specify "
            "a pelvis and spine, neck and head, bilateral clavicle, upper arm, forearm, hand, "
            "thigh, shin and foot chains. Propose local flexion axes for subsequent testing, small "
            "meaningful stress angles and normalized coordinates from lower to upper bounds.",
            images,
            context,
            None,
        )
    live_sessions.check(calls, ["maker"])
    assert len(plan["probe"]["joints"]) >= 18
    shape["design"] = plan
    source = tmp_path / "clay"
    bound = tmp_path / "bound"
    source.mkdir()
    bound.mkdir()
    settings = studio_job.Studio.model_construct(
        kind="character", scene=None, frames=1, samples=4, fps=24, timeline={k: 1 for k in masks}
    )
    studio_adapter.blender(settings, "sculpt", source, recipe=shape, size=[192, 192])
    studio_adapter.blender(settings, "bind", bound, source=source / "scene.blend", recipe=shape)
    audit = studio_adapter.blender(
        settings, "audit", bound, source=bound / "scene.blend", recipe=shape, stage="rig"
    )
    from astrally.production.board import write_once

    write_once(tmp_path / "rig-test.json", dict(calls=calls, design=plan, audit=audit))
    assert audit["geometry"]["pass"] and audit["rigs"]["probe-armature"]["pass"]
    assert audit["topology"]["probe"]["edges_over_two_faces"] == 0
    assert audit["geometry"]["objects"]["probe"]["inconsistent_normals_edges"] == 0
    assert len(audit["stress"]["probe"]) == len(plan["probe"]["joints"]) * 2
    print(calls, len(audit["stress"]["probe"]))
