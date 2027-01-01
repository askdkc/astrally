"""Reference partition, signed deltas, accelerated paths and fail-closed diagnostics."""

import json
import sys

import numpy as np
import pytest
from PIL import Image, ImageChops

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
    assert report["minimum"] == 1_000_000
    assert report["registration"]["antialias_max_rgb_delta"] == {"black": 25, "white": 0}
    assert report["registration"]["line_ppm"] < score.MINIMUM
    assert report["registration"]["same_ppm"] == 0 and not report["passed"]


@pytest.fixture
def white_plate():
    image = Image.new("RGBA", (100, 100), (255, 255, 255, 0))
    image.paste((255, 255, 255, 255), (25, 20, 75, 80))
    image.paste((255, 255, 255, 48), (24, 20, 25, 80))
    return image


def _matte_delta(ideal, candidate, color):
    matte = Image.new("RGBA", ideal.size, color)
    a = Image.alpha_composite(matte, ideal).convert("RGB")
    b = Image.alpha_composite(matte, candidate).convert("RGB")
    return max(hi for _, hi in ImageChops.difference(a, b).getextrema())


def _flat_scores(tmp_path, ideal, candidate):
    reference, revision = tmp_path / "ideal.png", tmp_path / "revision.png"
    ideal.save(reference)
    candidate.save(revision)
    threshold, exact = (
        reference_report.diagnose(reference, [revision], exact=required)[0]["rounds"][0]
        for required in (False, True)
    )
    assert threshold["lispect"]["status"] == exact["lispect"]["status"] == "proved"
    assert not threshold["exact_required"] and exact["exact_required"]
    assert not exact["exact"] and not exact["passed"]
    assert threshold["registration"] == exact["registration"]
    return threshold


def test_transparent_rgb_can_fail_95_with_identical_mattes(tmp_path, white_plate):
    candidate = white_plate.copy()
    box = (1, 1, 21, 61)
    candidate.paste((245, 0, 12, 0), box)
    report = _flat_scores(tmp_path, white_plate, candidate)
    registration = report["registration"]
    assert report["minimum"] == registration["line_ppm"] == 1_000_000
    assert registration["changed_pixels"] == 1200 and registration["same_ppm"] == 880000
    assert registration["difference_box"] == list(box)
    assert all(_matte_delta(white_plate, candidate, matte) == 0 for matte in ("white", "black"))
    assert not report["passed"]


@pytest.mark.parametrize(
    ("foreground", "pixel", "white_delta", "black_delta", "passes"),
    [
        ("white", (255, 255, 255, 49), 0, 1, True),
        ("white", (255, 255, 255, 60), 0, 12, True),
        ("white", (255, 255, 255, 61), 0, 13, False),
        ("white", (255, 255, 255, 112), 0, 64, False),
        ("black", (0, 0, 0, 112), 64, 0, False),
        ("white", (0, 0, 0, 48), 48, 48, False),
    ],
    ids=["rounding", "within-95", "below-95", "dark-matte-halo", "light-matte-halo", "rgb-halo"],
)
def test_antialias_fringe_is_checked_on_both_mattes(
    tmp_path, white_plate, foreground, pixel, white_delta, black_delta, passes
):
    ideal = Image.new("RGBA", white_plate.size, foreground)
    ideal.putalpha(white_plate.getchannel("A"))
    candidate = ideal.copy()
    edge = (24, 20, 25, 80)
    candidate.paste(pixel, edge)
    report = _flat_scores(tmp_path, ideal, candidate)
    registration = report["registration"]
    assert report["minimum"] >= score.MINIMUM
    assert registration["line_detail"]["silhouette_chamfer_px"] == 0
    assert registration["antialias_max_rgb_delta"] == {"black": black_delta, "white": white_delta}
    assert registration["changed_pixels"] == 60 and registration["same_ppm"] == 994000
    assert registration["difference_box"] == list(edge) and report["passed"] is passes
    assert _matte_delta(ideal, candidate, "white") == white_delta
    assert _matte_delta(ideal, candidate, "black") == black_delta


def test_lispect_rejects_line_score_omitting_antialias(tmp_path, white_plate, monkeypatch, capsys):
    candidate = white_plate.copy()
    candidate.paste((255, 255, 255, 112), (24, 20, 25, 80))
    report = _flat_scores(tmp_path, white_plate, candidate)
    assert not report["passed"] and report["registration"]["line_ppm"] == 749019
    with pytest.raises(ValueError, match="Lispect"):
        score.prove(dict(report, passed=True), score.MINIMUM)
    # Even a self-consistent verdict and joint score cannot omit a matte measurement.
    report["registration"]["line_ppm"] = 1_000_000
    with pytest.raises(ValueError, match="Lispect"):
        score.grade(report, score.MINIMUM)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "astrally",
            "reference-score",
            str(tmp_path / "ideal.png"),
            str(tmp_path / "revision.png"),
            "--html",
        ],
    )
    assert cli.main() == 1
    html = capsys.readouterr().out
    assert "Fringe ΔRGB (black / white)" in html and "<td>64 / 0</td>" in html


