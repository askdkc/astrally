"""Cross-check the actual finish kernel, its portable fallback and the Lispect proof."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from astrally.direct import host_cache
from astrally.finish import composite, counts, render

LISPECT = os.getenv("LISPECT") or shutil.which("lispect")


def reference(frame, half):
    rgb = frame[..., :3]
    return int(np.any((rgb < 0) | (rgb > 1), axis=-1).sum()), int((half[..., 3] < 1).sum())


@pytest.fixture(params=["numpy", "native"])
def count(request, monkeypatch):
    if request.param == "numpy":
        monkeypatch.setattr(counts, "_kernel", lambda: None)
    elif not shutil.which("c++"):
        pytest.skip("No C++ compiler")
    else:
        assert counts._kernel() is not None
    return counts.count_pixels


def test_all_finite_half_words(count):
    words = np.arange(65536, dtype=np.uint16).view(np.float16)
    finite = words[np.isfinite(words)]
    assert len(finite) == 63488
    for channel in range(4):
        # Separate positives and negatives so aggregate counts cannot hide swaps.
        flagged = finite < 1 if channel == 3 else (finite < 0) | (finite > 1)
        for group in (finite[flagged], finite[~flagged]):
            frame = np.ones((1, group.size, 4), dtype=np.float32)
            frame[0, :, channel] = group
            half = frame.astype("e")
            assert count(frame, half) == reference(frame, half)


def test_rounding_and_overlapping_flags(count):
    # A tiny negative and a value just above one disappear in the stored RGB.
    # The alpha just below one becomes opaque in the stored image.
    below = np.nextafter(np.float32(1), np.float32(0))
    above = np.nextafter(np.float32(1), np.float32(2))
    tiny = np.nextafter(np.float32(0), np.float32(1))
    frame = np.array(
        [[[-0.0, 1, tiny, below], [-tiny, 0, 0, 1], [0, above, 0, 1], [-1, 2, 3, 0.5]]],
        dtype="f",
    )
    half = frame.astype("e")
    assert count(frame, half) == (3, 1)
    for i in range(frame.shape[1]):
        part = frame[:, i : i + 1]
        assert count(part, part.astype("e")) == reference(part, part.astype("e"))


def test_views_and_tail(count):
    rng = np.random.default_rng(7)
    for n in (0, 1, 15, 16, 17, 1025):
        frame = np.ndarray((3, n, 4), "f", buffer=bytearray(3 * n * 16 + 1), offset=1)
        frame[:] = rng.uniform(-0.1, 1.3, frame.shape)
        frame.flags.writeable = False
        half = frame.astype("e")
        for view in (frame, frame[:, ::-1], frame.transpose(1, 0, 2), frame.astype(">f4")):
            rounded = view.astype("e")
            assert count(view, rounded) == reference(view, rounded)
        assert count(frame, half[:, ::-1]) == reference(frame, half[:, ::-1])


def test_layout_and_kernel_error(monkeypatch):
    frame = np.ones((1, 2, 4), dtype="f")
    half = frame.astype("e")
    monkeypatch.setattr(counts, "_kernel", lambda: lambda *_: 2**64 - 1)
    with pytest.raises(RuntimeError, match="Invalid Lispect"):
        counts.count_pixels(frame, half)
    for invalid in (frame[0], frame[..., :3], frame[:, :1]):
        with pytest.raises(ValueError, match="matching RGBA"):
            counts.count_pixels(invalid, half)
    # A float64 just above 1 would change classification if coerced to float32.
    wide = frame.astype("d")
    wide[0, 0, 0] = np.nextafter(1.0, 2.0)
    assert counts.count_pixels(wide, half) == (1, 0)


def test_missing_compiler(monkeypatch):
    def unavailable(name):
        raise RuntimeError("No compiler")

    monkeypatch.setattr(counts, "compiled_host", unavailable)
    counts._kernel.cache_clear()
    try:
        frame = np.array([[[1.5, 0, 0, 0.75]]], dtype="f")
        assert counts.count_pixels(frame, frame.astype("e")) == (1, 1)
    finally:
        counts._kernel.cache_clear()


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf, 65505, -65505])
def test_exr_guard_precedes_counting(tmp_path, invalid):
    pytest.importorskip("OpenEXR")
    frame = np.full((1, 1, 4), invalid, dtype="f")
    with pytest.raises(ValueError, match="Unrepresentable"):
        composite.save_exr(tmp_path / "invalid.exr", frame)


def test_render_records_pre_rounding_rgb_and_stored_alpha(tmp_path, count):
    for dependency in ("OpenEXR", "cv2", "opentimelineio"):
        pytest.importorskip(dependency)
    frame = np.ones((32, 32, 4), dtype="f")
    frame[0, :3, 3] = 0.5
    composite.save_exr(tmp_path / "plate.exr", frame)
    source = dict(id="input", op="source", source="plate.exr")
    clip = dict(id="plate", start=0, end=2, nodes=[source])
    grade = dict(id="gain", base="edit", op="grade", rgb=[1.00001, 1, 1])
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps(dict(fps="60", size=[32, 32], clips=[clip], grade=[grade])))
    dest = tmp_path / "take"
    render.run(recipe, dest)
    log = json.loads((dest / "frames.json").read_text())
    assert [row["duplicate"] for row in log] == [False, True]
    for row in log:
        assert (row["outside_sdr"], row["transparent"]) == (1024, 3)
    np.testing.assert_array_equal(composite.read(dest / "master/frame-000000.exr"), frame)


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_verified_lispect_body(tmp_path):
    source = Path(host_cache.__file__).with_name("finish_counts.lisp")
    proof = json.loads(subprocess.check_output([LISPECT, "--json", "verify", source], timeout=60))
    assert proof["ok"] and proof["theorems"] == 4 and proof["obligations"] == 10
    code = subprocess.check_output([LISPECT, "emit-c", "--verified", source], text=True, timeout=60)
    # Pin the allocation-free leaf. Only slot lifetime and error propagation
    # differ from Lispect's checked translation. Never override the global GC.
    if "{V s[54]={0};" in code:
        start = "static V f0(V self,V *a){V s[54]={0};\n"
        end = 'if(!s[41].n)LP_FAIL(lit("'
        tail = "return s[0];}"
    else:
        start = "static V f0(V self,V *a){V *s=enter(54);\n"
        end = 'if(!s[41].n)p_error(lit("'
        tail = "return leave(s,s[0]);}"
    body = code.split(start)[1].split(end)[0]
    assert code.split(end)[1].splitlines()[1] == tail
    expected = (
        "inline V flags(const V *a) { V s[54]{};\n"
        + body
        + "if(!s[41].n)return num(-1);\nreturn s[0];}\n"
    )
    native = source.with_suffix(".cpp").read_text()
    assert native.split("// BEGIN Lispect flags\n")[1].split("// END Lispect flags")[0] == expected

    mutant = tmp_path / "inclusive.lisp"
    mutant.write_text(source.read_text().replace("(> r 1065353216)", "(>= r 1065353216)"))
    result = subprocess.run([LISPECT, "verify", mutant], capture_output=True, text=True, timeout=60)
    assert (
        result.returncode and "counterexample" in result.stderr and "r=1065353216" in result.stderr
    )


@pytest.mark.parametrize("shared", [False, True])
def test_black_frame_rounded_channels(monkeypatch, shared):
    if not shared:
        monkeypatch.setattr(counts, "_shared", lambda: None)
    elif not LISPECT or not shutil.which("z3"):
        pytest.skip("Needs Lispect and Z3")
    else:
        assert counts._shared() is not None
    half = np.full((5, 81, 4), -0.25, dtype="e")
    half[..., 3] = 1
    for value in (-0.25, -0.0, 0.0, 2**-24, 1.0, 65504.0):
        for k in range(3):
            half[..., :3] = -0.25
            half[-1, -1, k] = value
            for view in (half, half[:, ::-1], half.astype("f")):
                assert counts.black_frame(view) == bool(np.max(view[..., :3]) == 0)
    half[:] = 0
    assert counts.black_frame(half)
    half[0, 0, 0] = 1
    assert not counts.black_frame(half)


@pytest.mark.skipif(not LISPECT or not shutil.which("z3"), reason="needs Lispect and Z3")
def test_shared_large_tail_and_rounded_boundary():
    assert counts._shared() is not None
    frame = np.random.default_rng(44).uniform(-0.5, 1.5, (257, 261, 4)).astype("f")
    half = frame.astype("e")
    assert counts.count_pixels(frame, half) == reference(frame, half)


def test_stored_duplicate_and_signed_zero():
    x = np.zeros((3, 103, 4), dtype="e")
    y = x.copy()
    y[0, 0, 0] = -0.0
    assert not counts.same_frame(x, None)
    assert counts.same_frame(x, y)
    assert not counts.same_frame(x, y[:2])
    for k in range(4):
        y[-1, -1, k] = 2**-24
        assert not counts.same_frame(x, y)
        assert not counts.same_frame(x[:, ::-1], y[:, ::-1])
        y[-1, -1, k] = 0.0
    assert counts.same_frame(x, y)
