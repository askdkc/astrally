"""Bit and file parity checks for the full-resolution finishing path."""

import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally import lispect
from astrally.direct import layer_scan, review_pixels
from astrally.lispect import runtime_dir

native = pytest.mark.skipif(
    not all(shutil.which(s) for s in ("lispect", "clang", "z3")),
    reason="Requires the Lispect toolchain",
)


def test_lispect_release_and_build_tree(tmp_path, monkeypatch):
    monkeypatch.delenv("LISPECT_RUNTIME_DIR", raising=False)
    header = tmp_path / "compiler" / "lispect.h"
    header.parent.mkdir()
    header.touch()
    assert runtime_dir(tmp_path / "lispect") == header.parent
    assert runtime_dir(tmp_path / "tools" / "lispect") == header.parent
    assert runtime_dir(tmp_path / "target" / "selfhost" / "lispect") == header.parent
    monkeypatch.setenv("LISPECT_RUNTIME_DIR", str(tmp_path))
    assert runtime_dir(tmp_path / "lispect") == tmp_path


def test_bundled_lispect_native_version():
    executable = lispect.native_binary()
    if not executable:
        pytest.skip("Requires the Apple silicon bundle")
    assert lispect.version(executable) == "0.17.0"


def test_bundled_lispect_c_bootstrap_and_runtime(tmp_path):
    clang = shutil.which("clang")
    if not clang or sys.platform not in ("darwin", "linux"):
        pytest.skip("Requires the portable Lispect bundle and Clang")
    staging = tmp_path / "astrally-lispect-test"
    lispect._build(staging, clang, os.environ["PATH"])
    executable = staging / "lispect"
    assert lispect.version(executable) == "0.17.0"
    assert runtime_dir(executable) == staging / "compiler"
    result = subprocess.run(
        [executable, "run", "--c", "-"],
        input="(print (+ 20 22))\n",
        env=lispect.compiler_env(executable),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert result.stdout == "42\n"


@native
def test_every_sdr_half_word_and_invalid_values():
    from astrally.finish.composite import display

    words = np.arange(15361, dtype=np.uint16)
    image = np.tile(words[:, None], (1, 4)).view(np.float16)[None]
    image[0, 0] = -0.0
    ref = image.astype("f")
    ref[..., :3] = display(ref[..., :3])
    assert layer_scan.pack_sdr(image, True) == np.rint(ref * 65535).astype("<u2").tobytes()
    with pytest.raises(ValueError, match="opaque"):
        layer_scan.pack_sdr(image, False)
    for word in (-0.5, np.inf, -np.inf, np.nan, 1.001, -(2**-24)):
        for c in range(4):
            invalid = np.ones((2, 3, 4), np.float16)
            invalid[-1, -1, c] = word
            with pytest.raises(ValueError, match="SDR"):
                layer_scan.pack_sdr(invalid, True)
    assert layer_scan.pack_sdr(image[:, ::-1], True) is None
    assert layer_scan.pack_sdr(image.astype("f"), True) is None


@native
def test_measure_reconstruction_and_temporal_error():
    rng = np.random.default_rng(178)
    scan = review_pixels.DeliveryQuality(179, 31)
    with pytest.raises(ValueError):
        scan.add(bytes(8), bytes(8))
    errors = []
    for i in range(5):
        a, b = rng.integers(0, 65536, (2, 31, 179, 4), dtype=np.uint16)
        a[0, 0] = [65535, 0, 0, 0]
        b[0, 0] = [0, 65535, 0, 0]
        if i % 2:
            a, b = b, a
        errors.append(a[:, :, :3].astype(np.int64) - b[:, :, :3])
        scan.add(a.tobytes(), b.tobytes())
    report = scan.report()
    assert report["rgb_mse"] == pytest.approx(np.mean(np.square(errors)) / 65535**2)
    assert report["temporal_mse"] == pytest.approx(np.mean(np.diff(errors, axis=0) ** 2) / 65535**2)
    z = review_pixels.DeliveryQuality(1, 1)
    z.add(bytes(8), bytes(6) + b"XX")
    assert z.report()["rgb_mse"] == 0 and z.report()["temporal_mse"] is None


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
def test_straight_and_faded_master(tmp_path, mode):
    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    pytest.importorskip("cv2")
    from astrally.finish import render
    from astrally.finish.storage import write
    from astrally.movie.project import sha256

    for i in range(4):
        Image.new(
            mode,
            (320, 240),
            (20 + i * 17, 180, 33, 128) if mode == "RGBA" else (20 + i * 17, 180, 33),
        ).save(tmp_path / f"{i}.png")
    recipe = tmp_path / "edit.json"
    write(
        recipe,
        dict(
            size=[320, 240],
            fps="24",
            clips=[
                dict(
                    id="first",
                    start=0,
                    end=4,
                    fade_out=2,
                    nodes=[dict(id="art", op="source", source="{frame}.png")],
                )
            ],
            black=[dict(start=3, end=4)],
        ),
    )
    take = tmp_path / "one"
    info = render.run(recipe, take)
    assert info["straight_copies"] == 2
    assert not info["unexpected"]
    second = tmp_path / "two"
    assert render.run(recipe, second, reuse=take)["reused"] == 4
    for frame in range(4):
        file = f"master/frame-{frame:06d}.exr"
        assert sha256(take / file) == sha256(second / file)
        assert not (take / file).samefile(take / f"shots/first/frame-{frame:06d}.exr")
    assert sha256(take / "frames.json") == sha256(second / "frames.json")


@native
def test_profile_quality_on_lossless_take(tmp_path):
    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    pytest.importorskip("cv2")
    if not all(shutil.which(s) for s in ("ffmpeg", "ffprobe")):
        pytest.skip("Needs FFmpeg")
    from astrally.finish import delivery, render
    from astrally.finish.storage import write

    for i in range(4):
        Image.new("RGB", (80, 64), (i * 40, 120, 50)).save(tmp_path / f"{i}.png")
    recipe = tmp_path / "edit.json"
    write(
        recipe,
        dict(
            size=[80, 64],
            fps="24",
            clips=[
                dict(
                    id="clip",
                    start=0,
                    end=4,
                    nodes=[dict(id="scene", op="source", source="{frame}.png")],
                )
            ],
        ),
    )
    master = tmp_path / "master"
    render.run(recipe, master)
    dest = tmp_path / "package"
    delivery.candidate(master, dest, ["ffv1"])
    row = delivery.verify(master, dest, quality=True)["profiles"]["ffv1"]
    assert row["quality"]["frames"] == 4
    assert row["quality"]["rgb_mse"] == row["quality"]["temporal_mse"] == 0
    assert row["quality"]["rgb_psnr_db"] is None


def test_high_chroma_fade_to_exact_black(tmp_path):
    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    pytest.importorskip("cv2")
    if not all(shutil.which(s) for s in ("ffmpeg", "ffprobe")):
        pytest.skip("Needs FFmpeg")
    caps = subprocess.check_output(["ffmpeg", "-hide_banner", "-h", "encoder=libx264"])
    if b"yuv444p10le" not in caps:
        pytest.skip("Requires a 10-bit libx264 build")
    from astrally.finish import delivery, render
    from astrally.finish.storage import write

    a = np.random.default_rng(7).integers(1, 256, (80, 128, 3), dtype=np.uint8)
    Image.fromarray(a).save(tmp_path / "source.png")
    clip = dict(
        id="fade",
        start=0,
        end=22,
        fade_out=22,
        nodes=[dict(id="image", op="source", source="source.png")],
    )
    recipe = tmp_path / "edit.json"
    write(recipe, dict(fps="24", size=[128, 80], clips=[clip], black=[dict(start=21, end=22)]))
    master, package = tmp_path / "master", tmp_path / "encoded"
    render.run(recipe, master)
    result = delivery.candidate(master, package, ["h264-444"])
    assert result["profiles"]["h264-444"]["frames"] == 22
    assert delivery.verify(master, package)["profiles"] == result["profiles"]
