"""The cel guard must judge the composite even when each layer is rigid."""

import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from astrally.scripts import standrig_cels
from astrally.scripts.cel_guard import check_overlay, copied_texels


def artwork():
    y, x = np.indices((32, 64))
    background = np.stack((2 * x, 3 * y, (x * y) % 193, np.full_like(x, 255)), axis=-1).astype(
        "uint8"
    )
    background[19:22, 40:44, :3] = [255, 202, 65]
    surf = background.copy()
    surf[:16, :, 3] = 0
    surf[16:24, :, 3] = np.arange(8)[:, None] * 32
    return background, surf


@pytest.mark.parametrize("hard", [False, True])
def test_masked_copy_keeps_correspondence_despite_alpha_and_rounding(hard):
    base, patch = artwork()
    if hard:
        patch[:, :, 3] = np.where(patch[:, :, 3] > 0, 255, 0)
    patch[:, :, 1] += 2
    u, v = copied_texels(base, patch)
    np.testing.assert_allclose(u, v)
    assert v[:, 1].min() > 0.5


def test_cropped_mask_is_checked_in_source_coordinates():
    base, patch = artwork()
    patch = patch[14:, 11:52]
    u, v = copied_texels(base, patch)
    np.testing.assert_allclose(u * (64, 32), v * (41, 18) + (11, 14))


def test_two_tone_ink_is_protected_but_flat_fills_are_not_evidence():
    base, patch = artwork()
    base[:, :, :3] = patch[:, :, :3] = 50
    assert copied_texels(base, patch) is None
    base[19:22, 40:44, :3] = patch[19:22, 40:44, :3] = 220
    assert copied_texels(base, patch) is not None


def test_no_match_for_clean_backing_hidden_copy_or_sprite_instances():
    base, patch = artwork()
    assert copied_texels(patch, patch.copy()) is None
    assert copied_texels(base, base.copy()) is not None  # Masking by UV crop.
    hidden = patch.copy()
    hidden[:, :, 3] = 0
    assert copied_texels(base, hidden) is None
    base[16:, :, :3] = 255 - base[16:, :, :3]
    assert copied_texels(base, patch) is None


def test_projected_overlap_allows_registration_but_rejects_parallax():
    xy = np.array([[-0.5, -0.5, 0, 1], [0.5, 0.5, 0, 1]])
    args = (1920, 1080), ("Harbor", "Surf"), 17
    check_overlay(xy, xy * 2, *args)
    check_overlay(xy, xy + [0.0001, 0, 0, 0], *args)
    check_overlay(xy, xy + [2, 0, 0, 0], *args)
    check_overlay(xy, xy + [0, 0, 0, -2], *args)
    with pytest.raises(ValueError, match="Masked duplicate.*frame 17.*Harbor / Surf"):
        check_overlay(xy, xy + [0, 0, 0, 0.01], *args)


@pytest.mark.blender
@pytest.mark.skipif(os.getenv("RUN_BLENDER") != "1", reason="requires Blender")
def test_worker_rejects_first_exposed_drift_before_rendering_any_frame(tmp_path):
    from astrally.blender_bridge.runner import resolve_blender
    from astrally.finish.cel_guard import _run_worker

    parts = []
    for name, image in zip(("harbor", "surf"), artwork(), strict=True):
        file = name + ".png"
        Image.fromarray(image).save(tmp_path / file)
        keys = [[1, 0, 0, True]]
        if name == "surf":
            keys.extend([[2, 2, 0, False], [3, 2, 0, True], [4, 0, 0, True]])
        parts.append(
            dict(id=name, name=name, image=file, parent=None, bounds=[0, 0, 64, 32], keys=keys)
        )
    plan = dict(
        size=[64, 32],
        fps=[24, 1],
        frames=4,
        bundle_sha256="a" * 64,
        exposure_sha256="b" * 64,
        parts=parts,
    )
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    subprocess.run(
        [
            resolve_blender(),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "2",
            "--python",
            str(Path(standrig_cels.__file__)),
            "--",
            str(tmp_path),
        ],
        check=True,
        timeout=90,
    )
    output = tmp_path / "render"
    output.mkdir()
    with pytest.raises(ValueError, match="Masked duplicate.*2.00px at frame 3"):
        _run_worker(tmp_path / "scene.blend", output, 1, 4, [64, 32], "24", "metal")
    assert not list(output.iterdir())

    # Reuse the same scene but request only the registered and hidden exposures.
    from types import SimpleNamespace

    from test_finish_cel_guard import recipe

    from astrally.finish.cel_guard import _validate_worker_result
    from astrally.movie.project import sha256
    from astrally.production.cel_evidence import audit_edit, inventory

    source = tmp_path / "scene.blend"
    data = recipe(size=[64, 32])
    data["clips"][0]["cel_scene"] = source.name
    edit = tmp_path / "edit.json"
    edit.write_text(json.dumps(data))
    pins = inventory({"cel.harbor": tmp_path / "harbor.png", "cel.surf": tmp_path / "surf.png"})
    paths = {"recipe": edit, "scene.child": source}
    contract = SimpleNamespace(width=64, height=32, frames=2, fps=24)
    with pytest.raises(ValueError, match="unreviewed cel artwork"):
        audit_edit(contract, paths, {sha256(tmp_path / "harbor.png")})
    approved = audit_edit(contract, paths, pins)["child"]
    assert approved["motion"]["facts"]["checked_pairs"] == 1
    assert approved["motion"]["rasters"] == sorted(pins)
    clock = 1, 2, [64, 32], "24", "metal" if os.uname().sysname == "Darwin" else "cpu"
    worker = _run_worker(source, output, *clock)
    receipt = _validate_worker_result(output, sha256(source), *clock, worker)
    assert receipt["motion"] == approved["motion"]
