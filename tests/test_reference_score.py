"""Reference partition, signed deltas, accelerated paths and fail-closed diagnostics."""

import json
import sys

import numpy as np
import pytest
from PIL import Image

from astrally import cli
from astrally.direct import reference_kernel
from astrally.production import _reference_regions as regions
from astrally.production import gateway, host_policy, reference_report
from astrally.production import reference_score as score


def sample(offset=0, level=70, size=(160, 136)):
    im = Image.new("RGB", size, (245, 245, 245))
    im.paste((level, 40, 35), (25 + offset, 24, 120 + offset, 112))
    return im


def test_self_and_offsets():
    ideal = sample()
    same = score.compare(ideal, ideal)
    assert same["overall"] == pytest.approx(100)
    assert same["minimum"] == 1_000_000
    moved = score.compare(ideal, sample(8))
    assert moved["minimum"] < 950000
    part = next(row for row in moved["regions"] if not row["plain"])
    assert part["left"] == part["right"] == 8 and part["shape"] < 90
    assert [r["id"] for r in moved["regions"]] == [r["id"] for r in same["regions"]]
    changed = score.compare(ideal, sample(level=90))
    assert changed["minimum"] < 950000
    assert any(r["red"] > 0 and r["color"] < 95 for r in changed["regions"])
    with pytest.raises(ValueError, match="dimensions"):
        score.compare(ideal, ideal.crop((0, 0, 10, 10)))


def test_native_and_portable_agree(monkeypatch):
    if reference_kernel.library() is None:
        pytest.skip("C++ compiler unavailable")
    rgb = np.asarray(sample())
    other = np.asarray(sample(3, 74))
    actual = score.Reference(rgb, 1).compare(other)
    monkeypatch.setattr(reference_kernel, "library", lambda: None)
    assert score.Reference(rgb, 1).compare(other) == actual


@pytest.mark.parametrize("patch", [(0, 0, 8, 4), (65, 54, 74, 58), (150, 122, 160, 136)])
def test_local_color_matches_full_frame(patch, monkeypatch):
    chart = sample()
    ref = score.Reference(np.asarray(chart), 1)
    chart.paste(tuple(n - 4 for n in chart.getpixel(patch[:2])), patch)
    rgb = np.asarray(chart)
    local = ref.compare(rgb)
    if reference_kernel.library():
        assert ref._local_color(rgb) is not None
    monkeypatch.setattr(ref, "_local_color", lambda rgb: None)
    full = ref.compare(rgb)
    assert full["minimum"] == local["minimum"] < 1_000_000
    for a, b in zip(full["regions"], local["regions"], strict=True):
        for key in a:
            if isinstance(a[key], float):
                assert a[key] == pytest.approx(b[key], abs=1e-10)
            else:
                assert a[key] == b[key]


def test_odd_dimensions_and_matte():
    rgb = np.arange(801 * 17 * 3, dtype=np.uint8).reshape(801, 17, 3)
    actual, factor = regions.shrink(rgb)
    padded = np.pad(rgb, ((0, 1), (0, 1), (0, 0)), "edge")
    assert factor == 2
    np.testing.assert_array_equal(actual, padded.reshape(401, 2, 9, 2, 3).mean((1, 3)))
    clear = Image.new("RGBA", (80, 90), (10, 20, 30, 0))
    assert score.compare(clear, Image.new("RGB", clear.size, "white"))["minimum"] == 1_000_000


def test_lispect_checks_worst_measurement():
    report = dict(regions=[dict(shape=100.0, color=94.99999)], minimum=949999)
    with pytest.raises(ValueError, match="Missing registered"):
        score.prove(report, 950000)
    image = sample()
    report["registration"] = score.compare(image, image)["registration"]
    assert score.grade(report, 950000)["lispect"]["status"] == "proved"
    with pytest.raises(ValueError, match="Lispect"):
        score.prove(dict(report, minimum=1_000_000, score_ppm=1_000_000, passed=True), 950000)
    with pytest.raises(ValueError, match="evidence"):
        score.prove(dict(report, regions=[]), 950000)


