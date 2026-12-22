"""Frame zero is the first display sample. All ranges exclude the end."""

from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image
from test_japanimation_hybrid import args, write

from astrally.direct import event_review
from astrally.direct.events import Plan, Timeline
from astrally.movie.project import read_json, sha256

SKY = Path(__file__).resolve().parents[1] / "examples/skychime-events.json"


def test_skychime_retime_and_coverage():
    plan = Plan.model_validate(read_json(SKY))
    timeline = Timeline(plan)
    report = timeline.report()
    assert report["regular"]["frames"] == 672
    assert report["planned"]["frames"] == 1469
    assert sum(b - a for a, b in report["planned"]["gaps"]) == 3600 - 1469
    for n in [1300, 1538, 1615, 1673, 1699, 2500, 3150, 3450]:
        assert not any(a <= n < b for a, b in report["regular"]["ranges"])
        assert any(a <= n < b for a, b in report["planned"]["ranges"])
    events = [e for e in timeline.events if e["cut"] == "C10"]
    assert [e["window"] for e in events if e["kind"] == "regular"] == [[1588, 1612]]
    changes = [e for e in events if e["kind"] == "cel_change"]
    assert [e["character"] for e in changes] == ["Kanon", "Sena"]
    for e in changes:
        assert e["frame"] == 1673 and e["seconds"] == "1673/60"
        assert e["source_frame"] == 76 and e["previous"] == "rear" and e["cel"] == "profile"
        assert e["compare_frame"] == 3346
        assert e["compare_display"] == dict(displayed=True, displayed_source_frame=76)
        assert e["window"] == [1661, 1686] and e["compare_window"] == [3322, 3372]
    assert timeline.locate(1672)["source_frame"] == 75
    assert timeline.locate(1673)["source_frame"] == 76
    assert [(e["frame"], e["compare_frame"]) for e in events if e["kind"] == "edit"] == [
        (1500, 3000),
        (1538, 3075),
        (1583, 3165),
        (1615, 3230),
        (1660, 3320),
    ]
    plan.shots[12].segments[-1].stop = 109
    assert {e["frame"] for e in Timeline(plan).events if e["kind"] == "cel_change"} == {1670}


def example():
    return dict(
        ticks_per_second=24,
        fps=24,
        compare_fps=48,
        shots=[
            dict(
                id="one",
                start=8,
                end=24,
                segments=[dict(until=24, source="a", camera="wide", first=0, stop=8)],
            )
        ],
        exposures=[
            dict(source="a", character="lead", part="head", frame=i, cel=name)
            for i, name in [(0, "rear"), (3, "front"), (5, None), (6, "side")]
        ],
        cues=[dict(tick=15, kind="hold", until=18, note="Light only </script>")],
    )


def fixture(root):
    write(root / "plan.json", example())
    for folder, frames in [
        ("source/a", range(8)),
        ("final", range(8, 24)),
        ("fast", range(16, 48)),
    ]:
        (root / folder).mkdir(parents=True)
        for i in frames:
            t = i if folder == "final" else i // 2 if folder == "fast" else 8 + i * 2
            color = 255 if t >= 14 else 0
            if folder == "fast" and i == 35:
                color = 32
            pic = Image.new("RGBA", (32, 18), (color, color, color, 255))
            pic.save(root / folder / f"frame-{i:06d}.png")


def command(root, name):
    return args(
        "review-events",
        root / "plan.json",
        root / name,
        "--frames",
        root / "final",
        "--compare",
        root / "fast",
        "--sources",
        root / "source",
    )


