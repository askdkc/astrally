"""Board construction studies and measured Fab reference profiles for the studio gateway."""

from pathlib import Path

from pydantic import Field

from astrally.direct.shot import Asset
from astrally.docs.production import production_root
from astrally.movie.project import Name, Record, Text, read_json, sha256

ORIGIN = "https://x.com/tukiyomi_shion/status/2138107811972411875"
CATALOG = {
    "sources.json": "fdfde8228cc06710b036d4375ce6f7a4e4067e1625980192c91ea88cffc8042b",
    "inspection.json": "4b173397f10dadaf5802b2908aa84a76a08a7dc08f0f29a518757bdb2b90e76b",
}
# Select an inspected native file per use, never a whole listing by its title.
SAMPLES = {
    "anime-head": (".blend", "eyelid and mouth loop flow"),
    "ears": (".blend", "ear contour at each level of detail"),
    "female": (".fbx", "body quad flow"),
    "male": (".fbx", "body topology only, unrefined AI mesh"),
    "hair-06": (".fbx", "hair masses and UV coverage"),
    "hair-17": (".fbx", "hair layers and UV coverage"),
    "maiden-moo": (".glb", "separate costume components"),
    "modern": (".blend", "lightweight game deformation"),
    "paladin": (".blend", "equipment skin and control versus deform bones"),
    "witch": (".blend", "costume binding and control versus deform bones"),
}
GUIDE = (
    "Use the approved art as the identity target. Fab profiles are engineering comparisons "
    "only. Never copy their designs or treat polygon or bone counts as quality thresholds. "
    "Check eight full and eight head views, crown and hair ties, hands (palm and back), "
    "shoes (side and sole), collar, cuffs, overlapping layers and both faces of fasteners. "
    "For construction keep lips gently closed and corners level with the lip seam center "
    "in every visible view and mouth_shape. Reject raised corners, even on one side. "
    "Reserve smiles for separate expression studies and rig tests. "
    "Reject unsupported omissions. When varying cheek width keep camera and individual "
    "eye, nose and mouth dimensions fixed. Compare pupil spacing and cheek width against "
    "the original and alternatives. Never prescribe a percentage. Inspect smile, run and "
    "wave separately on the same rig from front, oblique and profile."
)


def profiles():
    root = production_root() / "examples/fab-assets"
    for name, pin in CATALOG.items():
        path = root / name
        if path.resolve() != path or sha256(path) != pin:
            raise ValueError(f"Changed Fab reference catalog: {name}")
    sources = {v["id"]: v for v in read_json(root / "sources.json")["assets"]}
    report = read_json(root / "inspection.json")
    rows = {}
    for key, (suffix, purpose) in SAMPLES.items():
        item = sources[key]
        (row,) = (r for r in report["assets"][key]["imports"] if r["file"].lower().endswith(suffix))
        (file,) = (p for p in item["files"] if Path(p["path"]).name == row["file"])
        meshes = [
            m for m in row["meshes"] if m["faces"] and not m["name"].startswith(("Text_", "WGT-"))
        ]
        if (
            not row["import_and_uv"]
            or row["issues"]
            or not meshes
            or any(
                not m["uv_maps"] or m["degenerate_faces"] or m["edges_over_two_faces"]
                for m in meshes
            )
        ):
            raise ValueError("Unresolved Fab comparison sample: " + key)
        rows[key] = dict(
            purpose=purpose,
            source=item["source"],
            creator=item["creator"],
            license=item["license"],
            sha256=file["sha256"],
            meshes=len(meshes),
            **{
                n: sum(m[n] for m in meshes)
                for n in ("quads", "triangles", "faces", "loose_vertices")
            },
            **{k: row[k] for k in ("bones", "deform_bones", "skinned_meshes", "actions")},
        )
        if key == "ears":
            rows[key]["lod_triangles"] = [m["triangles"] for m in meshes]
    return dict(
        origin=ORIGIN, instructions=GUIDE, blender=report["blender"], fab=rows, art_approved=False
    )


class Width(Record):
    panel: Name
    cheek_px: int = Field(gt=0)
    pupils_px: int = Field(gt=0)
    eye_px: int = Field(gt=0)
    nose_px: int = Field(gt=0)
    mouth_px: int = Field(gt=0)


