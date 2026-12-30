"""Closed acceptance policy for standalone, reference-based Blender masters."""

import math
import shutil
from pathlib import Path
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from PIL import Image, PngImagePlugin
from pydantic import model_validator

from astrally.costume.schema import V2, Index, Label, Note, check
from astrally.direct.event_proof import conjunction
from astrally.direct.shot import Asset as File
from astrally.movie.project import Name, Record, Sha, fingerprint, read_json, sha256
from astrally.production import art, gate_proof
from astrally.production.board import TURNAROUND, Panel, TurnaroundSheets
from astrally.production.fit import INITIAL_TARGET, _compare
from astrally.production.gates import Identity, local
from astrally.production.quality import POINT_TARGET
from astrally.production.records import save
from astrally.scripts import cel_law

TRUST_DIRECTORY = Path("/etc/astrally/masters")
ROLES = {"artist", "art_director", "modeler", "visual", "technical", "director"}
PANELS = set(TurnaroundSheets.model_fields)
# Each landmark is tested against a local anatomical length. A good torso cannot
# compensate for a misplaced eye. Left and right are the subject's own sides.
SEGMENTS = {
    "eyes": ("eye_l", "eye_r"),
    "eye_width_l": ("inner_l", "outer_l"),
    "eye_width_r": ("inner_r", "outer_r"),
    "head": ("crown", "chin"),
    "nose": ("bridge", "nose_tip"),
    "mouth": ("mouth_l", "mouth_r"),
    "jaw": ("jaw_l", "jaw_r"),
    "chin": ("nose_tip", "chin"),
    "outline": ("temple_l", "temple_r"),
    "neck": ("neck_l", "neck_r"),
    "shoulders": ("shoulder_l", "shoulder_r"),
    "waist": ("waist_l", "waist_r"),
    "pelvis": ("hip_l", "hip_r"),
    "stature": ("crown", "heel_l"),
    "shoulder_to_hip_l": ("shoulder_l", "hip_l"),
    "shoulder_to_hip_r": ("shoulder_r", "hip_r"),
    **{
        f"{a}_{b}_{side}": (f"{a}_{side}", f"{b}_{side}")
        for side in ("l", "r")
        for a, b in (("shoulder", "elbow"), ("elbow", "wrist"), ("hip", "knee"), ("knee", "heel"))
    },
}
LANDMARKS = set().union(*SEGMENTS.values())


class Point(Record):
    object: Label
    vertex: Index
    front: V2
    three_quarter: V2


class Review(Record):
    version: Literal["astrally.master-review/1"]
    actor: Name
    sheet: File
    angled: Literal["front_left", "front_right"]
    cameras: dict[Name, Label]
    points: dict[Name, Point]
    humanoit: Literal["portrait", "female-bob"]
    bases: dict[Name, Note]
    selection: Note
    likeness: Note
    anatomy: Note

    @model_validator(mode="after")
    def coverage(self):
        check(self.cameras.keys() == PANELS, "require eight cameras and five studies")
        check(len({self.cameras[v] for v in TURNAROUND}) == 8, "require distinct view cameras")
        check(self.points.keys() == LANDMARKS, "missing or unknown anatomical landmarks")
        check(
            len({(p.object, p.vertex) for p in self.points.values()}) == len(self.points),
            "duplicate landmark vertex",
        )
        return self


class Trust(Record):
    plan_sha256: Sha
    roles: dict[Name, Identity]


def authority(plan):
    path = TRUST_DIRECTORY / f"{plan.actor}.json"
    check(not path.is_symlink() and path.is_file(), f"missing independent trust: {path}")
    trust = Trust.model_validate(read_json(path))
    check(trust.plan_sha256 == fingerprint(plan.model_dump()), "reference plan changed")
    names = {" ".join(r.name.casefold().split()) for r in trust.roles.values()}
    keys = {r.public_key for r in trust.roles.values()}
    check(
        trust.roles.keys() == ROLES and len(names) == len(keys) == len(ROLES),
        "independent reviewer names and keys required",
    )
    return trust


def messages(payload):
    digest = fingerprint(payload)
    return {r: f"astrally.master-approval/1 {r} {digest}" for r in sorted(ROLES)}


def _verify(source, count):
    return cel_law.verify_program(source, count, subject="character master")


