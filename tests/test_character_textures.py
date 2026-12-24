import numpy as np
import pytest
from PIL import Image

from astrally.body.studio import captures, groom, paint, portrait


def test_hair_seam_and_poles():
    verts, faces = groom.solid(np.zeros((3, 13, 3)), np.zeros(3), np.ones(3))
    uv = paint.locks_uv(faces, 13, len(verts))
    assert uv.min() == 0 and uv.max() == 1
    assert np.max(np.ptp(uv[:-78].reshape(-1, 4, 2)[:, :, 0], axis=1)) < 0.08
    caps = uv[-78:].reshape(-1, 3, 2)
    # Evaluate the midpoint in full precision before quantizing to Blender float32.
    expected = np.repeat((np.arange(13) + 0.5) / 13, 2).astype(np.float32)
    np.testing.assert_array_equal(caps[:, 0, 0], expected)
    np.testing.assert_array_equal(caps[:, 0, 1], np.tile([0, 1], 13))
    with pytest.raises(ValueError, match="guide"):
        paint.locks_uv(faces, 13, len(verts) + 1)


def test_texture_centers_wrap_and_orientation():
    colors = np.arange(12, dtype="u1").reshape(2, 2, 3)
    uv = np.array([[0.25, 0.75], [1.25, 0.25], [0.5, 0.5], [0, 0]])
    avg = colors.mean((0, 1))
    np.testing.assert_allclose(
        captures.sample_texture(colors, uv), [colors[0, 0], colors[1, 0], avg, avg]
    )


def test_gltf_rejects_missing_or_mismatched_textures(tmp_path):
    tm = pytest.importorskip("trimesh")
    tex = Image.new("RGB", (4, 4), "red")
    mat = tm.visual.material.PBRMaterial(name="shirt", baseColorTexture=tex)
    uv = tm.visual.TextureVisuals(uv=[[0, 0], [1, 0], [0, 1]], material=mat)
    model = tm.Trimesh(
        [[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0]], [[0, 1, 2]], visual=uv, process=False
    )
    path = tmp_path / "look.glb"
    model.export(path)
    folder = tmp_path / "textures"
    folder.mkdir()
    tex.save(folder / "shirt.png")
    _, _, _, _, _, (_, slots, images) = captures.geometry(path, expected_maps={"shirt.png"})
    assert slots.tolist() == [0]
    np.testing.assert_array_equal(images[0], np.asarray(tex))
    with pytest.raises(ValueError, match="Missing embedded"):
        captures.geometry(path, expected_maps={"shirt.png", "other.png"})
    Image.new("RGB", (4, 4), "blue").save(folder / "shirt.png")
    with pytest.raises(ValueError, match="pixels differ"):
        captures.geometry(path, expected_maps={"shirt.png"})


def test_shared_orbit_covers_lash_and_preserves_profile():
    x = np.linspace(20, 74, 301)
    y = portrait.face_depth(
        x, np.zeros_like(x), lambda z, k: {1: 72.0, 2: -110.0, 3: 44.0, 4: 1.0}[k]
    )
    assert np.max(np.gradient(y, x)) < np.tan(np.radians(41))
    assert np.interp(60, x, y) - y[0] > 18
    assert y[-1] - np.interp(70, x, y) + 0.15 < 4 * np.tan(np.radians(41))


def test_sole_retains_design_palette():
    for base in ([37, 135, 133], [252, 98, 35]):
        pixels = paint.pixels(None, "Outsole", np.array(base, dtype="f"), 0)
        # Teal and orange must keep their red vs green relationship across the heel.
        assert np.all((pixels[:, :, 0] > pixels[:, :, 1]) == (base[0] > base[1]))


@pytest.mark.parametrize("style", ["A", "B"])
def test_brow_does_not_double_back_in_profile(style):
    from astrally.body.studio import face

    joints = np.zeros((5, 3))
    joints[3, 0], joints[4, 0] = 0.075, -0.075
    joints[1:3, 1] = -0.09
    brows = {}

    def collect(name, vertices, faces, color):
        if name.startswith("Brow."):
            brows[name] = np.array(vertices).reshape(7, -1, 3)

    face.build(style, joints, collect, rounded=True)
    assert set(brows) == {"Brow.L", "Brow.R"}
    for rows in brows.values():
        outward = np.argsort(np.abs(rows[0, :, 0]))
        assert np.all(np.diff(rows[:, outward, 1], axis=1) > 0)
