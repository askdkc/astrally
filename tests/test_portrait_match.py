from copy import deepcopy

import numpy as np
import pytest

from astrally.face import match, regions
from astrally.movie.project import sha256

GEOMETRY = dict(
    triangles=120, normal_spread_ppm=10, projected_area_ppm=[20] * 18, separation_ppm=[20] * 9
)


ORBIT = [dict(angles=list(angles), sha256=f"{i:064x}") for i, angles in enumerate(regions.ORBIT)]


def readings():
    part = dict(
        intersection=1900,
        union=2000,
        absolute_rgb_error=765 * 95,
        reference_pixels=2000,
        ssim_sum_ppm=2000 * 950000,
    )
    return {
        k: dict(
            intersection=1900,
            union=2000,
            absolute_rgb_error=765 * 95,
            parts={name: part.copy() for name in regions.VISIBLE[k]},
        )
        for k in match.ANGLES
    }


def test_each_angle_and_channel_at_exact_target():
    rows = readings()
    assert match.prove(rows, GEOMETRY, orbit=ORBIT)["matched"]
    for k in rows:
        for field in ("union", "absolute_rgb_error"):
            invalid = deepcopy(rows)
            invalid[k][field] += 1
            result = match.prove(invalid, GEOMETRY, orbit=ORBIT)
            assert not result["matched"] and result["below_target"] == [k]
            assert result["lispect"]["status"] == "proved"
    rows.pop("back")
    with pytest.raises(ValueError, match="Missing portrait"):
        match.prove(rows, GEOMETRY, orbit=ORBIT)


def test_background_does_not_raise_match():
    reference = np.zeros((300, 300, 3), np.uint8)
    mask = np.zeros((300, 300), bool)
    mask[10:40] = True
    actual = np.zeros((300, 300, 4), np.uint8)
    actual[10:25] = 255
    row, _ = match.score(reference, mask, actual)
    assert row["silhouette_iou"] == 0.5
    assert row["foreground_rgb"] == 0


def test_changed_lock_wrong_angle_and_duplicate(tmp_path):
    import json

    from PIL import Image

    lock = tmp_path / "lock.json"
    views = {}
    for i, (name, (yaw, _)) in enumerate(match.ANGLES.items()):
        p = tmp_path / f"{name}.png"
        a = np.zeros((256, 256), np.uint8)
        a[32:224, 64:192] = 255
        b = np.dstack([a, a, a])
        b[90:134, 87:101] = i
        Image.fromarray(b).save(p)
        mask = tmp_path / "mask.png"
        Image.fromarray(a).save(mask)
        views[name] = dict(
            yaw=yaw,
            cx=128,
            cy=128,
            px_m=1000,
            reference=dict(file=p.name, sha256=sha256(p)),
            mask=dict(file=mask.name, sha256=sha256(mask)),
            origin="artwork",
        )

    def write():
        lock.write_text(
            json.dumps(
                dict(version="astrally.portrait/1", head="Head", humanoit="portrait", views=views)
            )
        )
        return sha256(lock)

    pin = write()
    assert len(match.inputs(lock, pin)[1]) == 5
    views["back"]["yaw"] = 0
    changed = write()
    with pytest.raises(ValueError, match="lock changed"):
        match.inputs(lock, pin)
    with pytest.raises(ValueError, match="angle"):
        match.inputs(lock, changed)
    views["back"].update(yaw=180, reference=views["front"]["reference"])
    with pytest.raises(ValueError, match="Repeated"):
        match.inputs(lock, write())


@pytest.mark.parametrize(
    "name", ["hair", "ear_l", "ear_r", "chin", "eye_l", "brow_r", "jaw_r", "mouth", "nose"]
)
def test_overall_pass_cannot_rescue_one_bad_part(name):
    rows = readings()
    item = rows["front"]["parts"][name]
    item["ssim_sum_ppm"] -= 1
    item["union"] += 1
    item["absolute_rgb_error"] += 1
    result = match.prove(rows, GEOMETRY, orbit=ORBIT)
    assert not result["matched"]
    assert result["part_failures"] == {"front": {name: ["iou", "rgb", "ssim"]}}
    assert result["lispect"]["theorems"] == 58
    assert result["lispect"]["obligations"] == 116


def test_missing_or_unmeasured_parts_and_rotations_fail_closed():
    rows = readings()
    with pytest.raises(ValueError, match="orbit"):
        match.prove(rows, GEOMETRY, orbit=ORBIT[:-1])
    dup = deepcopy(ORBIT)
    dup[-1]["sha256"] = dup[0]["sha256"]
    with pytest.raises(ValueError, match="orbit"):
        match.prove(rows, GEOMETRY, orbit=dup)
    del rows["back"]["parts"]["nape"]
    with pytest.raises(ValueError, match="part evidence"):
        match.prove(rows, GEOMETRY, orbit=ORBIT)
    rows = readings()
    rows["side"]["parts"]["ear_r"]["intersection"] = True
    with pytest.raises(ValueError, match="invalid counts"):
        match.prove(rows, GEOMETRY, orbit=ORBIT)


def test_identical_skin_tone_does_not_hide_wrong_silhouette_or_texture():
    rgb = np.full((60, 100, 3), 145, dtype=np.uint8)
    labels = np.ones((60, 100), np.uint8)
    labels[20:50, 4:16] = 3
    rgba = np.dstack((rgb, np.full_like(labels, 255)))
    parts = {"ear_r": [4, 20, 16, 50], "eye_l": [55, 20, 85, 35]}
    clean = regions.measure(rgb, labels, rgba, labels, parts)
    assert all(row["ssim"] == row["iou"] == row["rgb"] == 1 for row in clean.values())
    actual = labels.copy()
    actual[20:50, 4:16] = 1
    actual[20:50, 20:32] = 3
    rgba[20:35:2, 55:85, :3] += 18
    result = regions.measure(rgb, labels, rgba, actual, parts)
    assert result["ear_r"]["iou"] == 0
    assert result["eye_l"]["rgb"] > 0.95 and result["eye_l"]["ssim"] < 0.95
