"""Convert a verified standalone AnyHair archive to the shared groom hierarchy."""

from __future__ import annotations

import numpy as np

from astrally import anyhair
from astrally.movie.project import read_json, sha256

from . import anyhair_abc, groom_ir, scalp
from .groom_ir import _check


def _scalp(path, scale):
    """The standalone OBJ pairs each vertex with the same UV index."""
    vertices, uvs, triangles = [], [], []
    with path.open(encoding="utf8") as stream:
        for line in stream:
            fields = line.split()
            if not fields or fields[0] in ("o", "#"):
                continue
            if fields[0] == "v" and len(fields) == 4:
                vertices.append([float(x) for x in fields[1:]])
            elif fields[0] == "vt" and len(fields) == 3:
                uvs.append([float(x) for x in fields[1:]])
            elif fields[0] == "f" and len(fields) == 4:
                face = []
                for item in fields[1:]:
                    v, t = item.split("/")
                    _check(v == t and 1 <= int(v) <= len(vertices), "invalid scalp index")
                    face.append(int(v) - 1)
                triangles.append(face)
            else:
                raise ValueError("expected AnyHair triangulated scalp OBJ")
    _check(
        triangles
        and len(vertices) == len(uvs)
        and np.isfinite(vertices).all()
        and np.isfinite(uvs).all()
        and type(scale) in (float, int)
        and 0 < scale < np.inf,
        "invalid scalp or meters_per_unit",
    )
    xyz = np.array(vertices)[:, [0, 2, 1]] * [scale, scale, -scale]
    return xyz, np.array(uvs), np.array(triangles)


def _bind(mesh, uv, roots):
    """Resolve overlapping UV islands by matching the actual 3D root."""
    xyz, texcoords, faces = mesh
    tri = texcoords[faces]
    lo, hi = tri.min(axis=1) - 2e-6, tri.max(axis=1) + 2e-6
    order = uv[:, 0].argsort()
    u = uv[order, 0]
    error = np.full(len(roots), np.inf)
    binding = np.empty((len(roots), 3))
    for i, (start, end) in enumerate(
        zip(u.searchsorted(lo[:, 0]), u.searchsorted(hi[:, 0], side="right"), strict=True)
    ):
        ids = order[start:end]
        v = uv[ids, 1]
        ids = ids[(lo[i, 1] <= v) & (v <= hi[i, 1])]
        if not len(ids):
            continue
        a, b, c = tri[i]
        basis = np.stack([a - c, b - c])
        if abs(np.linalg.det(basis)) < 1e-14:
            continue
        ab = (uv[ids] - c) @ np.linalg.inv(basis)
        weights = np.column_stack([ab, 1 - ab.sum(axis=1)])
        # Clamp roundoff at shared edges, then test the reconstructed position.
        weights = weights.clip(0, 1)
        weights /= weights.sum(axis=1, keepdims=True)
        gap = np.linalg.norm(weights @ xyz[faces[i]] - roots[ids], axis=1)
        better = gap < error[ids]
        error[ids[better]] = gap[better]
        binding[ids[better], 0] = i
        binding[ids[better], 1:] = weights[better, :2]
    return binding, error


def _resample(curves, points):
    result = np.empty((len(curves.counts), points, 4), dtype=np.float32)
    start = 0
    for row, count in zip(result, curves.counts, strict=True):
        end = start + count
        path = curves.xyz_m[start:end]
        distance = np.linalg.norm(np.diff(path, axis=0), axis=1)
        _check(np.all(distance > 0), "zero-length AnyHair segment")
        arc = np.r_[0.0, distance.cumsum()]
        samples = np.linspace(0, arc[-1], points)
        for column, values in enumerate((*path.T, curves.radii_m[start:end])):
            row[:, column] = np.interp(samples, arc, values)
        start = end
    # The packet requires positive radii even at a perfectly tapered tip.
    np.maximum(result[:, :, 3], 1e-9, out=result[:, :, 3])
    return result