def authenticate(payload, signatures, trust):
    check(
        isinstance(signatures, dict) and signatures.keys() == ROLES,
        "missing independent master signatures",
    )
    signed = 0
    for role, message in messages(payload).items():
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.roles[role].public_key))
        try:
            key.verify(bytes.fromhex(signatures[role]), message.encode("ascii"))
            signed |= gate_proof.ROLE_BITS[role]
        except (InvalidSignature, TypeError, ValueError) as exc:
            raise ValueError(f"invalid or stale master signature: {role}") from exc

    # director | artist | art_director | modeler | visual | technical.
    # Independent of ROLES so dropping one signer also fails the proof.
    return _verify(f"(defthm master-approval ((n i64)) (requires (= n {signed})) (= n 335))", 1)


def pinned_files(plan, root):
    for ref, parent in art.dependencies(plan.sheet, root):
        source = local(root, str((parent / ref.file).relative_to(root)))
        check(sha256(source) == ref.sha256, "changed review dependency")
        yield source


def reference_size(path):
    with Image.open(path) as image:
        check(image.getexif().get(274, 1) == 1, "register upright reference images")
        rgba = image.convert("RGBA").convert("RGBa")
        check(
            rgba.getbbox() and any(a != b for a, b in rgba.getextrema()),
            f"blank reference: {path.name}",
        )
        return list(image.size)


def references(plan, root, asset, trust):
    check(plan.actor == asset.id, "wrong reference actor")
    check(all(p.object in asset.body for p in plan.points.values()), "landmark outside body")
    list(pinned_files(plan, root))
    path = plan.sheet.resolve(root)
    sheet = art.Sheet.model_validate(read_json(path))
    master = sheet.check(path.parent)
    art.portrait_guard.independent_sources(sheet.model.sha256, asset.source_sha256)
    if master.portrait or sheet.portrait:
        art.check_file(path)
    for role, name in (
        ("artist", master.creator),
        ("art_director", master.director),
        ("visual", sheet.reviewer),
    ):
        check(trust.roles[role].name == name, f"wrong {role} identity")
    check(master.actor == asset.id, "wrong character master")
    pair = master.candidates[master.selected]
    sizes = {k: reference_size(ref.resolve(path.parent)) for k, ref in sheet.images().items()}
    master_root = sheet.master.resolve(path.parent).parent
    for view, name in (("front", "front"), ("three_quarter", plan.angled)):
        width, height = reference_size(getattr(pair, view).resolve(master_root))
        check([width, height] == sizes[name], f"register {view} master to sheet canvas")
        coords = [getattr(p, view) for p in plan.points.values()]
        check(len(set(map(tuple, coords))) == len(coords), f"repeated {view} reference point")
        check(
            all(0 <= x < width and 0 <= y < height for x, y in coords), f"outside {view} reference"
        )
    return sheet, sizes


def snapshot(review, work, asset):
    """Only archive pinned dependencies. Never copy an entire project or follow links."""
    plan = Review.model_validate(read_json(review))
    trust = authority(plan)
    dest = work / "references"
    dest.mkdir()
    save(work / "plan.json", plan.model_dump())
    root = review.parent.resolve()
    for source in pinned_files(plan, root):
        output = dest / source.relative_to(root)
        output.parent.mkdir(exist_ok=True, parents=True)
        if not output.exists():
            shutil.copyfile(source, output)
    sheet, sizes = references(plan, dest, asset, trust)
    return dict(
        cameras=plan.cameras,
        sizes=sizes,
        angled=plan.angled,
        points={k: dict(object=p.object, vertex=p.vertex) for k, p in plan.points.items()},
        views={k: v.model_dump(exclude={"image"}) for k, v in sheet.views.items()},
    )


def base_evidence(plan):
    from astrally.face.fitting import prepare_humanoit
    from astrally.face.gate import inventory

    assets = inventory()
    check(plan.bases.keys() == assets["masters"].keys(), "compare every bundled body master")
    fit, _ = prepare_humanoit(plan.humanoit)
    return dict(
        inventory=fingerprint(assets),
        humanoit=fingerprint(fit),
        bases=len(plan.bases),
        vertices=fit["vertices"],
        radii=len(fit["radii"]),
        active=min(fit["active"]),
        scale=fit["placement"]["fit"]["scale"],
    )


def residuals(plan, projected):
    result = {}
    check(projected.keys() == {"front", "three_quarter"}, "missing master projections")
    for view, points in projected.items():
        check(points.keys() == LANDMARKS, f"incomplete {view} measurements")
        for label, (a, b) in SEGMENTS.items():
            u, v = (getattr(plan.points[k], view) for k in (a, b))
            length = math.dist(u, v)
            check(length > 0, f"degenerate {view} {label}")
            x, y = points[a], points[b]
            errors = (math.dist(u, x), math.dist(v, y), abs(length - math.dist(x, y)))
            result[f"{view}.{label}"] = math.ceil(max(errors) * 1_000_000 / length)
    return result


