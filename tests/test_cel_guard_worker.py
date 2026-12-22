from types import SimpleNamespace

import pytest

from astrally.scripts.cel_guard import affine_texels, request_values, uniform_scale


def test_cel_request_requires_complete_bounded_timing(tmp_path):
    source = tmp_path / "drawing.blend"
    source.touch()
    output = tmp_path / "new"
    output.mkdir()
    record = dict(
        source=str(source),
        output=str(output),
        first=1,
        end=4,
        size=[800, 450],
        fps="24000/1001",
        mode="audit",
        backend="cpu",
    )
    assert request_values(record).end == 4
    for update in (
        dict(first=True),
        dict(first=5),
        dict(fps="0"),
        dict(mode="guess"),
        dict(size=[800, 0]),
        dict(path_override="untrusted"),
    ):
        with pytest.raises(ValueError):
            request_values(dict(record, **update))
    (output / "old.png").touch()
    with pytest.raises(ValueError, match="empty"):
        request_values(record)


def test_rigid_units_differ_from_stretch_shear_and_reflection():
    scale = uniform_scale(((0, 2, 0), (-2, 0, 0), (0, 0, 2)))
    assert scale == pytest.approx(2)
    for columns in (
        ((1, 0, 0), (0, 2, 0), (0, 0, 1)),
        ((1, 0, 0), (0.1, 1, 0), (0, 0, 1)),
        ((-1, 0, 0), (0, 1, 0), (0, 0, 1)),
        ((0, 0, 0), (0, 0, 0), (0, 0, 0)),
    ):
        with pytest.raises(ValueError):
            uniform_scale(columns)


def test_cel_raster_cannot_be_statically_warped_or_sheared():
    xy = [(0, 0), (100, 0), (0, 30), (100, 30)]
    xyz = [(x * 0.01, y * 0.01, 4.0) for x, y in xy]
    affine_texels(list(zip(xy, xyz, strict=True)))
    for p in ((1.03, 0.30, 4.0), (1.0, 0.30, 4.02)):
        with pytest.raises(ValueError, match="affine|stretches"):
            affine_texels(list(zip(xy, [*xyz[:3], p], strict=True)))
    with pytest.raises(ValueError, match="stretches"):
        affine_texels(list(zip(xy, [(x * 0.02, y * 0.01, 4.0) for x, y in xy], strict=True)))


def test_geometry_or_texture_graph_drives_rejection_before_render():
    from astrally.scripts.cel_guard import cel_material, check_object

    item = SimpleNamespace(
        name="Face plate",
        type="MESH",
        instance_type="NONE",
        modifiers=[],
        data=SimpleNamespace(shape_keys=object()),
    )
    with pytest.raises(ValueError, match="shape keys.*Face plate"):
        check_object(item)
    graph = SimpleNamespace(nodes=[SimpleNamespace(type="MAPPING")], animation_data=None)
    mat = SimpleNamespace(name="Moving UV", use_nodes=True, node_tree=graph, animation_data=None)
    with pytest.raises(ValueError, match="mapping.*Moving UV"):
        cel_material(mat)


def test_signed_raster_normal_comes_from_mapping_and_allows_in_plane_rotation():
    from astrally.scripts.cel_guard import check_orientation, world_plane_normal

    # Local U points +Y and V points +Z, so the signed UV normal points +X.
    local = affine_texels([((0, 0), (0, 0, 0)), ((8, 0), (0, 8, 0)), ((0, 3), (0, 0, 3))])
    assert local == pytest.approx((1, 0, 0))
    in_plane = ((2, 0, 0), (0, 0, 2), (0, -2, 0))
    out_of_plane = ((0, 2, 0), (-2, 0, 0), (0, 0, 2))
    assert world_plane_normal(local, in_plane, uniform_scale(in_plane)) == pytest.approx(local)
    expected_rotated = world_plane_normal(local, out_of_plane, uniform_scale(out_of_plane))
    assert expected_rotated == pytest.approx((0, 1, 0))
    normals = {}
    check_orientation(normals, "packed raster", local, "must stay upright")
    check_orientation(normals, "packed raster", (1, 1e-7, 0), "must stay upright")
    for changed in (expected_rotated, (-1, 0, 0)):
        with pytest.raises(ValueError, match="must stay upright"):
            check_orientation(normals, "packed raster", changed, "must stay upright")
