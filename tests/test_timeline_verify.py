"""Mutation checks for the source interpreter, generator, trace and symbolic proof."""

import json
import os
import shutil
import sys
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from astrally.cli import main
from astrally.direct import event_proof, event_review
from astrally.direct.events import Plan, Timeline
from astrally.direct.verify import MismatchError, verify
from astrally.finish.storage import write
from astrally.movie.project import read_json, sha256

SKY = Path(__file__).resolve().parents[1] / "examples/skychime-events.json"
LISPECT = os.getenv("LISPECT") or shutil.which("lispect")


@pytest.fixture
def edit(tmp_path):
    path = tmp_path / "plan.json"
    write(
        path,
        dict(
            ticks_per_second=240,
            fps=60,
            compare_fps=120,
            shots=[
                dict(
                    id="A",
                    start=1,
                    end=21,
                    segments=[
                        dict(until=9, source="a", camera="arc", first=0, stop=8),
                        dict(
                            until=13, source="a", camera="arc", first=8, stop=8, join="continuous"
                        ),
                        dict(
                            until=21, source="a", camera="arc", first=8, stop=12, join="continuous"
                        ),
                    ],
                ),
                dict(id="B", start=21, end=29),
            ],
            exposures=[
                dict(source="a", character="lead", part="head", frame=n, cel=cel)
                for n, cel in [(0, "A"), (1, "B"), (2, None), (3, "A"), (4, "A"), (8, "C")]
            ],
            cues=[dict(kind="sound", tick=t, note="cue") for t in (3, 20, 28)],
        ),
    )
    return path


def test_skychime_saved_evidence(tmp_path):
    out = tmp_path / "verified"
    result = verify(SKY, out=out)
    assert [(c["fps"], c["frames"], c["mapped"]) for c in result["clocks"]] == [
        ("60", 3600, 200),
        ("120", 7200, 400),
    ]
    assert len(result["unmapped_shots"]) == 27
    assert {
        (e["character"], e["frame"], e["compare_frame"], e["source_frame"])
        for e in result["changes"]
    } == {("Kanon", 1673, 3346, 76), ("Sena", 1673, 3346, 76)}
    assert result["proof"]["status"] == "not_run"
    assert result["proof"]["program_sha256"] == sha256(out / "timeline.lisp")
    saved = read_json(out / "report.json")
    assert saved["plan_sha256"] == sha256(SKY)
    assert verify(SKY, trace=out / "trace.jsonl")["trace_sha256"] == saved["generated_trace_sha256"]
    with pytest.raises(FileExistsError):
        verify(SKY, out=out)


@pytest.mark.parametrize("compare", [False, True])
def test_absolute_sample_bounds(edit, compare):
    timeline = Timeline(Plan.model_validate(read_json(edit)))
    end = 15 if compare else 8
    for n in (0, end, -1, 1.5, True):
        with pytest.raises(ValueError, match="integer frame"):
            timeline.locate(n, compare=compare)
    for n in (1, end - 1):
        assert timeline.locate(n, compare=compare)["frame"] == n


def test_fractional_clock_skips_and_holds(edit, tmp_path):
    out = tmp_path / "result"
    result = verify(edit, out=out)
    first, exit_, reentry, hold = result["changes"]
    assert first["displayed"] is False and first["compare_display"]["displayed"] is True
    assert exit_["kind"] == "exit" and reentry["kind"] == "reentry"
    assert hold["frame"] == 3 and hold["source_frame"] == 8
    assert result["sound_cues"] == 3
    data = read_json(edit)
    data.update(fps="24000/1001", compare_fps="48000/1001", ticks_per_second=96)
    write(edit, data)
    assert verify(edit)["clocks"][0]["fps"] == "24000/1001"


@pytest.mark.usefixtures("standalone_install")
def test_cli_detects_early_source_in_generator(monkeypatch, capsys, tmp_path):
    original = Timeline.locate

    def early(self, frame, *, compare=False):
        row = original(self, frame, compare=compare)
        if frame == 1672 and not compare:
            row["source_frame"] = 76
        return row

    monkeypatch.setattr(Timeline, "locate", early)
    out = tmp_path / "rejected"
    monkeypatch.setattr(sys, "argv", ["astrally", "--json", "verify", str(SKY), "--out", str(out)])
    assert main() == 1
    assert json.loads(capsys.readouterr().out)["counterexample"] == dict(
        property="source_frame",
        expected=75,
        actual=76,
        origin="timeline",
        shot="C10",
        frame=1672,
        fps="60",
    )
    assert not out.exists()