def test_matched_clocks_do_not_dismiss_pops_or_holds(tmp_path):
    fixture(tmp_path)
    result = event_review.command(command(tmp_path, "review"))
    data = read_json(Path(result["report"]))
    assert data["inspected"] == data["planned"]
    assert data["clock_comparison"] == dict(pairs=len(data["samples"]), mismatched=[])
    assert data["luma"]["peak"]["value"] == 127.5
    assert data["compare_luma"]["peak"]["frame"] == 35
    assert data["review"] == data["director_approval"] == data["independent_review"] == "pending"
    assert {e["kind"] for e in data["events"]} == {
        "regular",
        "cel_change",
        "exit",
        "reentry",
        "hold",
    }
    jump = next(row for row in data["samples"] if row["frame"] == 14)
    assert jump["source_frame"] == 3 and jump["rgba_mae"] == [255, 255, 255, 0]
    assert not jump["intentional_edit"]
    assert sha256(tmp_path / "review" / jump["original"]) == sha256(
        tmp_path / "source/a/frame-000003.png"
    )
    assert "Light only </script>" not in Path(result["viewer"]).read_text()
    with pytest.raises(FileExistsError):
        event_review.command(command(tmp_path, "review"))
    Image.new("RGBA", (32, 18), "green").save(tmp_path / "fast/frame-000028.png")
    assert event_review.command(command(tmp_path, "mismatch"))["clock_comparison"][
        "mismatched"
    ] == [14]
    (tmp_path / "final/frame-000014.png").unlink()
    with pytest.raises(ValueError, match="Missing"):
        event_review.command(command(tmp_path, "bad"))
    assert not (tmp_path / "bad").exists()


def test_fractional_clock_and_undisplayed_cel():
    plan = example()
    plan.update(ticks_per_second=24, fps="24000/1001", compare_fps="48000/1001")
    line = Timeline(Plan.model_validate(plan))
    assert Fraction(line.locate(14)["seconds"]) == Fraction(14 * 1001, 24000)
    plan["shots"][0]["segments"][0]["stop"] = 32
    plan["exposures"][2]["frame"] = 4
    line = Timeline(Plan.model_validate(plan))
    assert not next(e for e in line.events if e["kind"] == "cel_change")["displayed"]
    assert line.locate(10)["source_frame"] == 4


def test_plan_only_and_invalid_input(tmp_path):
    result = event_review.command(args("review-events", SKY, tmp_path / "out"))
    assert result["inspected"] == 0 and read_json(Path(result["report"]))["inspected"] is None
    for change in [
        dict(fps="1/0"),
        dict(compare_fps=30),
        dict(cues=[dict(tick=24, kind="sound", note="x")]),
        dict(exposures=example()["exposures"][::-1]),
    ]:
        with pytest.raises(ValueError):
            Timeline(Plan.model_validate({**example(), **change}))


def test_no_cross_gap_or_cross_cut_pulse(tmp_path):
    plan = dict(
        ticks_per_second=10,
        fps=10,
        shots=[dict(id="a", start=0, end=30), dict(id="b", start=30, end=60)],
    )
    write(tmp_path / "plan.json", plan)
    for i in range(60):
        Image.new("RGB", (18, 18), "white" if i < 30 else "black").save(
            tmp_path / f"frame-{i:06d}.png"
        )
    result = event_review.command(
        args(
            "review-events",
            tmp_path / "plan.json",
            tmp_path.parent / (tmp_path.name + "-out"),
            "--frames",
            tmp_path,
        )
    )
    data = read_json(Path(result["report"]))
    assert data["luma"]["peak"]["value"] == 0
    assert [r["frame"] for r in data["samples"] if r["previous"] is None] == [13, 28, 43]
    assert [r["frame"] for r in data["samples"] if r.get("intentional_edit")] == [30]