def test_cli_score_map_and_last_round(tmp_path, monkeypatch, capsys):
    ideal = tmp_path / "ideal.png"
    bad = tmp_path / "<bad>.png"
    sample().save(ideal)
    sample(10).save(bad)
    args = ["astrally", "reference-score", str(ideal), str(ideal), str(bad)]
    monkeypatch.setattr(sys, "argv", args)
    assert cli.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["strongest_round"] == 1 and not result["art_approved"]
    assert result["rounds"][-1]["lispect"]["status"] == "proved"
    monkeypatch.setattr(sys, "argv", args + ["--html"])
    assert cli.main() == 1
    html = capsys.readouterr().out
    assert html.count("data:image/png;base64,") == 8 and "&lt;bad&gt;" in html
    assert "<bad>" not in html
    with pytest.raises(ValueError, match="one to ten"):
        reference_report.diagnose(ideal, [bad] * 11)


def test_diagnostic_enforces_all_paths(tmp_path, monkeypatch, capsys):
    paths = [tmp_path / f"{x}.png" for x in range(3)]

    def deny(inputs):
        assert inputs[1:] == paths
        raise ValueError("protected")

    monkeypatch.setattr(host_policy, "enforce", deny)
    monkeypatch.setattr(sys, "argv", ["astrally", "reference-score", *map(str, paths)])
    assert cli.main() == 2
    assert "protected" in capsys.readouterr().err


def test_each_region_threshold_owned_by_host():
    from types import SimpleNamespace

    plan = SimpleNamespace(
        views={"front": gateway.View(reference="front.png", regional_minimum=950000)},
        references={},
        studio=None,
    )
    checks = gateway.requirements(plan, {"first": {"editable": 1}})["first"]
    assert checks["region.front"] == checks["view.front"] == 950000
    with pytest.raises(ValueError, match="belong"):
        gateway.requirements(plan, {"first": {"region.front": 1}})


def test_invisible_single_pixel_and_exact_rounding():
    # Over a million pixels: 99.9999% is still not exact.
    from astrally.production import registered_layers

    a = Image.new("RGBA", (1300, 800), (0, 0, 0, 0))
    b = a.copy()
    b.putpixel((1200, 750), (1, 0, 0, 0))
    result = registered_layers.measure(a, b)
    assert result["line_ppm"] == 1_000_000
    assert result["same_ppm"] == 999999 and not result["exact"]
    assert result["difference_box"] == [1200, 750, 1201, 751]
    report = dict(minimum=1000000, regions=[dict(shape=100, color=100)], registration=result)
    assert not score.grade(report, 950000, exact=True)["passed"]
    result["same_ppm"] = 1_000_000
    with pytest.raises(ValueError, match="Lispect"):
        score.grade(report, 950000, exact=True)


def test_same_white_matte_but_alpha_is_wrong():
    a = Image.new("RGBA", (80, 80), "white")
    b = Image.new("RGBA", a.size, (255, 255, 255, 230))
    report = score.grade(score.compare(a, b), 950000)
    assert report["registration"]["line_ppm"] == report["minimum"] == 1000000
    assert report["registration"]["same_ppm"] == 0 and not report["passed"]


def test_lines_block_even_when_almost_all_pixels_match():
    a = Image.new("RGBA", (120, 120), "white")
    b = a.copy()
    b.paste((0, 0, 0, 255), (60, 10, 61, 110))
    report = score.grade(score.compare(a, b), 950000)
    assert report["registration"]["same_ppm"] > 990000
    assert report["registration"]["line_ppm"] == 0
    assert not report["passed"]


def test_ordered_layers_cover_occluded_rgb_and_alpha(tmp_path, monkeypatch, capsys):
    ideal, bad, good = (tmp_path / name for name in ("ideal", "bad", "good"))
    for folder in (ideal, bad, good):
        folder.mkdir()
        base = sample().convert("RGBA")
        if folder == bad:
            base.putpixel((65, 54), (71, 40, 35, 255))
        base.save(folder / "01-base.png")
        top = Image.new("RGBA", base.size)
        top.paste((0, 120, 240, 255), (55, 40, 90, 70))
        top.save(folder / "02-ink.png")
    result, _ = reference_report.diagnose(ideal, [good, bad])
    first, last = result["rounds"]
    assert first["passed"] and result["strongest_round"] == 1
    assert last["registration"]["exact"] and not last["exact"] and not last["passed"]
    assert last["layers"][0]["difference_box"] == [65, 54, 66, 55]
    assert last["layers"][1]["exact"] and last["lispect"]["status"] == "proved"
    monkeypatch.setattr(
        sys, "argv", ["astrally", "reference-score", str(ideal), str(bad), "--html"]
    )
    assert cli.main() == 1
    html = capsys.readouterr().out
    assert "50% overlay" in html and "Inspect 01-base.png" in html
    assert "01-base.png" in html and "Revise" in html and "Composite" in html
    (bad / "02-ink.png").rename(bad / "00-ink.png")
    with pytest.raises(ValueError, match="same layer names"):
        reference_report.diagnose(ideal, [bad])