def prove(base, errors, panels):
    """Only host-generated integers enter the proof. Check failing claims in Python too."""
    check(panels.keys() == PANELS and len(TURNAROUND) == 8, "missing master captures")
    check(
        errors.keys() == {f"{v}.{k}" for v in ("front", "three_quarter") for k in SEGMENTS},
        "missing master landmarks",
    )
    limits = [
        ("base comparison", base["bases"], ">=", 2),
        ("Humanoit vertices", base["vertices"], "=", 4636),
        ("scalp samples", base["radii"], "=", 72),
        ("active masks", base["active"], ">", 0),
        ("placement", base["scale"], ">", 0),
    ]
    tolerance = round((1 - POINT_TARGET) * 1_000_000)
    groups = [
        limits,
        [(name, value, "<=", tolerance) for name, value in sorted(errors.items())],
        [
            (key, row["score_ppm"], ">=", round(INITIAL_TARGET * 1_000_000))
            for key, row in sorted(panels.items())
        ],
        [(key, row["different_pixels"], "=", 0) for key, row in sorted(panels.items())],
    ]
    laws = []
    failures = []
    for stage, tests in enumerate(groups, 1):
        claims = [f"(= n {stage})"]
        for key, val, op, target in tests:
            check(type(val) is int and 0 <= val < 2**63, f"invalid measurement: {key}")
            claims.append(f"({op} {val} {target})")
            if not {
                "=": val == target,
                ">": val > target,
                ">=": val >= target,
                "<=": val <= target,
            }[op]:
                failures.append(f"{key} ({val} expected {op} {target})")
        laws.append(
            f"(defthm master-{stage} ((n i64)) (requires (= n {stage})) {conjunction(claims)})"
        )
    check(not failures, "master workflow rejected: " + ", ".join(failures))
    return _verify("\n".join(laws), len(laws))


def freeze_captures(work, asset):
    """Remove Blender's volatile timestamps and tmp paths before signing fresh renders."""
    for key in PANELS:
        path = local(work, f"captures/{key}.png")
        with Image.open(path, formats=["PNG"]) as raw:
            check(raw.mode == "RGBA", "expected a fresh RGBA render")
            pixels = raw.tobytes()
            size = raw.size
        info = PngImagePlugin.PngInfo()
        info.add_text("astrally.source_sha256", asset.source_sha256)
        Image.frombytes("RGBA", size, pixels).save(path, pnginfo=info)
        with Image.open(path) as saved:
            check(saved.size == size and saved.tobytes() == pixels, "render pixels changed")


def measure(work, asset, data, base):
    plan = Review.model_validate(read_json(local(work, "plan.json")))
    trust = authority(plan)
    root = work / "references"
    sheet, _ = references(plan, root, asset, trust)
    check(sha256(local(work, "master.blend")) == asset.source_sha256, "changed master scene")
    errors = residuals(plan, data["projected"])
    panels = {}
    for key, ref in sheet.images().items():
        path = local(work, f"captures/{key}.png")
        panel = Panel(id=key, role="character", image=ref, direction=key, preserve=[key])
        row = _compare((root / plan.sheet.file).parent, panel, path, None, device="cpu")
        panels[key] = dict(
            capture=row["capture_sha256"],
            different_pixels=row["different_pixels"],
            score_ppm=math.floor(min(row["similarity"], row["line_detail"]["score"]) * 1_000_000),
        )
    result = prove(base, errors, panels)
    return dict(
        version="astrally.master-proof/1",
        asset=fingerprint(asset.document()),
        references=trust.plan_sha256,
        trust=fingerprint(trust.model_dump()),
        observed=fingerprint(data),
        base=base,
        errors_ppm=errors,
        panels=panels,
        lispect=result,
    ), trust


def verify_registered(folder, asset):
    record = read_json(local(folder, "approval.json"))
    plan = Review.model_validate(read_json(local(folder, "plan.json")))
    trust = authority(plan)
    payload = record["payload"]
    authority_proof = authenticate(payload, record["signatures"], trust)
    check(record["authority"] == authority_proof, "stale master authority proof")
    data = read_json(local(folder, "observed.json"))
    current, _ = measure(folder, asset, data, payload["base"])
    check(fingerprint(current) == fingerprint(payload), "stale master evidence")