def test_partial_compare_bounds_and_cut_identity(tmp_path):
    plan = dict(
        ticks_per_second=120,
        fps=60,
        compare_fps=120,
        shots=[dict(id="a", start=1, end=30), dict(id="b", start=30, end=61)],
        cues=[dict(tick=t, kind="contact", note="x") for t in (1, 29, 60)],
    )
    write(tmp_path / "plan.json", plan)
    for root, stop in [("a", 31), ("b", 61)]:
        (tmp_path / root).mkdir()
        for i in range(1, stop):
            Image.new("RGB", (18, 18), "white").save(tmp_path / root / f"frame-{i:06d}.png")

    def run(folder):
        return event_review.command(
            args(
                "review-events",
                tmp_path / "plan.json",
                tmp_path / "out",
                "--frames",
                tmp_path / "a",
                "--compare",
                tmp_path / folder,
            )
        )

    with pytest.raises(ValueError, match="independent"):
        run("a")
    report = read_json(Path(run("b")["report"]))
    first, miss, last = [e for e in report["events"] if e["kind"] == "contact"]
    assert first["compare_window"][0] == 1 and last["compare_window"][1] == 61
    assert miss["cut"] == "a" and miss["sampled_cut"] == "b" and not miss["displayed"]
    assert [r["frame"] for r in report["compare_samples"]] == list(range(1, 61))


def test_continuous_hold_and_redundant_exposures():
    plan = example()
    shot = plan["shots"][0]
    shot["segments"] = [
        dict(until=end, source="a", camera="wide", first=a, stop=b, join="continuous")
        for end, a, b in [(12, 0, 2), (16, 2, 2), (24, 2, 6)]
    ]
    plan["exposures"] = plan["exposures"][:2]
    plan["exposures"][1]["frame"] = 2
    plan["exposures"].append(dict(plan["exposures"][1], frame=3))
    line = Timeline(Plan.model_validate(plan))
    assert [e["frame"] for e in line.events if e["kind"] == "cel_change"] == [12]
    assert line.locate(19)["cels"][0]["since"] == 2


def test_reference_sheet_does_not_count_as_footage(tmp_path):
    folder = tmp_path / "stills"
    folder.mkdir()
    Image.new("RGB", (120, 60), "red").save(folder / "frame-001673.jpg")
    args_ = args("review-events", SKY, tmp_path / "out", "--stills", folder)
    report = read_json(Path(event_review.command(args_)["report"]))
    assert report["inspected"] is None and report["clock_comparison"] is None
    assert report["references"]["1673"]["sha256"] == sha256(folder / "frame-001673.jpg")


@pytest.mark.parametrize("drawing", [True, False])
def test_capture_pinned_native_ids(tmp_path, drawing):
    fixture(tmp_path)
    rows = []
    for n in range(8):
        cel = 3 if n >= 3 else 0
        layers = dict(drawing=cel) if drawing else dict(layers=[dict(bone="head", cel=cel)])
        rows.append(
            dict(
                frame=n,
                kind="rig",
                sha256=sha256(tmp_path / f"source/a/frame-{n:06d}.png"),
                **layers,
            )
        )
    path = tmp_path / "take.json"
    write(path, dict(character="lead", start=0, endExclusive=8, cuts=[], frames=rows))
    plan = example()
    plan["takes"] = dict(a=dict(report=path.name, sha256=sha256(path)))
    plan.pop("exposures")
    write(tmp_path / "plan.json", plan)
    report = read_json(Path(event_review.command(command(tmp_path, "out"))["report"]))
    (change,) = [e for e in report["events"] if e["kind"] == "cel_change"]
    assert (change["frame"], change["part"], change["cel"]) == (
        14,
        "drawing" if drawing else "head",
        "3",
    )
    Image.new("RGB", (32, 18), "green").save(tmp_path / "source/a/frame-000003.png")
    with pytest.raises(ValueError, match="Changed source frame"):
        event_review.command(command(tmp_path, "changed"))
    path.write_text("{}")
    with pytest.raises(ValueError, match="Changed source report"):
        event_review.command(command(tmp_path, "bad"))