def _packet(guides, render, points):
    count = len(guides.ids)
    groom_ir._check_sizes(points, count, count, len(render.ids))
    ids = np.concatenate([guides.ids, render.ids])
    _check(len(np.unique(ids)) == len(ids), "duplicate AnyHair curve ID")
    _check(len(np.unique(guides.groups)) == count, "ambiguous AnyHair guide group")
    order = guides.groups.argsort()
    indices = np.searchsorted(guides.groups[order], render.groups)
    _check(
        np.all(indices < count) and np.array_equal(guides.groups[order[indices]], render.groups),
        "AnyHair strand without a matching guide",
    )
    sim = _resample(guides, points)
    strands = _resample(render, points)
    return groom_ir.Groom(
        sim,
        sim,
        strands,
        guides.ids,
        guides.ids,
        np.arange(count, dtype=np.uint32),
        render.ids,
        order[indices].astype(np.uint32),
    )


def convert(args):
    source = args.source.resolve(strict=True)
    _check(not args.out.exists() and not args.out.is_symlink(), "choose a new groom directory")
    manifest = source / "manifest.json"
    _check(not manifest.is_symlink(), "expected a local AnyHair manifest")
    pin = sha256(manifest)
    data = read_json(manifest)
    target = "both" if any(a["kind"] == "cards" for a in data["artifacts"]) else "groom"
    report = anyhair._check_outputs(source, target)
    _check(
        report["anyhair"] in {"1.4.1", "1.4.3"}
        and data["input_backend"] == "standalone",
        "expected a supported standalone AnyHair groom (1.4.1 or 1.4.3)",
    )
    files = {item["kind"]: source / item["path"] for item in report["artifacts"]}
    guides, render = anyhair_abc.read(files["groom"])
    packet = _packet(guides, render, args.points)
    mesh = _scalp(files["scalp"], data["input"]["meters_per_unit"])
    binding, gap = _bind(
        mesh,
        np.vstack([guides.uv, render.uv]),
        np.vstack([packet.sim_guides[:, 0, :3], packet.strands[:, 0, :3]]),
    )
    worst = float(gap.max())
    _check(worst <= 1e-5, f"AnyHair scalp root mismatch: {worst} m")
    _check(
        pin == sha256(manifest) and report == anyhair._check_outputs(source, target),
        "AnyHair input changed during import",
    )

    config = data["plan"]["config"]["groom"]
    profile = groom_ir.normalize_profile(
        dict(
            id="anyhair",
            attachment="static AnyHair scalp",
            guide_points=args.points,
            roughness=config["roughness"],
            radial_roughness=config["radial_roughness"],
        )
    )
    _check(np.all(render.groups <= 2**24), "lock ID exceeds the exact root map range")
    maps = np.zeros((len(render.ids), len(scalp.FIELDS)), dtype=np.float32)
    maps[:, :2] = render.uv
    maps[:, 2] = render.groups
    maps[:, 3] = 0.5  # Neutral study pigment. Alembic RGB is not measured melanin.
    maps[:, 4] = profile["roughness"]
    maps[:, 7:] = binding[len(guides.ids) :]
    args.out.mkdir(parents=True)
    path = args.out / "groom.astrgroom"
    groom_ir.write_packet(path, packet)
    result = dict(
        version="astrally.groom/1",
        units="metres",
        axes="right-up-toward",
        profile=profile,
        packet=path.name,
        sha256=sha256(path),
        source_sha256=pin,
        anyhair=report,
        visual_review="pending",
        max_scalp_root_error_m=worst,
        scalp=scalp.store_maps(args.out, maps, mesh[2].tolist(), 0.5, profile["roughness"]),
        **groom_ir._stats(packet),
    )
    groom_ir._save(args.out / "groom.json", result)
    return groom_ir.verified(args.out)[0]