def test_sound_cue_drift(edit, monkeypatch):
    original = Timeline.add

    def shifted(self, tick, kind, **fields):
        original(self, tick, kind, **fields)
        if kind == "sound":
            self.events[-1]["compare_frame"] += 1

    monkeypatch.setattr(Timeline, "add", shifted)
    with pytest.raises(MismatchError, match="compare_frame"):
        verify(edit)


@pytest.mark.parametrize(
    "change",
    [
        "cut",
        "frame",
        "seconds",
        "camera",
        "source",
        "source_frame",
        "source_frames_per_tick",
        "cels",
        "since",
        "fps",
        "missing",
        "duplicate",
        "extra",
        "truncated",
        "bool",
        "duplicate-key",
    ],
)
def test_reject_trace_mutations(edit, tmp_path, change):
    out = tmp_path / "good"
    verify(edit, out=out)
    lines = (out / "trace.jsonl").read_text().splitlines()
    # The first comparison sample has no corresponding frame on the primary clock.
    row = json.loads(lines[7])
    if change == "missing":
        lines.pop(7)
    elif change == "duplicate":
        lines.insert(7, lines[7])
    elif change == "extra":
        lines.append(lines[-1])
    elif change == "truncated":
        lines.pop()
    elif change == "duplicate-key":
        lines[7] = '{"frame":0,' + lines[7][1:]
    else:
        if change == "since":
            row["cels"][0]["since"] = True
        elif change == "bool":
            row["frame"] = True
        elif change == "cels":
            row["cels"][0]["cel"] = "X"
        else:
            row[change] = "wrong"
        lines[7] = json.dumps(row)
    bad = tmp_path / "bad.jsonl"
    bad.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="trace"):
        verify(edit, trace=bad, out=tmp_path / "rejected")
    assert not (tmp_path / "rejected").exists()


@pytest.mark.parametrize("drawing", [True, False])
def test_native_report_independent_of_capture(edit, tmp_path, monkeypatch, drawing):
    data = read_json(edit)
    data.pop("exposures")
    native = tmp_path / "take.json"
    rows = []
    for n in range(12):
        layers = (
            dict(drawing=n)
            if drawing
            else dict(
                layers=[dict(bone="head", cel=n), *([dict(bone="arm", cel=3)] if n == 3 else [])]
            )
        )
        rows.append(dict(frame=n, kind="rig", sha256="0" * 64, **layers))
    write(native, dict(frames=rows, start=0, endExclusive=12, cuts=[], character="lead"))
    data["takes"] = dict(a=dict(report=native.name, sha256=sha256(native)))
    write(edit, data)
    assert verify(edit)["changes"]
    original = event_review.capture

    def wrong_cel(plan, root):
        original(plan, root)
        for key in plan.exposures:
            if key.frame == 3:
                key.cel = "wrong"

    monkeypatch.setattr(event_review, "capture", wrong_cel)
    with pytest.raises(MismatchError, match="cels"):
        verify(edit)
    native.write_text("{}")
    with pytest.raises(ValueError, match="Changed source"):
        verify(edit)


def test_missing_or_incomplete_proof_never_published(edit, tmp_path, monkeypatch):
    out = tmp_path / "reject"
    with pytest.raises(FileNotFoundError):
        verify(edit, out=out, lispect=str(tmp_path / "absent"))
    assert not out.exists()
    monkeypatch.setattr(
        event_proof.lispect.subprocess,
        "run",
        lambda *a, **kw: CompletedProcess(
            [], 0, stdout='{"ok": true, "theorems": 1, "obligations": 1}'
        ),
    )
    with pytest.raises(ValueError, match="Incomplete"):
        verify(edit, out=out, lispect="lispect")
    assert not out.exists()


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_real_lispect_and_bad_boundary(tmp_path):
    out = tmp_path / "verified"
    proof = verify(SKY, out=out, lispect=LISPECT)["proof"]
    assert proof["status"] == "proved" and proof["theorems"] == proof["generated"]
    code = (out / "timeline.lisp").read_text()
    assert "(>= n 3346)" in code
    with pytest.raises(ValueError, match="n=1672"):
        event_proof.prove(code.replace("(>= n 1673)", "(>= n 1672)"), proof["generated"], LISPECT)