def test_stack_dimensions_and_format(tmp_path):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        sample().convert("RGBA").save(tmp_path / folder / "layer.png")
    for im in (sample(), sample().convert("RGBA").crop((0, 0, 100, 80))):
        im.save(tmp_path / "b/layer.png")
        with pytest.raises(ValueError, match="RGBA PNG layer"):
            reference_report.diagnose(tmp_path / "a", [tmp_path / "b"])


def test_backend_equality(monkeypatch):
    from astrally.production import opencv_accel, registered_layers

    a, b = sample(), sample(5)
    measured = registered_layers.measure(a, b)
    if opencv_accel._library() is not None:
        assert measured["backend"] == "opencv-cpu"
    monkeypatch.setattr(opencv_accel, "_library", lambda: None)
    assert registered_layers.measure(a, b) == dict(measured, backend="numpy")


def test_line_window_is_equivalent_and_does_not_skip_ink():
    from astrally.production import line_detail, registered_layers

    base = sample().convert("RGBA")
    for box in ((55, 54, 70, 60), (23, 49, 27, 58), (0, 0, 5, 6)):
        b = base.copy()
        b.paste((73, 41, 35, 255), box)
        report = registered_layers.measure(base, b)
        if box[0] == 55:
            assert report["line_detail"]["unchanged_ink_window"]
        else:
            assert "unchanged_ink_window" not in report["line_detail"]
        assert report["line_detail"]["score"] == line_detail.measure_lines(base, b, "cpu")["score"]


def test_lispect_requires_layer_coverage_and_correct_verdict():
    a = sample()
    report = score.compare(a, a)
    report["layers"] = [dict(report["registration"], name=k) for k in ("paint", "ink")]
    score.grade(report, 950000, layer_order=["paint", "ink"])
    with pytest.raises(ValueError, match="reordered"):
        score.prove(dict(report, layers=report["layers"][::-1]), 950000)
    with pytest.raises(ValueError, match="Incomplete"):
        score.prove(dict(report, layers=report["layers"][:1]), 950000)
    with pytest.raises(ValueError, match="Lispect"):
        score.prove(dict(report, passed=False), 950000)


def test_astrally_openraster_crops_and_merged_evidence(tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    from astrally.production.mouth_layer import _stack

    def archive(name, *, defect=False, stale=False, x=25):
        path = tmp_path / name
        back = sample()
        tile = Image.new("RGBA", (16, 20), (255, 181, 72, 255))
        if defect:
            back.putpixel((35, 45), (71, 40, 35))
        merged = back.convert("RGBA")
        merged.alpha_composite(tile, (x, 40))
        with ZipFile(path, "x") as f:
            f.writestr("mimetype", "image/openraster")
            f.writestr("stack.xml", _stack(merged, (x, 40, x + 16, 60), ["ink"]))
            for key, im in (
                ("data/base.png", back),
                ("data/ink.png", tile),
                ("mergedimage.png", back if stale else merged),
            ):
                buf = BytesIO()
                im.save(buf, "PNG")
                f.writestr(key, buf.getvalue())
        return path

    ideal = archive("ideal.ora")
    defect = archive("defect.ora", defect=True)
    result, _ = reference_report.diagnose(ideal, [ideal, defect])
    first, last = result["rounds"]
    assert first["exact"] and first["passed"]
    assert last["registration"]["exact"] and not last["passed"]
    assert last["layer_order"] == ["Underdrawing", "ink"]
    assert last["layers"][0]["difference_box"] == [35, 45, 36, 46]
    assert last["layers"][1]["placement"] == [25, 40, 16, 20]
    with pytest.raises(ValueError, match="Stale OpenRaster"):
        reference_report.diagnose(ideal, [archive("stale.ora", stale=True)])
    with pytest.raises(ValueError, match="position"):
        reference_report.diagnose(ideal, [archive("moved.ora", x=24)])
