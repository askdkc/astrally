"""Check both implementations of the Muse RGB meter against integer arithmetic."""

import os
import shutil

import pytest

from astrally.direct import muse_rgb


@pytest.fixture(params=["numpy", "lispect"])
def scan(request):
    if request.param == "lispect" and not all(
        shutil.which(tool) for tool in (os.getenv("LISPECT") or "lispect", "clang", "z3")
    ):
        pytest.skip("Requires Lispect, Clang and Z3")
    return muse_rgb.scanner(request.param)


def test_all_byte_pairs_and_unaligned_tails(scan):
    a = bytes(range(256)) * 256
    b = bytes(i for i in range(256) for _ in range(256))
    for n in (0, 1, 3, 15, 16, 17, 31, 32, 33, 255, 257, 65535, 65536):
        x, y = a[:n], b[:n]
        delta = sum(abs(v - w) for v, w in zip(x, y, strict=True))
        assert scan(x, y) == (delta, sum(x))
        assert scan(y, x) == (delta, sum(y))


def test_extreme_frame_and_invalid_lengths(scan):
    size = 960 * 960 * 3
    white = b"\xff" * size
    assert scan(white, bytes(size)) == (255 * size, 255 * size)
    assert scan(white, white) == (0, 255 * size)
    for a, b in [(b"abc", b"a"), (b"", b"a"), (white + b"x", white + b"x")]:
        with pytest.raises(ValueError, match="matching RGB"):
            scan(a, b)


def test_missing_toolchain_only_falls_back_in_auto_mode(monkeypatch):
    monkeypatch.setenv("LISPECT", "/nonexistent/astrally-lispect")
    muse_rgb.scanner.cache_clear()
    try:
        assert muse_rgb.scanner("auto") is muse_rgb.numpy_stats
        with pytest.raises(RuntimeError, match="unavailable"):
            muse_rgb.scanner("lispect")
        with pytest.raises(ValueError, match="Unknown RGB backend"):
            muse_rgb.scanner("typo")
    finally:
        muse_rgb.scanner.cache_clear()


@pytest.mark.skipif(
    not all(
        shutil.which(tool)
        for tool in ("ffprobe", "ffmpeg", "z3", "clang", os.getenv("LISPECT") or "lispect")
    ),
    reason="Requires FFmpeg and Lispect",
)
def test_decoded_outputs_match_across_backends(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from astrally.direct.muse import distill
    from astrally.movie.project import read_json, sha256

    video = Path(__file__).resolve().parents[1] / "examples/gait/runway-s1.mp4"
    outputs = {}
    for backend in ("numpy", "lispect"):
        out = tmp_path / backend
        result = distill(
            SimpleNamespace(
                video=video, out=out, backend=backend, single_shot=False, cut=["1"], threshold=0.3
            )
        )
        assert result["backend"] == backend
        assert (result["frames"], result["shots"]) == (51, 2)
        study = read_json(out / "study.json")
        assert study.pop("backend") == backend
        assert [s["frames"] for s in study["shots"]] == [30, 21]
        assert study["source_sha256"] == sha256(video)
        outputs[backend] = (
            study,
            {
                path.relative_to(out): sha256(path)
                for path in out.rglob("*")
                if path.is_file() and path.name != "study.json"
            },
        )
    assert outputs["numpy"] == outputs["lispect"]