@pytest.mark.parametrize("scan_all", [False, True])
def test_saved_review_windows_and_between_frame_mutation(edit, tmp_path, scan_all):
    from argparse import Namespace

    from PIL import Image

    data = read_json(edit)
    data["shots"][1]["end"] = 400
    write(edit, data)
    frames, fast = tmp_path / "primary", tmp_path / "fast"
    for root, stop in ((frames, 100), (fast, 200)):
        root.mkdir()
        for i in range(1, stop):
            Image.new("RGB", (8, 8)).save(root / f"frame-{i:06d}.png")
    out = tmp_path / "review"
    event_review.review(
        Namespace(
            plan=edit,
            out=out,
            frames=frames,
            compare=fast,
            sources=None,
            stills=None,
            scan_all=scan_all,
        )
    )
    path = out / "report.json"
    saved = read_json(path)
    result = verify(edit, review=path)
    assert 0 < result["clocks"][0]["review_samples"] == len(saved["samples"])
    assert result["clocks"][1]["review_samples"] == len(saved["compare_samples"])
    if scan_all:
        assert (len(saved["samples"]), len(saved["compare_samples"])) == (99, 199)
        gap = saved["planned"]["gaps"][0][0]
        row = next(item for item in saved["samples"] if item["frame"] == gap)
        original = row["seconds"]
        row["seconds"] = "wrong"
        write(path, saved)
        with pytest.raises(MismatchError, match="seconds"):
            verify(edit, review=path)
        row["seconds"] = original
    else:
        assert len(saved["samples"]) < 99 and len(saved["compare_samples"]) < 199
    saved["compare_samples"][0]["cels"][0]["cel"] = "wrong"
    write(path, saved)
    with pytest.raises(MismatchError) as error:
        verify(edit, review=path)
    assert error.value.witness["origin"] == "review"
    assert error.value.witness["fps"] == "120"
    saved["compare_samples"].pop()
    write(path, saved)
    with pytest.raises(MismatchError, match="compare_samples"):
        verify(edit, review=path)
    saved["plan_sha256"] = "0" * 64
    write(path, saved)
    with pytest.raises(MismatchError, match="plan_sha256"):
        verify(edit, review=path)


def test_single_clock_plan_only_review_and_unobserved_end_cue(tmp_path):
    from argparse import Namespace

    path = tmp_path / "plan.json"
    write(
        path,
        dict(
            ticks_per_second=240,
            fps=60,
            shots=[dict(id="one", start=1, end=10), dict(id="two", start=10, end=14)],
            cues=[
                dict(kind="landing", tick=9, note="touch"),
                dict(kind="sound", tick=13, note="sound"),
            ],
        ),
    )
    out = tmp_path / "review"
    event_review.review(
        Namespace(plan=path, out=out, frames=None, compare=None, sources=None, stills=None)
    )
    result = verify(path, review=out / "report.json", out=tmp_path / "verified")
    assert result["clocks"][0]["review_samples"] == 0
    events = read_json(Path(result["report"]))["events"]
    assert next(e for e in events if e["kind"] == "landing")["sampled_cut"] == "two"
    assert next(e for e in events if e["kind"] == "sound")["displayed"] is False