def test_compare_clock_sees_a_cel_skipped_at_primary_rate(tmp_path):
    plan = dict(
        ticks_per_second=240, fps=60, compare_fps=120,
        shots=[dict(id="cut", start=0, end=12, segments=[
            dict(until=12, source="turn", camera="arc", first=0, stop=12),
        ])],
        exposures=[
            dict(source="turn", character="lead", part="head", frame=n, cel=cel)
            for n, cel in [(0, "A"), (2, "B"), (4, "A")]
        ],
    )
    write(tmp_path / "plan.json", plan)
    for folder, colors in [("slow", [0, 0, 0]), ("fast", [0, 255, 0, 0, 0, 0])]:
        root = tmp_path / folder
        root.mkdir()
        for i, color in enumerate(colors):
            Image.new("RGB", (8, 8), (color, color, color)).save(root / f"frame-{i:06d}.png")
    result = event_review.command(args(
        "review-events", tmp_path / "plan.json", tmp_path / "out",
        "--frames", tmp_path / "slow", "--compare", tmp_path / "fast",
    ))
    data = read_json(Path(result["report"]))
    event = next(e for e in data["events"] if e.get("cel") == "B")
    assert not event["displayed"] and event["displayed_source_frame"] == 4
    assert event["compare_display"] == dict(displayed=True, displayed_source_frame=2)
    assert data["clock_comparison"] == dict(pairs=3, mismatched=[])
    slow = data["samples"][1]
    fast = data["compare_samples"][1]
    assert (slow["seconds"], slow["source_frame"], slow["cels"][0]["cel"]) == ("1/60", 4, "A")
    assert (fast["seconds"], fast["source_frame"], fast["cels"][0]["cel"]) == ("1/120", 2, "B")
    assert fast["cels"][0]["since"] == 2
    assert (fast["cut"], fast["source"], fast["camera"]) == ("cut", "turn", "arc")


def test_scan_all_keeps_only_event_media_and_detects_unsampled_damage(tmp_path):
    fixture(tmp_path)
    sparse = event_review.review(command(tmp_path, "sparse"))
    uncovered = next(a for a, _ in sparse["planned"]["gaps"])
    assert uncovered not in {row["frame"] for row in sparse["samples"]}
    full = command(tmp_path, "full")
    full.scan_all = True
    data = event_review.review(full)
    assert data["inspected"]["frames"] == data["planned"]["total"]
    assert data["inspected"]["gaps"] == []
    assert "picture" not in next(row for row in data["samples"] if row["frame"] == uncovered)
    assert len(list((tmp_path / "full").glob("edit-*.png"))) == data["planned"]["frames"]
    assert data["clock_comparison"]["pairs"] == data["inspected"]["frames"]
    Image.new("RGBA", (32, 18), "green").save(tmp_path / "fast" / f"frame-{uncovered * 2:06d}.png")
    bad = command(tmp_path, "bad-all")
    bad.scan_all = True
    assert event_review.command(bad)["clock_comparison"]["mismatched"] == [uncovered]
    (tmp_path / "final" / f"frame-{uncovered:06d}.png").unlink()
    missing = command(tmp_path, "missing-all")
    missing.scan_all = True
    with pytest.raises(ValueError, match="Missing"):
        event_review.review(missing)
    assert not (tmp_path / "missing-all").exists()


def test_scan_report_hashes_the_exact_bytes_it_decodes(tmp_path, monkeypatch):
    fixture(tmp_path)
    ordinary = event_review.review(command(tmp_path, "ordinary"))
    n = ordinary["planned"]["gaps"][0][0]
    source = tmp_path / "final" / f"frame-{n:06d}.png"
    original = source.read_bytes()
    replacement = tmp_path / "other-pixels.png"
    Image.new("RGBA", (32, 18), "green").save(replacement)
    alternate = replacement.read_bytes()
    orig_open = Image.open
    attacks = 0

    def changed_while_opened(fp, *a, **kw):
        nonlocal attacks
        if isinstance(fp, Path) and fp == source:
            attacks += 1
            source.write_bytes(alternate)
            try:
                im = orig_open(fp, *a, **kw)
                im.load()
                return im
            finally:
                source.write_bytes(original)
        return orig_open(fp, *a, **kw)

    monkeypatch.setattr(Image, "open", changed_while_opened)
    full = command(tmp_path, "pixels")
    full.scan_all = True
    report = event_review.review(full)
    assert report["inputs"][str(source)] == sha256(source)
    assert report["clock_comparison"]["mismatched"] == []
    assert attacks == 0
