import argparse
import hashlib
import json

import numpy as np
import pytest

from astrally.surface import dynamics, groom_ir
from astrally.surface import interpolated_clearance as check


def cache(tmp_path, *, crossing=False):
    points = np.array(
        [[[0, 2, 0, 0.01], [0, 1.5, 0, 0.01], [-1, 0, 0, 0.01], [-1, -1, 0, 0.01]]], dtype="<f4"
    )
    identity = np.array([1], dtype="<u4")
    parent = np.array([0], dtype="<u4")
    p = groom_ir.Groom(points, points, points, identity, identity, parent, identity, parent)
    g, m = tmp_path / "groom", tmp_path / "motion"
    g.mkdir()
    m.mkdir()
    path = g / "groom.astrgroom"
    groom_ir.write_packet(path, p)
    source = hashlib.sha256(path.read_bytes()).hexdigest()
    (g / "groom.json").write_text(
        json.dumps(
            dict(version="astrally.groom/1", packet=path.name, sha256=source, **groom_ir._stats(p))
        )
    )
    offsets = np.zeros((2, 1, 4, 3), dtype="<f4")
    if crossing:
        offsets[1, 0, 2:, 0] = 2
    data = offsets.tobytes()
    (m / "guide-offsets.f32").write_bytes(data)
    (m / "motion.json").write_text(
        json.dumps(
            dict(
                version="astrally.guide-motion/1",
                source_sha256=source,
                fps=30,
                frames=[{}, {}],
                shape=list(offsets.shape),
                sphere=[0, 0, 0, 0.2],
                offsets_sha256=hashlib.sha256(data).hexdigest(),
            )
        )
    )
    return p, offsets, g, m


def run(groom, motion):
    parser = argparse.ArgumentParser()
    dynamics.register(parser.add_subparsers())
    args = parser.parse_args(["motion", "audit-interpolation", str(groom), str(motion)])
    return args.func(args)


def test_actual_cli_refuses_endpoint_clear_interframe_crossing(tmp_path, capsys):
    p, offsets, g, m = cache(tmp_path, crossing=True)
    sphere = [0, 0, 0, 0.2]
    assert all(
        dynamics._clearance(
            np.concatenate((p.strands[..., :3] + off, p.strands[..., 3:]), axis=-1),
            p.strand_ids,
            sphere,
        )["gap_m"]
        > 0
        for off in offsets
    )
    # The exact midpoint has a vertical strand through the sphere.
    assert (
        check.segment_gap(p.strands[..., :3] + offsets[1] / 2, p.strands[..., 3], sphere).min() < 0
    )
    before = (m / "guide-offsets.f32").read_bytes()
    assert run(g, m) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "unproven" and report["unproven"] > 0
    assert before == (m / "guide-offsets.f32").read_bytes()


def test_actual_cli_static_clear_cache_and_digest_rejection(tmp_path, capsys):
    _, _, g, m = cache(tmp_path)
    assert run(g, m) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "bounded" and report["segment_intervals"] == 6
    assert report["lower_bound_m"] > 0 and report["unproven"] == 0
    with (m / "guide-offsets.f32").open("r+b") as stream:
        stream.write(b"\x01")
    assert run(g, m) == 2
    assert "digest mismatch" in capsys.readouterr().err


def test_normalized_edge_speed_rejects_interpolated_collapse():
    edge = np.array([[[1.0, 0.0, 0.0]]])
    with pytest.raises(ValueError, match="collapse"):
        check.normalized_edge_speed(edge, edge * 0, edge * -2)
    assert check.normalized_edge_speed(edge, edge * 0, edge * 0).item() == 0
