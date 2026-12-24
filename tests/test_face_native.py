"""The Metal verifier must reproduce CPU counts and reject incomplete evidence."""

import os
from concurrent.futures import Future

import numpy as np
import pytest

from astrally.production import face_edges, face_native, face_passes


@pytest.fixture(scope="module")
def gpu(tmp_path_factory):
    if os.environ.get("ASTRALLY_TEST_FACE_METAL") != "1":
        pytest.skip("Set ASTRALLY_TEST_FACE_METAL=1 on a Mac with Metal")
    build = Future()
    build.set_result(face_native._build(tmp_path_factory.mktemp("face-metal")))
    return face_native.MetalCheck(build, 1)


@pytest.mark.parametrize("shape", [(1, 1), (1, 43), (45, 1), (71, 83), (180, 209)])
@pytest.mark.parametrize("scale", [1, 1.233519911713502, 2.5, 8])
def test_native_matches_all_packed_counts(gpu, shape, scale):
    rng = np.random.default_rng(23914)
    a, b = rng.integers(0, 32768, size=(2, *shape), dtype=np.uint16)
    a &= 0x3FFF
    b &= 0x1FFF
    actual = gpu.scores(a, b, scale)
    refs, pred = face_edges.unpack(a), face_edges.unpack(b)
    for part in face_edges.PARTS:
        assert actual[part] == face_edges.compare(
            refs[part], pred[part], line=part in face_edges.LINES, scale=scale
        )


def test_native_preserves_five_sample_radius_and_right_edge(gpu):
    a = np.zeros((49, 49), np.uint16)
    a[0, 0] = a[30, 30] = 1
    b = np.zeros_like(a)
    b[3, 4] = b[33, 34] = 1
    assert gpu.scores(a, b, 2.5)["xl"]["f1"] == 1.0
    b = np.roll(b, 1, axis=1)
    assert gpu.scores(a, b, 2.5)["xl"]["f1"] == 0.0
    b[20, 21] = 1 << 15
    with pytest.raises(ValueError, match="reduction"):
        gpu.scores(a, b, 1)


@pytest.mark.parametrize("contours", [True, False])
def test_native_visible_memberships_and_occlusion(gpu, contours):
    rng = np.random.default_rng(8721)
    parts = (*face_edges.PARTS, "other", "hair")
    ids = {str(i): f"{0x41010080 + i:08x}" for i in range(len(parts))}
    objects = {str(i): name for i, name in enumerate(parts)}
    crypto = np.zeros((41, 37, 16), np.float32)
    crypto[..., ::2].view(np.uint32)[:] = rng.integers(
        0x41010080, 0x41010080 + len(parts), size=(41, 37, 8), dtype=np.uint32
    )
    crypto[..., 1::2] = (
        rng.multinomial(8, [0.25, 0.25, 0.125, 0.125, 0.125, 0.0625, 0.0625, 0], size=(41, 37)) / 8
    )
    rgba = np.ones((41, 37, 4), np.float32)
    rgba[0] = 0
    crypto[0] = 0
    kwargs = dict(contours=contours, jaw_y=18.7)
    expected = face_passes.extract(ids, rgba, crypto, objects, **kwargs)
    np.testing.assert_array_equal(gpu.extract(ids, rgba, crypto, objects, **kwargs), expected)
    rgba[2, 2, 3] = 0
    with pytest.raises(ValueError, match="coverage"):
        gpu.extract(ids, rgba, crypto, objects, **kwargs)
    rgba[2, 2, 3] = 1
    crypto[2, 2, ::2] = 0
    with pytest.raises(ValueError, match="coverage"):
        gpu.extract(ids, rgba, crypto, objects, **kwargs)


def test_native_rejects_incomplete_batch():
    with pytest.raises(ValueError, match="eight"):
        face_native.MetalCheck(None, 1).audit()


def test_no_legacy_promotion(tmp_path):
    from test_face_edges import evidence

    source = tmp_path / "sample.blend"
    source.write_bytes(b"test")
    path = evidence(tmp_path, source, "c" * 64)
    with pytest.raises(ValueError, match="version 2"):
        face_edges.evaluate(path, native=face_native.MetalCheck(None, 1))