def uniform_plan(count):
    return dict(
        ticks_per_second=240,
        fps=60,
        shots=[
            dict(
                id="long",
                start=0,
                end=4 * count,
                segments=[dict(first=0, stop=count, until=4 * count, camera="arc", source="a")],
            )
        ],
        exposures=[
            dict(frame=n, source="a", character="lead", part="drawing", cel=str(n))
            for n in (0, count // 2)
        ],
    )


def test_dense_and_sparse_use_same_universal_law(tmp_path):
    path = tmp_path / "uniform.json"
    plan = uniform_plan(1800)
    write(path, plan)
    sparse = verify(path, out=tmp_path / "sparse")
    plan["exposures"] = [dict(plan["exposures"][0], frame=n, cel=str(n)) for n in range(1800)]
    write(path, plan)
    dense = verify(path, out=tmp_path / "dense")
    assert sparse["proof"] == dense["proof"]
    assert sparse["proof"]["generated"] == 1
    assert sparse["generated_trace_sha256"] != dense["generated_trace_sha256"]
    assert len(dense["changes"]) == 1799
    assert [e["frame"] for e in dense["changes"]] == list(range(1, 1800))
    with pytest.raises(MismatchError, match="cels"):
        verify(path, trace=tmp_path / "sparse" / "trace.jsonl")


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_unwritten_boundary_is_proved(tmp_path):
    path = tmp_path / "uniform.json"
    write(path, uniform_plan(1800))
    out = tmp_path / "verified"
    proof = verify(path, out=out, lispect=LISPECT)["proof"]
    assert proof["exposure_boundaries"] == dict(authored=1, covered=1799)
    code = (out / "timeline.lisp").read_text()
    # Delay only k=1234. The plan contains just one authored transition at k=900.
    broken = code.replace("(>= n (+ 0 (*", "(>= n (+ (if (= k 1234) 1 0) (*")
    assert code != broken
    with pytest.raises(ValueError, match="k=1234"):
        event_proof.prove(broken, proof["generated"], LISPECT)


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_batch_tail_retime_and_cue_end(tmp_path):
    path = tmp_path / "mixed.json"
    plan = uniform_plan(100)
    plan["shots"][0]["segments"][0]["stop"] = 130
    plan["exposures"] = [dict(plan["exposures"][0], frame=n, cel=str(n)) for n in range(130)]
    plan["cues"] = [dict(tick=n, kind="sound", note="step", until=n + 1) for n in range(81)]
    write(path, plan)
    out = tmp_path / "mixed"
    proof = verify(path, out=out, lispect=LISPECT)["proof"]
    assert proof["exposure_boundaries"] == dict(authored=129, covered=129)
    code = (out / "timeline.lisp").read_text()
    assert "(>= r 129)" in code and "(>= (* n 4) 81)" in code
    broken = code.replace("(>= r 129)", "(>= r 128)")
    with pytest.raises(ValueError, match="n=99"):
        event_proof.prove(broken, proof["generated"], LISPECT)
    broken = code.replace("(>= (* n 4) 81)", "(>= (* n 4) 80)")
    with pytest.raises(ValueError, match="n=20"):
        event_proof.prove(broken, proof["generated"], LISPECT)


@pytest.mark.parametrize("clock", [True, False])
def test_i64_wrap_never_certified(tmp_path, clock):
    path = tmp_path / "overflow.json"
    plan = uniform_plan(16)
    if clock:
        plan["ticks_per_second"] = (1 << 63) * 60
    else:
        plan["shots"][0]["segments"][0]["stop"] = 1 << 60
    write(path, plan)
    with pytest.raises(ValueError, match="i64 .* overflow"):
        verify(path, out=tmp_path / "reject")
    assert not (tmp_path / "reject").exists()


def test_truncated_obligations_fail_even_with_correct_theorem_count(monkeypatch):
    monkeypatch.setattr(
        event_proof.lispect.subprocess,
        "run",
        lambda *a, **kw: CompletedProcess([], 0, stdout='{"ok":true,"theorems":1,"obligations":2}'),
    )
    with pytest.raises(ValueError, match="Incomplete"):
        event_proof.prove(
            "(defthm sample ((n i64)) (requires (> n 0)) (= n (/ n 1)))", 1, "lispect"
        )


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_aligned_offset_and_stride_on_both_clocks(tmp_path):
    path = tmp_path / "offset.json"
    plan = uniform_plan(16)
    plan["compare_fps"] = 120
    shot = plan["shots"][0]
    shot.update(start=40, end=168)
    shot["segments"][0].update(first=5, stop=21, until=168)
    write(path, plan)
    result = verify(path, lispect=LISPECT)
    assert result["proof"]["exposure_boundaries"] == dict(authored=2, covered=30)
    (change,) = result["changes"]
    assert (change["frame"], change["compare_frame"]) == (16, 32)
