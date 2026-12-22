"""Opt-in game mesh checks on the reopened creation draft."""

from pathlib import Path
from typing import Annotated

from pydantic import Field

from astrally.movie.project import Record, Sha, Text
from astrally.scripts.cel_law import verify_program


class GameMesh(Record):
    uv: Text
    max_triangles: int = Field(gt=0, le=2**31 - 1)
    min_quad_percent: int = Field(ge=0, le=100)
    max_texels: int | None = Field(default=None, gt=0, le=2**40)


Count = Annotated[int, Field(ge=0, lt=2**32)]
PBR = ("base_color", "roughness", "metallic", "normal")


class PackedMap(Record):
    sha256: Sha
    texels: int = Field(gt=0, le=8192**2)


class Measurement(Record):
    uv: Text
    layout_sha256: Sha
    cage_sha256: Sha
    faces: Count
    quads: Count
    triangles: Count
    valid_uv: Count
    slots: list[Count] = Field(min_length=1)
    maps: dict[str, dict[str, PackedMap]]


DETAIL = {
    "face": "Preserve expression loops and smooth stylized skin. Check profile and symmetry.",
    "hair": "Separate from the head. Prioritize clump silhouette and back views over relief.",
    "cloth": "Preserve seams, folds and contacts. Bake fine weave after UV review.",
    "accessory": "Separate moving attachments. Preserve edges, fastening and relief.",
    "character": "Separate independently driven hair, face and clothing before retopology.",
}


def plan(part) -> dict:
    return dict(
        **part.game_mesh.model_dump(exclude_none=True),
        backend="Lispect",
        status="pending",
        detail=DETAIL.get(part.kind, "Protect silhouette, moving pieces and material boundaries."),
        objects=part.objects,
        steps=[
            "Check separate references including back and sides",
            "Retopologize, unwrap and check the saved mesh before texturing",
            "Bind clean base_color, roughness, metallic and normal with surface texture",
            "Keep lit reference separate. Recheck packed maps, deformation and relighting",
        ],
    )


def verify(parts, saved, digest):
    required = {name: part for name, part in parts.items() if part.game_mesh}
    if not required:
        return {}
    rows = saved.get("game_meshes")
    if not isinstance(rows, dict) or rows.keys() != required.keys():
        raise ValueError("Missing or unexpected game mesh measurements")
    checks, details, totals = [], [], {}
    for name, part in required.items():
        spec = part.game_mesh
        objects = rows[name]
        if not isinstance(objects, dict) or not objects or objects.keys() != set(part.objects):
            raise ValueError(f"{name}: incomplete game mesh object coverage")
        triangles = texels = slots = covered = 0
        cap = spec.max_texels or 0
        for label, raw in objects.items():
            row = Measurement.model_validate(raw)
            expected = {str(slot) for slot in row.slots} if cap else set()
            if (
                row.uv != spec.uv
                or row.maps.keys() != expected
                or len(set(row.slots)) != len(row.slots)
            ):
                raise ValueError(f"{name}/{label}: invalid UV or material slot coverage")
            f, q, n, valid = row.faces, row.quads, row.triangles, row.valid_uv
            checks.append(f"(game-topology {f} {q} {spec.min_quad_percent} {n} {valid})")
            if q * 100 < spec.min_quad_percent * f or valid != n or not f or not n:
                details.append(f"{name}/{label} quads {q}/{f}, valid UV {valid}/{n}")
            triangles += n
            slots += len(row.slots)
            covered += len(row.maps)
            for slot, channels in row.maps.items():
                sizes = {kind: ref.texels for kind, ref in channels.items()}
                texels += sum(sizes.values())
                args = " ".join(str(sizes.get(kind, 0)) for kind in PBR)
                checks.append(f"(game-pbr {args})")
                if missing := set(PBR) - sizes.keys():
                    details.append(f"{name}/{label} slot {slot} missing {sorted(missing)}")
        if max(triangles, texels) >= 2**63:
            raise ValueError(f"{name}: game mesh budget exceeds integer range")
        checks.append(
            f"(game-budget {triangles} {spec.max_triangles} {texels} {cap} {slots} {covered})"
        )
        if triangles > spec.max_triangles or texels > cap or (cap and slots != covered):
            details.append(
                f"{name} triangles {triangles}/{spec.max_triangles}, "
                f"texels {texels}/{cap}, PBR slots {covered}/{slots}"
            )
        totals[name] = dict(triangles=triangles, texels=texels if cap else None)
    law = Path(__file__).with_suffix(".lisp").read_text()
    source = law + (
        f"\n(defthm reopened-game-meshes ((parts i64)) (requires (= parts {len(required)}))\n"
        f"  (and (= parts {len(rows)}) {' '.join(checks)}))\n"
    )
    proof = verify_program(source, 4, subject="game mesh " + ", ".join(details))
    return {"game_mesh_guard": dict(**proof, source_sha256=digest, totals=totals)}