class FaceMask(Record):
    mask: Asset
    panel_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    crop: list[int] = Field(min_length=4, max_length=4)
    hidden: dict[Text, Text]
    origin: str = Field(pattern="^(original|approved_design)$")
    reviewed_by: Text
    reviewed: bool


class Construction(Record):
    face_masks: dict[Name, FaceMask] | None = None
    heads: dict[Name, Name]
    crown: Name
    hand_back: Name
    palm: Name
    shoe_side: Name
    sole: Name
    layers_inside_out: list[Name] = Field(min_length=1)
    details: dict[Name, Name]
    absent: dict[Name, Text]
    width_trials: list[Width] | None = None
    width_choice: Text | None = None

    def studies(self):
        from .board import TURNAROUND

        if self.heads.keys() != TURNAROUND.keys():
            raise ValueError("Require eight separate head projections")
        expected = {"collar", "cuffs", "fastener_front", "fastener_back", "hair_tie"}
        if (
            self.details.keys() | self.absent.keys() != expected
            or self.details.keys() & self.absent.keys()
        ):
            raise ValueError("Document every construction detail or justify its absence")
        if ("fastener_front" in self.details) != ("fastener_back" in self.details):
            raise ValueError("Show both sides of the fastener")
        rows = {"head_" + k: v for k, v in self.heads.items()}
        rows.update(
            {k: getattr(self, k) for k in ("crown", "hand_back", "palm", "shoe_side", "sole")}
        )
        rows.update(self.details)
        rows.update({f"layer_{i}": v for i, v in enumerate(self.layers_inside_out)})
        if self.width_trials is not None:
            trials = self.width_trials
            if (
                not self.width_choice
                or len({t.cheek_px for t in trials}) < 3
                or len({(t.eye_px, t.nose_px, t.mouth_px) for t in trials}) != 1
            ):
                raise ValueError("Compare original and two cheek widths with fixed feature sizes")
            rows.update({f"width_{i}": t.panel for i, t in enumerate(trials)})
        elif self.width_choice:
            raise ValueError("Missing face width trials")
        return rows


def studies(design, root):
    from .board import inspect_still
    from .gate_evidence import _still

    if not design.construction or design.construction.keys() != design.cast.keys():
        raise ValueError("Provide construction studies for every actor in the v3 board")
    panels = {p.id: p for p in design.panels}
    seen = set()
    for sheet in design.cast.values():
        for name in sheet.model_dump().values():
            inspect_still(panels[name].image, root, name, seen=seen)
    images = []
    for actor, pack in design.construction.items():
        if pack.face_masks is not None:
            from .face_edges import ANGLES, _check_masks, _image, unpack

            if pack.face_masks.keys() != set(ANGLES):
                raise ValueError("Pin all eight independent face masks")
            for direction, m in pack.face_masks.items():
                panel = panels[getattr(design.cast[actor], direction)]
                if not m.reviewed:
                    raise ValueError("Unreviewed face mask")
                if m.panel_sha256 != panel.image.sha256:
                    raise ValueError("Face mask belongs to a different projection")
                left, top, right, bottom = m.crop
                w, h = inspect_still(panel.image, root, panel.id)
                bits = _image(root, m.mask.model_dump(), True)
                if (
                    not (0 <= left < right <= w and 0 <= top < bottom <= h)
                    or bits.shape != (bottom - top, right - left)
                    or not bits.any()
                ):
                    raise ValueError(f"Invalid face mask crop for {direction}")
                _check_masks(unpack(bits))
        sizes = {}
        for role, name in pack.studies().items():
            if name not in panels or panels[name].role not in ("detail", "costume"):
                raise ValueError(f"{actor}.{role}: missing detail or costume study")
            asset = panels[name].image
            sizes[name] = inspect_still(asset, root, name, seen=seen)
            _still(asset.resolve(root), set())
            images.append((f"{actor} {role} {name}", asset.resolve(root)))
        if len({sizes[v] for v in pack.heads.values()}) != 1:
            raise ValueError("Changed head projection canvas")
        if pack.width_trials and (
            len({sizes[v.panel] for v in pack.width_trials}) != 1
            or any(
                max(t.pupils_px, t.eye_px, t.nose_px, t.mouth_px) >= t.cheek_px
                or t.cheek_px > sizes[t.panel][0]
                for t in pack.width_trials
            )
        ):
            raise ValueError("Invalid width trial measurements or framing")
    return images


