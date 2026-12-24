"""Build and audit static sportswear studies. No artistic approval is implied."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.body.posture_metrics import posture
from astrally.movie.project import sha256

STYLES = {"teal-bob": "A", "orange-curls": "B"}
PARTS = ("face", "eyes", "hair", "neck", "knees", "feet", "clothes", "hands")
ANGLES = tuple(range(0, 360, 45))
FILES = (
    "look.glb",
    "look.blend",
    "pose.npz",
    "posture.json",
    "front.png",
    "oblique.png",
    "preflight.json",
    *(f"{group}/{angle:03d}.png" for group in ("head", "body") for angle in ANGLES),
    *(f"neutral-{angle:03d}.png" for angle in (0, 90, 270, 315)),
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def inspect_pose(path):
    with np.load(path, allow_pickle=False) as data:
        points = data["pred_keypoints_3d"]
        if points.shape != (70, 3) or not np.isfinite(points).all():
            raise ValueError("Invalid pose")
        measures = {k: data[k][-1] for k in ("ear_cm", "knee_deg", "forward_bend", "trunk_cm")}
        soles = data["soles_cm"]
        if not all(np.isfinite(x).all() for x in (*measures.values(), soles)):
            raise ValueError("Invalid measurements")
        computed = posture(points[None] * [100.0, -100.0, -100.0])
        if soles.shape != (4,) or not all(
            np.allclose(x, computed[k][0], atol=1e-4) for k, x in measures.items()
        ):
            raise ValueError("Posture measurements do not match saved joints")
        blockers = []
        if not 0 <= measures["ear_cm"] <= 4 or abs(measures["trunk_cm"]) > 2.5:
            blockers.append("neck or torso outside the standing study limits")
        if not np.all((measures["knee_deg"] >= 2) & (measures["knee_deg"] <= 7)) or np.any(
            measures["forward_bend"] <= 0
        ):
            blockers.append("knee flexion or bend direction")
        if np.ptp(soles) > 0.2:
            blockers.append("heel/toe support spread exceeds 2 mm")
        return float(-points[3:5, 1].mean() + 0.024), blockers


def check_files(out, manifest):
    if manifest.get("version") != "astrally.character-study/1" or set(manifest["files"]) != set(
        FILES
    ):
        raise ValueError("Incomplete study manifest")
    expected = manifest.get("textures", {})
    if expected != {
        p.name: sha256(p) for p in (out / "textures").glob("*.png") if p.resolve() == p
    }:
        raise ValueError("Texture files differ from the pinned study")
    seen = set()
    for name in FILES:
        path = out / name
        if path.resolve() != path or sha256(path) != manifest["files"][name]:
            raise ValueError(f"Evidence changed: {name}")
        if name.startswith(("body/", "head/", "neutral-")):
            with Image.open(path, formats=["PNG"]) as im:
                pixels = hashlib.sha256(im.convert("RGB").tobytes()).digest()
                if (
                    im.size != ((512, 1024) if name.startswith("body/") else (1024, 1024))
                    or im.convert("L").getextrema()[0] == im.convert("L").getextrema()[1]
                    or pixels in seen
                ):
                    raise ValueError(f"Empty, duplicate or wrong size: {name}")
            seen.add(pixels)
    proof = read(out / "preflight.json")
    if not (
        proof.get("connected")
        and proof["preflight"]["result"]["ok"]
        and proof["fit_proof"]["result"]["ok"]
    ):
        raise ValueError("Missing MCP/Humanoit/Lispect evidence")
    if read(out / "posture.json")["pose_sha256"] != sha256(out / "pose.npz"):
        raise ValueError("Pose revision mismatch")
    from .captures import capture

    center, blockers = inspect_pose(out / "pose.npz")
    capture(out, center, verify=True, expected_maps=expected)
    return blockers


def assess(out, review=None):
    out = out.resolve()
    manifest = read(out / "study.json")
    blockers = check_files(out, manifest)
    pin = sha256(out / "study.json")
    if review is None:
        blockers.append("independent visual review missing")
    else:
        if review.get("study_sha256") != pin:
            raise ValueError("Review refers to another revision")
        maker = manifest["maker"].strip().casefold()
        reviewer = review["reviewer"].strip().casefold()
        if not reviewer or reviewer == maker:
            blockers.append("independent reviewer required")
        for part in PARTS:
            row = review.get("parts", {}).get(part, {})
            if (
                row.get("status") != "pass"
                or not row.get("observation", "").strip()
                or set(row.get("angles", [])) != set(ANGLES)
            ):
                blockers.append(f"{part}: unresolved or incomplete visual review")
    from astrally.production.face_edges import review_blockers

    blockers.extend(review_blockers(
        out, out / "look.glb", manifest["files"]["front.png"], oblique=manifest["files"]["oblique.png"]
    ))
    return dict(
        study_sha256=pin,
        diagnostic_only=True,
        blockers=blockers,
        ready_for_director=not blockers,
        director_approval="pending",
    )


def build(args):
    from astrally.blender_bridge.runner import run_blender_script
    from astrally.docs.production import anime_3d_shortcuts
    from astrally.face.workflow import preflight

    from .captures import capture

    guide = anime_3d_shortcuts()
    pose = args.pose.resolve(strict=True)
    report = read(pose / "report.json")
    if (
        report.get("version") != "astrally.posture-fix/1"
        or sha256(pose / "pose.npz") != report["pose_sha256"]
        or sha256(pose / "body.glb") != report["glb_sha256"]
    ):
        raise ValueError("Expected unchanged posture-fix outputs")
    maker = args.maker.strip()
    if not maker:
        raise ValueError("Missing maker identity")
    center, issues = inspect_pose(pose / "pose.npz")
    if issues:
        raise ValueError(", ".join(issues))
    refs = (args.front_art, args.oblique_art)
    if [sha256(r) for r in refs] != [a["image_sha256"] for a in report["sources"]]:
        raise ValueError("Artwork differs from the two posture inputs")
    out = args.out.resolve()
    if out.exists():
        raise ValueError("Choose a new study directory")
    evidence = preflight(pose, "female-bob")
    out.mkdir(parents=True)
    (out / "Anime3DShortcuts.md").write_text(guide, encoding="utf-8")
    write(out / "preflight.json", evidence)
    write(out / "posture.json", report)
    (out / "pose.npz").write_bytes((pose / "pose.npz").read_bytes())
    for src, label in zip(refs, ("front", "oblique"), strict=True):
        with Image.open(src) as im:
            im.convert("RGB").save(out / (label + ".png"))
    result = run_blender_script(
        Path(__file__).with_name("_blender.py"),
        [
            STYLES[args.style],
            str(out / "pose.npz"),
            str(out),
            *(["--texture"] if args.texture else []),
            *(["--rounded"] if args.head_profile == "rounded" else []),
        ],
        blender_args=["--factory-startup", "--disable-autoexec"],
    )
    (out / "blender.log").write_text(result.stdout + "\n" + result.stderr)
    if result.exit_code:
        raise ValueError(f"Blender failed. Inspect {out / 'blender.log'}")
    capture(out, center)
    files = {n: sha256(out / n) for n in FILES}
    maps = {p.name: sha256(p) for p in sorted((out / "textures").glob("*.png"))}
    if args.texture and not maps:
        raise ValueError("No texture maps baked")
    write(
        out / "study.json",
        dict(
            version="astrally.character-study/1",
            maker=maker,
            textures=maps,
            head_profile=args.head_profile,
            style=args.style,
            files=files,
            head_center_y=center,
            angles=ANGLES,
            diagnostic_only=True,
        ),
    )
    write(
        out / "review-template.json",
        dict(
            study_sha256=sha256(out / "study.json"),
            reviewer="",
            parts={p: dict(status="unreviewed", observation="", angles=[]) for p in PARTS},
        ),
    )
    return assess(out)


def command(args):
    try:
        if args.action == "build":
            result = build(args)
        else:
            result = assess(args.study, read(args.review) if args.review else None)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if args.action == "build" or result["ready_for_director"] else 2
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
        ImportError,
    ) as exc:
        print(f"character-study: {exc}", file=sys.stderr)
        return 2


def register(commands):
    p = commands.add_parser(
        "character-study", help="Static ViT-H sportswear studies and visual review"
    )
    p.set_defaults(func=command)
    actions = p.add_subparsers(dest="action", required=True)
    b = actions.add_parser(
        "build", help="Build one standing study in Blender and capture eight views"
    )
    b.add_argument("pose", type=Path, help="Verified posture-fix directory")
    b.add_argument("--front-art", type=Path, required=True)
    b.add_argument("--oblique-art", type=Path, required=True)
    b.add_argument("--maker", required=True)
    b.add_argument("--head-profile", choices=("rounded", "athletic"), default="rounded")
    b.add_argument(
        "--texture",
        action="store_true",
        help="Bake reference garment folds and stylized surface maps",
    )
    b.add_argument("--style", choices=STYLES, required=True)
    b.add_argument("-o", "--out", type=Path, required=True)
    v = actions.add_parser("check", help="Check exact candidate files and independent observations")
    v.add_argument("study", type=Path)
    v.add_argument("--review", type=Path)
