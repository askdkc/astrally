"""No network access. Optional model runs use the same pinned inputs as the CLI."""

import argparse
import json
import os
import shutil

import numpy as np
import pytest
from PIL import Image

from astrally.direct import cel_paint, manga
from astrally.manga import cli, inference, models
from astrally.movie.project import sha256

native = pytest.mark.skipif(
    not (
        shutil.which(os.getenv("LISPECT", "lispect"))
        and shutil.which("clang")
        and shutil.which("z3")
    ),
    reason="Lispect, Clang and Z3 required",
)


def args(*argv):
    parser = argparse.ArgumentParser()
    parser.set_defaults(quiet=True, json=False)
    cli.register(parser.add_subparsers())
    return parser.parse_args(["manga", *map(str, argv)])


@native
def test_lispect_mattes():
    x, y = np.indices((256, 256), dtype=np.uint8)
    expected = ((255 - x.astype(int)) * y + 127) // 255
    np.testing.assert_array_equal(manga.ink_mask(x, y), expected)
    base = np.stack([x, y, x], axis=2)
    result = manga.repair(base, 255 - base, x, y)
    expected = base.copy()
    expected[255, 0] = 255 - expected[255, 0]
    np.testing.assert_array_equal(result, expected)
    with pytest.raises(ValueError):
        manga.repair(base, base[:, :1], x, y)