def references(spec):
    from .studio_job import character_board

    lock = spec.artwork.check()
    design = character_board(lock).board
    data = {
        k: v.model_dump(exclude_none=True, exclude={"face_masks"})
        for k, v in design.construction.items()
    }
    conditions = {
        p.id: dict(direction=p.direction, preserve=p.preserve)
        for p in design.panels
        if p.role in ("character", "detail", "costume")
    }
    return dict(**profiles(), construction=data, art_direction=conditions), studies(
        design, lock.parent
    )


class Control(Record):
    bone: Text
    axis: str = Field(pattern="^[XYZ]$")
    degrees: list[float] = Field(min_length=3, max_length=3)


class Performance(Record):
    rig: Text
    smile: list[Control] = Field(min_length=1, max_length=24)
    wave: list[Control] = Field(min_length=2, max_length=24)
    run: list[Control] = Field(min_length=4, max_length=40)

    def validate_controls(self, bones):
        from math import isfinite

        for action in ("smile", "wave", "run"):
            controls = getattr(self, action)
            if len(set(c.bone for c in controls)) != len(controls):
                raise ValueError("Use one test axis per bone")
            for c in controls:
                if (
                    c.bone not in bones
                    or len(set(c.degrees)) < 2
                    or any(not isfinite(v) or abs(v) > 155 for v in c.degrees)
                ):
                    raise ValueError(f"Invalid {action} test control {c.bone}")
                if isinstance(bones, dict):
                    b = bones[c.bone]
                    if c.axis != b.axis or max(map(abs, c.degrees)) > b.flex:
                        raise ValueError(f"Outside approved joint limits: {c.bone}")


PROBES = (
    "Provide performance for every actor. On the same rig specify local rotation offsets in "
    "degrees at three ordered diagnostic poses for smile (mouth corners), run (opposed left "
    "and right legs, arms and knees), wave (arm, elbow and wrist). Use distinct controls, "
    "one axis per bone and stay inside each joint's flex range. Include real facial bones. "
    "Use actor-armature (replace actor with its ID) for a new rig. Block unsupported actions."
)


def comparison(audit, rigged):
    rows = profiles()["fab"]
    meshes = audit["topology"]
    total = {k: sum(m[k] for m in meshes.values()) for k in ("faces", "quads", "triangles")}
    issues = [
        k
        for k, m in meshes.items()
        if (
            not m["faces"]
            or not m["uv_maps"]
            or m["degenerate_faces"]
            or m["edges_over_two_faces"]
            or m["loose_vertices"]
            or not m["finite"]
        )
    ]
    rigs = audit["rigs"]
    bones = sum(r["bones"] for r in rigs.values())
    deform = sum(r["deform_bones"] for r in rigs.values())
    bound = sum(len(r["skin"]) for r in rigs.values())
    if rigged and (not 0 < deform <= bones or not bound):
        issues.append("unbound rig")
    actual = dict(**total, bones=bones, deform_bones=deform, skinned_meshes=bound)
    by_part = {}
    for name, m in meshes.items():
        role = m.get("role")
        targets = {
            "hair": ["hair-06", "hair-17"],
            "el": ["ears"],
            "er": ["ears"],
            "face": ["anime-head"],
            "garment": ["maiden-moo"],
            "body": ["female", "male"],
        }.get(role, [])
        if targets:
            by_part[name] = {
                k: dict(
                    triangles=m["triangles"],
                    reference_triangles=rows[k].get("lod_triangles", rows[k]["triangles"]),
                    quad_fraction=m["quads"] / max(1, m["faces"]),
                    reference_quad_fraction=rows[k]["quads"] / rows[k]["faces"],
                )
                for k in targets
            }
    return dict(
        by_part=by_part,
        actual=actual,
        issues=issues,
        passed=bool(meshes) and not issues,
        differences={
            k: {n: actual[n] - r[n] for n in actual} for k, r in rows.items() if r["bones"]
        },
        scope="Whole asset counts for context only. Compare topology by region, not totals.",
    )


def handoff():
    from astrally.docs import japanimation

    folder = production_root() / ".agents/skills/japanimation-workflow/references"
    return dict(
        character_3d=japanimation.character_3d(folder),
        character_pack=japanimation.character_pack(folder),
        character_prompt=japanimation.character_prompt(folder),
        worksheet=japanimation.character_sheet(folder),
    )
