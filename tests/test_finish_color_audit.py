"""Check the CPU/GPU color audit against independent pixels and full codec round trips."""

import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

from astrally.direct import layer_scan
from astrally.finish import delivery
from astrally.finish.color_audit import DisplayAudit
from astrally.finish.profiles import PROFILES
from astrally.production import color_quality as colors

metal = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("ASTRALLY_TEST_LISPECT_METAL") != "1",
    reason="Explicit Lispect Metal run required",
)


@pytest.mark.parametrize("n", [1, 31, 32, 33, 127, 257, 65537, 1920 * 1080])
@metal
def test_metal_partial_groups(n):
    rng = np.random.default_rng(978)
    data = rng.choice(np.array([0, 1, 127, 254, 255], "B"), size=(n, 4))
    for packed in [data.tobytes(), b"\xff" * 4 * n, b"\xff\xff\xff\0" * n]:
        assert colors.counts(packed, device="metal") == (
            "lispect-metal",
            colors._numpy_counts(packed),
        )


def test_no_downconvert_or_missing_frames():
    job = dict(size=[2, 2], frames=1)
    for key in ("h264-444", "hevc", "hevc-rgb12", "ffv1"):
        with pytest.raises(ValueError, match="8-bit"):
            DisplayAudit(job, PROFILES[key], "cpu")
    audit = DisplayAudit(job, PROFILES["h264"], "cpu")
    with pytest.raises(ValueError, match="Incomplete"):
        audit.add(bytes(8))
    with pytest.raises(ValueError, match="Missing"):
        audit.report()
    audit.add(bytes(16))
    assert audit.report()["frames"][0]["any_255_fraction"] is None
    audit.add(bytes(16))
    with pytest.raises(ValueError, match="extra"):
        audit.report()
    with pytest.raises(ValueError):
        colors.counts(bytes(4), device="other")


@pytest.mark.parametrize("alpha", [True, False])
def test_fused_read_and_reused_shots(tmp_path, alpha):
    pytest.importorskip("cv2")
    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    from astrally.finish import render

    rng = np.random.default_rng(4)
    items = []
    for i in range(4):
        pixels = rng.integers(256, size=(256, 320, 4 if alpha else 3), dtype="B")
        pixels[0, 0] = 255
        path = tmp_path / f"{i}.png"
        Image.fromarray(pixels).save(path)
        items.append(colors.inspect_png(path))
    spec = dict(
        size=[320, 256],
        fps="24",
        clips=[
            dict(
                id="one", start=0, end=4, nodes=[dict(id="img", op="source", source="{frame}.png")]
            )
        ],
    )
    path = tmp_path / "edit.json"
    path.write_text(json.dumps(spec))
    first = tmp_path / "first"
    fresh = render.run(path, first, color_device="cpu")
    reused = render.run(path, tmp_path / "second", reuse=first, color_device="cpu")
    assert reused["reused"] == 4
    assert reused["color_quality"] == fresh["color_quality"]
    assert fresh["color_quality"]["human_approval"] == "pending"
    assert fresh["color_quality"]["frames"] == [
        dict(shot="one", frame=i, node="img", **row) for i, row in enumerate(items)
    ]
    image = Image.new("RGB", (320, 256), "white")
    image.save(tmp_path / "0.png", transparency=(255, 255, 255))
    assert (
        colors.inspect_png(tmp_path / "0.png", decoded=np.full((256, 320, 3), 255, "B"))["visible"]
        == 0
    )


def test_lispect_word_rounding():
    lib = layer_scan.library()
    if lib is None:
        pytest.skip("Lispect not installed")
    values = np.arange(65536, dtype=np.uint16)
    out = np.empty(65536, np.uint8)
    assert lib.display_bytes(values.size, values.ctypes.data, out.ctypes.data) == 0
    np.testing.assert_array_equal(out, ((values.astype(np.uint32) + 128) // 257).astype("B"))


@pytest.mark.parametrize("device", ["cpu", pytest.param("metal", marks=metal)])
def test_rgb8_every_half_code(device):
    from astrally.direct import plate_metal

    words = np.arange(15361, dtype="H")
    a = np.ones((1, len(words), 4), "e")
    a[0, :, :3] = words.view("e")[:, None]
    a[0, 0, 0] = -0.0

    def pack(x):
        if device == "metal":
            return plate_metal.display(x, False, rgb8=True)[0]
        if layer_scan.library() is None:
            pytest.skip("Lispect not installed")
        return layer_scan.pack_sdr(x, False, rgb8=True)

    ref = delivery._quantize(layer_scan.pack_sdr(a, False))
    assert pack(a) == ref
    for val in (np.inf, -(2**-24), 1.01, np.nan):
        b = a.copy()
        b[0, -1, 2] = val
        with pytest.raises(ValueError, match="SDR"):
            pack(b)
    a[0, 0, 3] = 0.0
    with pytest.raises(ValueError, match="opaque"):
        pack(a)


@pytest.mark.parametrize("device", ["cpu", pytest.param("metal", marks=metal)])
def test_rgb8_master_roundtrip(tmp_path, device):
    pytest.importorskip("cv2")
    pytest.importorskip("OpenEXR")
    pytest.importorskip("opentimelineio")
    if not all(shutil.which(cmd) for cmd in ("ffmpeg", "ffprobe")):
        pytest.skip("FFmpeg and FFprobe required")
    if b"libx264rgb" not in subprocess.check_output(["ffmpeg", "-hide_banner", "-encoders"]):
        pytest.skip("No RGB x264 encoder")
    from astrally.finish import render

    rng = np.random.default_rng(21)
    for i in range(5):
        a = (
            rng.integers(0, 256, size=(80, 100, 3), dtype="B")
            if i != 4
            else np.zeros((80, 100, 3), "B")
        )
        Image.fromarray(a).save(tmp_path / f"{i}.png")
    recipe = tmp_path / "edit.json"
    clip = dict(
        id="shot", start=0, end=5, nodes=[dict(id="panel", op="source", source="{frame}.png")]
    )
    recipe.write_text(
        json.dumps(dict(size=[100, 80], fps="24", clips=[clip], black=[dict(start=4, end=5)]))
    )
    take, movie = tmp_path / "master", tmp_path / "encoded"
    before = render.run(recipe, take, color_device=device)
    r = delivery.candidate(take, movie, ["h264-rgb", "ffv1"], metal=device == "metal")
    assert r["profiles"]["h264-rgb"]["pixel"] == "gbrp"
    assert delivery.verify(take, movie)["profiles"] == r["profiles"]
    with pytest.raises(ValueError, match="8-bit"):
        delivery.verify(take, movie, color_device=device)
    pure = tmp_path / "rgb"
    delivery.candidate(take, pure, ["h264-rgb"], metal=device == "metal")
    end = delivery.verify(take, pure, color_device=device)["profiles"]["h264-rgb"]
    for source, decoded in zip(
        before["color_quality"]["frames"], end["color_quality"]["frames"], strict=True
    ):
        assert decoded == {k: v for k, v in source.items() if k not in ("node", "shot")}
    if device == "metal":
        target = pure / "report.json"
        receipt = json.loads(target.read_bytes())
        receipt["display8_sha256"] = "0" * 64
        target.write_text(json.dumps(receipt))
        with pytest.raises(ValueError, match="display samples"):
            delivery.verify(take, pure)