@native
@pytest.mark.parametrize("shape", [(12, 12), (14, 28), (30, 14), (540, 960), (1080, 2048)])
def test_half_lanczos_exact(shape):
    pixels = np.random.default_rng(50).integers(256, size=(*shape, 3), dtype=np.uint8)
    pixels[:2, ::2] = 255
    pixels[-2:, ::2] = 0
    ref = Image.fromarray(pixels).resize((shape[1] // 2, shape[0] // 2), Image.Resampling.LANCZOS)
    np.testing.assert_array_equal(manga.half_rgb(pixels), np.asarray(ref))


def test_reduction_unavailable(monkeypatch):
    def absent():
        raise RuntimeError("no compiler")

    monkeypatch.setattr(manga, "library", absent)
    assert manga.half_rgb(np.zeros((16, 16, 3), "B")) is None


@native
def test_majorities_independent_reference():
    rng = np.random.default_rng(122)
    groups = rng.integers(0, 83, (97, 113), dtype=np.int32)
    old = rng.choice(np.array([0, 300, 65535], np.uint16), size=groups.shape)
    old[groups % 2 == 0] = 65535
    for dtype in (np.int32, np.uint16):
        actual = cel_paint.majorities(groups.astype(dtype), old, 84)
        assert actual is not None and actual[0] == 0
        for i in range(1, 84):
            values = old[groups == i]
            hist = np.bincount(values, minlength=1)
            assert actual[i] == (hist.argmax() if hist.max() * 2 > values.size else 0)
    z = np.array([[7, 1, 7, 1, 1, 0, 0, 0]], np.uint16)
    a = np.array([[1, 1, 1, 1, 2, 2, 2, 2]], np.int32)
    assert cel_paint.majorities(a, z, 3).tolist() == [0, 0, 0]
    with pytest.raises(RuntimeError):
        cel_paint.majorities(a, z, 2)


@native
def test_index_preserves_rejections(monkeypatch):
    pytest.importorskip("cv2")
    from astrally.finish import paint

    regions = {str(i): paint.Region(id=i, fill="f", ink="k") for i in range(1, 17)}
    seeds = {str(i): [((i - 1) % 4) * 8 + 1, ((i - 1) // 4) * 8 + 1] for i in range(1, 17)}
    ink = np.zeros((33, 33), "B")
    ink[::8] = ink[:, ::8] = 255
    previous = paint.index(ink, 0, regions, seeds, {}, None)[0]
    for fallback in (False, True):
        if fallback:
            monkeypatch.setattr(cel_paint, "library", lambda: None)
        for initial in (seeds, {}, {"1": seeds["1"]}):
            np.testing.assert_array_equal(
                paint.index(ink, 0, regions, initial, {}, previous)[0], previous
            )
        swap = seeds | {"1": seeds["2"], "2": seeds["1"]}
        with pytest.raises(ValueError, match="Temporal color ID"):
            paint.index(ink, 0, regions, swap, {}, previous)
        with pytest.raises(ValueError, match="Ambiguous"):
            paint.index(ink, 0, regions, {}, {}, np.zeros_like(previous))


def test_points_cache_and_conflicts(tmp_path):
    pytest.importorskip("cv2")
    from astrally.finish import paint

    line = np.zeros((40, 64), "B")
    line[5:35, [5, 58]] = 255
    line[[5, 34], 5:59] = 255
    Image.fromarray(line).save(tmp_path / "line.png")
    recipe = tmp_path / "spec.json"
    ref = tmp_path / "reference.npz"
    points = tmp_path / "points.json"
    labels = np.full((7, 6), 65535, np.uint16)
    np.savez(ref, labels=labels)
    match = dict(frame=0, source=[2, 3], target=[10, 9])
    config = dict(reference=ref.name, sha256=sha256(ref), matches=[match])
    points.write_text(json.dumps(config))
    spec = dict(
        line="line.png",
        end=2,
        palette=dict(f="#ffee00", k="#123456"),
        script=[dict(start=0, name="day", intent="test")],
        regions={"hair": dict(id=65535, fill="f", ink="k")},
    )
    recipe.write_text(json.dumps(spec))
    first = tmp_path / "first"
    paint.run(recipe, first, points=points, cache_owners=True)
    spec["palette"]["f"] = "#00bbff"
    recipe.write_text(json.dumps(spec))
    second = tmp_path / "second"
    assert paint.run(recipe, second, first, points=points, cache_owners=True)["reused"] == 4
    assert Image.open(second / "frame-000000.png").getpixel((10, 9)) == (0, 187, 255, 255)
    (first / "owners/frame-000000.npz").write_bytes(b"broken")
    assert (
        paint.run(recipe, tmp_path / "third", first, points=points, cache_owners=True)["reused"]
        == 3
    )
    paint.run(recipe, tmp_path / "fresh", points=points)
    for name in ("frame-000000.png", "frame-000001.png", "colors.json"):
        assert sha256(second / name) == sha256(tmp_path / "fresh" / name)
    for changes in (
        dict(sha256="0" * 64),
        dict(matches=[match, match]),
        dict(matches=[match | dict(target=[5, 5])]),
        dict(matches=[match | dict(source=[-1, 0])]),
    ):
        points.write_text(json.dumps(config | changes))
        with pytest.raises(ValueError):
            paint.run(recipe, tmp_path / "failed", first, points=points, cache_owners=True)
        assert not (tmp_path / "failed").exists()


def test_hash_pinning_and_no_implicit_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRALLY_MANGA_HOME", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        models.read_weights("sketch")
    (tmp_path / "netG.pth").write_bytes(b"bad")
    with pytest.raises(ValueError, match="Changed"):
        models.read_weights("sketch")
    with pytest.raises(ValueError, match="changed"):
        models.setup(["sketch"])


def test_ocr_review(tmp_path, monkeypatch):
    source = tmp_path / "source.png"
    Image.new("RGB", (100, 40)).save(source)

    def read(im, device):
        assert im.size == (30, 15)
        return "本文 ３"

    monkeypatch.setattr(inference, "ocr", read)
    for i, expected in enumerate(("本文3", "本文4")):
        out = tmp_path / f"ocr{i}"
        cmd = args("ocr", source, out, "--box", 5, 5, 35, 20, "--expected", expected)
        assert cmd.func(cmd) == i
        data = json.loads((out / "report.json").read_text())
        assert data["review"] == "pending" and data["text"] == "本文 ３"
        assert cmd.func(cmd) == 2


@native
def test_patch_and_titles(tmp_path, monkeypatch):
    source = tmp_path / "source.png"
    Image.new("RGB", (50, 40), "white").save(source)
    mask = np.zeros((40, 50), "B")
    mask[0:20, 10:15] = 255
    keep = tmp_path / "mask.png"
    Image.fromarray(mask).save(keep)
    monkeypatch.setattr(inference, "cugan", lambda image: Image.new("RGB", (100, 80)))
    out = tmp_path / "double"
    cli.run(args("cugan", source, out, "--protect", keep))
    pixels = np.asarray(Image.open(out / "candidate.png"))
    np.testing.assert_array_equal(pixels[:, :, 0], mask.repeat(2, 0).repeat(2, 1))

    class Session:
        def run(self, outputs, inputs):
            return [np.zeros((1, 3, 512, 512), np.float32)]

    monkeypatch.setattr(inference, "_session", lambda kind: Session())
    out = tmp_path / "repair"
    cli.run(args("lama", source, out, "--mask", keep))
    np.testing.assert_array_equal(
        np.asarray(Image.open(out / "candidate.png"))[:, :, 0], 255 - mask
    )
    with pytest.raises(ValueError, match="context"):
        cli.run(args("lama", source, tmp_path / "invalid", "--mask", keep, "--protect", keep))


@pytest.mark.skipif(os.getenv("RUN_MANGA") != "1", reason="requires local pinned weights")
@pytest.mark.parametrize("task", ["sketch", "anime4k", "cugan", "lama", "ocr"])
def test_local_models(task, tmp_path):
    source = tmp_path / "input.png"
    im = Image.new("RGB", (128, 80), "white")
    im.paste("black", (20, 20, 45, 40))
    im.save(source)
    extra = []
    if task == "lama":
        im.convert("L").point(lambda x: 255 - x).save(tmp_path / "mask.png")
        extra = ["--mask", tmp_path / "mask.png"]
    report = cli.run(args(task, source, tmp_path / "out", *extra))
    if task == "ocr":
        assert isinstance(report["text"], str)
    else:
        assert report["output_size"] == ([256, 160] if task in ("anime4k", "cugan") else [128, 80])
        assert sha256(tmp_path / "out" / report["output"]) == report["sha256"]