def test_gateway_line_gate_rejects_antialias_halo(tmp_path, white_plate):
    art = tmp_path / "board" / "work"
    art.mkdir(parents=True)
    folder = tmp_path / "revision"
    captures = folder / "captures"
    captures.mkdir(parents=True)
    white_plate.save(art / "front.png")
    candidate = white_plate.copy()
    candidate.paste((255, 255, 255, 112), (24, 20, 25, 80))
    candidate.save(captures / "front.png")
    view = gateway.View(reference="front.png", regional_minimum=score.MINIMUM)
    result = gateway.measure(folder, {"front.png": view.model_dump()})
    scores = gateway.measurements(result)
    assert all(scores[f"{kind}.front.png"] >= score.MINIMUM for kind in ("view", "region", "rgba"))
    assert scores["line.front.png"] == 749019
    report = result["front.png"]["reference_score"]
    assert not report["passed"] and report["lispect"]["status"] == "proved"


@pytest.mark.parametrize(
    ("box", "same_ppm", "passes"),
    [((25, 25, 45, 45), 960000, True), ((0, 0, 100, 100), 0, False)],
    ids=["local", "full-frame"],
)
def test_one_code_value_color_shift_depends_on_area(tmp_path, box, same_ppm, passes):
    ideal = Image.new("RGBA", (100, 100), (128, 128, 128, 255))
    candidate = ideal.copy()
    candidate.paste((129, 128, 128, 255), box)
    report = _flat_scores(tmp_path, ideal, candidate)
    registration = report["registration"]
    assert score.MINIMUM < report["minimum"] < 1_000_000
    assert registration["line_ppm"] == 1_000_000 and registration["same_ppm"] == same_ppm
    assert registration["difference_box"] == list(box) and report["passed"] is passes
    assert all(_matte_delta(ideal, candidate, matte) == 1 for matte in ("white", "black"))


def test_lines_block_even_when_almost_all_pixels_match():
    a = Image.new("RGBA", (120, 120), "white")
    b = a.copy()
    b.paste((0, 0, 0, 255), (60, 10, 61, 110))
    report = score.grade(score.compare(a, b), 950000)
    assert report["registration"]["same_ppm"] > 990000
    assert report["registration"]["line_ppm"] == 0
    assert not report["passed"]


@pytest.mark.parametrize(
    "changed_pixel", [(71, 40, 35, 255), (70, 40, 35, 254)], ids=["rgb", "alpha"]
)
def test_ordered_layers_cover_occluded_rgb_and_alpha(tmp_path, monkeypatch, capsys, changed_pixel):
    from astrally.production import registered_layers

    ideal, bad, good = (tmp_path / name for name in ("ideal", "bad", "good"))
    for folder in (ideal, bad, good):
        folder.mkdir()
        base = sample().convert("RGBA")
        if folder == bad:
            base.putpixel((65, 54), changed_pixel)
        base.save(folder / "01-base.png")
        top = Image.new("RGBA", base.size)
        top.paste((0, 120, 240, 255), (55, 40, 90, 70))
        top.save(folder / "02-ink.png")
    result, _ = reference_report.diagnose(ideal, [good, bad])
    first, last = result["rounds"]
    assert first["passed"] and result["strongest_round"] == 1
    assert last["registration"]["exact"] and not last["exact"] and not last["passed"]
    assert last["exact_required"] and last["score_ppm"] >= score.MINIMUM
    assert last["layers"][0]["changed_pixels"] == 1
    assert last["layers"][0]["difference_box"] == [65, 54, 66, 55]
    assert last["layers"][1]["exact"] and last["lispect"]["status"] == "proved"
    for folder in (ideal, bad):
        registered_layers.composite(sorted(folder.iterdir())).save(folder.with_suffix(".png"))
    flat, _ = reference_report.diagnose(
        ideal.with_suffix(".png"), [bad.with_suffix(".png")], exact=True
    )
    assert flat["rounds"][0]["passed"] and flat["rounds"][0]["lispect"]["status"] == "proved"
    with pytest.raises(ValueError, match="Lispect"):
        score.prove(dict(last, passed=True), score.MINIMUM)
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
    from astrally.direct import review_pixels
    from astrally.production import registered_layers

    if review_pixels.library() is None:
        pytest.skip("requires the compiled Lispect review kernel")
    a, b = (sample(offset, size=(320, 280)).convert("RGBA") for offset in (0, 5))
    a.putpixel((319, 279), (1, 2, 3, 0))
    b.putpixel((319, 279), (3, 2, 1, 0))
    measured = registered_layers.measure(a, b)
    assert measured["backend"] == "lispect-cpu"
    assert measured["difference_box"][2:] == [320, 280]
    monkeypatch.setattr(review_pixels, "library", lambda: None)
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

    def archive(name, *, defect=False, stale=False, hidden=False, x=25):
        path = tmp_path / name
        back = sample()
        tile = Image.new("RGBA", (16, 20), (255, 181, 72, 255))
        if defect:
            back.putpixel((35, 45), (71, 40, 35))
        merged = back.convert("RGBA")
        if not hidden:
            merged.alpha_composite(tile, (x, 40))
        with ZipFile(path, "x") as f:
            f.writestr("mimetype", "image/openraster")
            layout = _stack(merged, (x, 40, x + 16, 60), ["ink"])
            if hidden:
                layout = layout.replace(b'name="ink"', b'name="ink" visibility="hidden"')
            f.writestr("stack.xml", layout)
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
    with pytest.raises(ValueError, match="Unsupported OpenRaster layer settings"):
        reference_report.diagnose(ideal, [archive("hidden.ora", hidden=True)])
