"""Prepare a project-local, editable eight-view study. Never run project code over MCP."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from astrally.export.scene_transfer import Glb
from astrally.production.output_check import MAX_BYTES, decode_still, digest, read_bounded

ANGLES = list(range(0, 360, 45))


def inspect_head(glb: Glb, name: str) -> dict:
    """Local +Z portrait. Compare sampled UV bins only within the same base image."""
    nodes = [n for n in glb.doc["nodes"] if n.get("name") == name and "mesh" in n]
    if len(nodes) != 1:
        raise ValueError("Supply one unique head mesh node name")
    mesh = glb.doc["meshes"][nodes[0]["mesh"]]
    positions, faces = [], []
    front, rear = set(), set()
    skipped = 0
    offset = 0
    index_count = 0
    for part in mesh["primitives"]:
        attrs = part["attributes"]
        pos = glb.array(attrs["POSITION"], "VEC3")
        indices = glb.indices(part, len(pos))
        if len(indices) % 3 or not np.isfinite(pos).all() or indices.max() >= len(pos):
            raise ValueError("Invalid head triangles")
        index_count += indices.size
        if offset + len(pos) > 500_000 or index_count > 3_000_000:
            raise ValueError("Head too large for interactive inspection")
        tri = indices.reshape(-1, 3).astype(np.int64)
        positions.append(pos)
        faces.append(tri + offset)
        offset += len(pos)
        if "material" not in part:
            continue
        mat = glb.doc["materials"][part["material"]]
        tex = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if not tex:
            continue
        if "KHR_texture_transform" in tex.get("extensions", {}):
            skipped += 1
            continue
        image = glb.doc["textures"][tex["index"]]["source"]
        uv = glb.array(attrs[f"TEXCOORD_{tex.get('texCoord', 0)}"], "VEC2")
        if len(uv) != len(pos) or not np.isfinite(uv).all() or uv.min() < 0 or uv.max() > 1:
            raise ValueError("Expected a non-tiling head UV map in [0,1]")
        a, b, c = pos[tri].astype(float).transpose(1, 0, 2)
        normal = np.cross(b - a, c - a)
        cutoff = np.linalg.norm(normal, axis=1) * 0.25
        bins = np.rint(uv * 1024).astype(np.int64)
        keys = bins[:, 0] + 1025 * bins[:, 1]
        for selected, target in ((normal[:, 2] > cutoff, front), (normal[:, 2] < -cutoff, rear)):
            target.update((image, int(k)) for k in np.unique(keys[tri[selected]]))

    # Weld duplicated seam vertices for edge counts, without modifying the GLB.
    xyz = np.concatenate(positions).astype(float)
    span = np.ptp(xyz, axis=0).max()
    if not span:
        raise ValueError("Empty head volume")
    _, weld = np.unique(
        np.rint((xyz - xyz.min(axis=0)) * (1e6 / span)), axis=0, return_inverse=True
    )
    triangles = weld.ravel()[np.concatenate(faces)]
    edges = np.sort(
        np.concatenate([triangles[:, pair] for pair in ((0, 1), (1, 2), (2, 0))]), axis=1
    )
    _, counts = np.unique(edges[:, 0] * len(xyz) + edges[:, 1], return_counts=True)
    return dict(
        node=name,
        boundary_edges=int((counts == 1).sum()),
        nonmanifold_edges=int((counts > 2).sum()),
        transformed_maps_not_checked=skipped,
        portrait_samples=len(front),
        rear_samples=len(rear),
        shared_uv_samples=len(front & rear),
        inspect="Check clay and texture from below at 135°, 180°, 225°. "
        "Shared bins suggest duplicated pigment. Zero cannot prove visibility or fit.",
    )


def study(
    *, views: list[Path] | None, model: Path | None, head: str | None, out: Path | None
) -> dict:
    if head is not None and not model:
        raise ValueError("head requires model")
    if out and (not model or not views):
        raise ValueError("out needs both a seed GLB and eight registered views")
    report = dict(
        workflow="hybrid-turntable",
        guide="img2threejs",
        diagnostic_only=True,
        art_approved=False,
        angles=ANGLES,
        example=dict(
            views=[f"views/{a}.png" for a in ANGLES], model="seed.glb", head="Head", out="study-01"
        ),
        steps=[
            "Pin original views and masks. Use astrally_turntable for a video. Preserve art gates.",
            "Author one img2threejs parts spec and export a static GLB. Check all views in clay.",
            "Supply views, model and a new out. Align cameras and choose garment meshes.",
            "Bake visible detail into fixed UVs. Protect the nape. Reopen the GLB.",
            "Check 360° body/head, nape, holdouts, moving light and astrally_face_edges.",
        ],
    )
    payloads = {}
    if views is not None:
        if len(views) != len(ANGLES):
            raise ValueError("Expected eight views")
        seen = set()
        report["views"] = []
        for angle, path in zip(ANGLES, views, strict=True):
            raw = read_bounded(path, MAX_BYTES)
            image, fmt = decode_still(raw)
            fingerprint = digest(image.tobytes())
            if fingerprint in seen:
                raise ValueError("Duplicate view. Supply eight distinct directions")
            seen.add(fingerprint)
            filename = f"{angle}.{fmt.lower()}"
            report["views"].append(
                dict(yaw=angle, file=filename, size=image.size, sha256=digest(raw))
            )
            payloads[filename] = raw
    if model:
        raw = read_bounded(model, 128 * 1024**2)
        glb = Glb(raw)
        names = [n.get("name", "") for n in glb.doc["nodes"] if "mesh" in n]
        report["model"] = dict(
            sha256=digest(raw),
            mesh_nodes=len(names),
            head_candidates=[
                n[:120]
                for n in names
                if any(s in n.casefold() for s in ("head", "face", "頭", "顔"))
            ][:12],
        )
        if head is not None:
            report["head"] = inspect_head(glb, head)
        payloads["seed.glb"] = raw
    if out:
        template = Path(__file__).with_name("img2threejs.html").read_bytes()
        out.mkdir(parents=True, exist_ok=False)
        for name, data in payloads.items():
            (out / name).write_bytes(data)
        (out / "study.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (out / "index.html").write_bytes(template)
        report["next"] = (
            "Open index.html with local Three.js modules as described in the guide. "
            "Review alignment before baking. Nothing was executed."
        )
    else:
        report["next"] = "Read astrally_guide(name='img2threejs'). Omit out to inspect inputs only."
    return report
