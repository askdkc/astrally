"""Host adapter for a registered, self-contained eight-view Blender portrait."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from astrally.movie.project import fingerprint, read_json, sha256
from astrally.scripts.cel_law import verify_program

from . import ai_team, face_edges, face_replay, face_review, gateway, host_policy, overlay
from .board import write_once
from .gates import local

ANGLES = face_edges.ANGLES
PARTS = ("xl", "xr", "il", "ir", "el", "er", "hair", "texture")
MINIMUM = 980000


def inputs(path, guides):
    """Only selected data files. No project script is imported or executed."""
    path = path.absolute()
    host_policy.enforce([path, *guides])
    if path.resolve() != path or path.name != "registration.json":
        raise ValueError("Expected unlinked registration.json")
    data = read_json(path)
    face_replay.Registration.model_validate(data)
    if set(data["views"]) != set(ANGLES) or data["projection"] != "board":
        raise ValueError("Expected eight native registered board views")
    root = path.parent
    verifier = local(root, "verifier.json")
    review = read_json(verifier)
    if (
        review.get("decision") != "approved_for_fixed_comparative_measurement_only"
        or review["registration_sha256"] != sha256(path)
        or review["model_sha256"] != data["source"]["sha256"]
    ):
        raise ValueError("Independent measurement binding missing or stale")
    source = face_edges._file(root, data["source"])
    if source.suffix.lower() != ".blend" or source.parent != root:
        raise ValueError("Expected self-contained Blender file")
    files = {"registration.json": path, "verifier.json": verifier, source.name: source}
    art = {}
    for k, v in data["views"].items():
        art[k] = face_edges._file(root, v["panel"])
        with Image.open(art[k]) as image:
            if v["crop"] != [0, 0, *image.size] or image.width != image.height:
                raise ValueError("Expected square uncropped portrait panel")
        for field in ("panel", "reference_parts"):
            f = face_edges._file(root, v[field])
            files[v[field]["file"]] = f
    if any(n.startswith("Lashes.") for n in data["objects"]) and not guides:
        raise ValueError("Supply approved lash guides")
    for i, p in enumerate(guides):
        if p.absolute() != p.resolve(strict=True) or not p.is_file():
            raise ValueError("Invalid lash guide")
        files[f"guides/{i}.json"] = p
    if guides:
        angles = set()
        for guide in guides:
            data = read_json(guide)
            if angles.intersection(data):
                raise ValueError("Repeated guide angle")
            angles.update(data)
        if angles != {"front", "front_left", "front_right", "left", "right"}:
            raise ValueError("Require all five visible eye views")
    return files, art


def gold_bars(image):
    """Measure the two amber slide facets above the eyes, excluding skin and earrings."""
    import cv2

    rgb = np.asarray(image.convert("RGB"))
    h, s, v = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    mask = ((h >= 12) & (h <= 31) & (s > 90) & (v > 120)).astype("uint8")
    mask[round(0.33 * len(mask)) :] = 0
    _, ids, stats, _ = cv2.connectedComponentsWithStats(mask)
    components = [
        (int(y), int(x), int(w), int(height), int(area), j)
        for j, (x, y, w, height, area) in enumerate(stats[1:], 1)
        if area >= 40
    ]
    return [(row[:-1], ids == row[-1]) for row in sorted(components)]


def exposure_plan(views):
    if set(views) != set(ANGLES):
        raise ValueError("Require complete angular track")
    widths = []
    for k in ANGLES:
        with Image.open(views[k]) as image:
            widths.append([b[0][2] for b in gold_bars(image)])
    if any(len(w) not in (0, 2) for w in widths):
        raise ValueError("Ambiguous paired hair slide measurement")
    knots = np.asarray([w or [0, 0] for w in widths])
    samples = []
    for i, x in enumerate(knots):
        for u in (0, 0.25, 0.5, 0.75):
            w = u * u * (3 - 2 * u)
            samples.append(
                [45 * (i + u), *np.round((1 - w) * x + w * knots[(i + 1) % 8], 3).tolist()]
            )
    return dict(
        unit="native pixels",
        feature="two gold hair slides, visible widths",
        yaw_order=list(ANGLES),
        measured=widths,
        proposal=(
            "Same hardware, continuous angular correction. Cubic Hermite interpolation "
            "of exposure, zero tangent at each key. Intermediate values are design targets "
            "and require separate CG verification."
        ),
        target_yaw_upper_lower=samples,
    )


def amber(image):
    """Gold drop silhouettes below the temples, including far-side visibility."""
    import cv2

    rgb = np.asarray(image.convert("RGB"))
    h, s, v = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    m = ((h > 6) & (h <= 32) & (s > 160) & (v > 115)).astype("uint8")
    m[: round(len(m) * 557 / 1254)] = 0
    m[round(len(m) * 715 / 1254) :] = 0
    _, labels, region, _ = cv2.connectedComponentsWithStats(m)
    return sorted(
        [
            (int(x), int(y), int(w), int(height), int(area), labels == i)
            for i, (x, y, w, height, area) in enumerate(region[1:], 1)
            if area > 70
        ],
        key=lambda r: r[0],
    )


def compare_drops(ref, capture):
    a, b = amber(ref), amber(capture)
    vals = [face_edges.compare(u[-1], v[-1])["f1"] for u, v in zip(a, b, strict=False)]
    score = min(vals, default=1.0) if len(a) == len(b) else 0.0
    return dict(
        reference=[row[:-1] for row in a],
        capture=[row[:-1] for row in b],
        f1=vals,
        score=int(1000000 * score),
    )


def thresholds(anchors=None):
    checks = {"face_replay": 1000000, "pixel_match": 1000000, "lashes": MINIMUM}
    if anchors:
        checks["earring_binding"] = 1000000
        for k in ANGLES:
            checks[k + ".earring.f1"] = MINIMUM
    checks.update(cheek_clearance=1000000, lash_binding=1000000)
    for k in ANGLES:
        checks[k + ".slide.f1"] = MINIMUM
        checks[k + ".lower_hair.f1"] = MINIMUM
        for part in PARTS:
            for metric in ("f1", "rgb"):
                checks[f"{k}.{part}.{metric}"] = MINIMUM
    return {"portrait": checks}


def adapter_pin():
    from . import face_passes

    return fingerprint(
        [
            sha256(Path(p))
            for p in (
                __file__,
                face_replay.WORKER,
                face_replay.__file__,
                face_edges.__file__,
                face_passes.__file__,
                face_review.__file__,
                Path(__file__).with_name("_portrait_edit.py"),
                Path(__file__).with_name("_portrait_probe.py"),
            )
        ]
    )


def check_inputs(project, plan):
    from .supervision import files

    if files(project / "portrait") != plan.blender:
        raise ValueError("Changed Blender registration bundle")
    data = read_json(project / "portrait/registration.json")
    for k in ANGLES:
        if data["views"][k]["panel"]["sha256"] != plan.references[plan.views[k].reference]:
            raise ValueError("Changed registered artwork")


def measure_lashes(root, k, strokes):
    import cv2

    from .face_passes import _crypto_id

    out = {}
    with np.load(root / "replay" / (k + "-passes.npz")) as p:
        ids = json.loads(str(p["ids"]))
        samples = p["crypto"]
        for n, token in ids.items():
            if not n.startswith("Lashes."):
                continue
            _, side, lid = n.split(".")
            paths = strokes.get(k, {}).get(side, {}).get(lid, [])
            mask = samples[..., ::2].view(np.uint32) == _crypto_id(token)
            vis = np.where(mask, samples[..., 1::2], 0).sum(axis=2) >= 0.125
            if not paths:
                out[n + ".hidden"] = int(not vis.any()) * 1000000
                continue
            near = cv2.distanceTransform((~vis).astype("uint8"), cv2.DIST_L2, 0) <= 2
            target = np.zeros(vis.shape, "uint8")
            for i, pts in enumerate(paths):
                line = (
                    cv2.polylines(np.zeros_like(target), [np.asarray(pts, np.int32)], False, 1) > 0
                )
                out[n + f".stroke{i}"] = int(near[line].sum()) * 1000000 // max(1, int(line.sum()))
                target[line] = 1
            hit = cv2.distanceTransform(1 - target, cv2.DIST_L2, 0) <= 2
            out[n + ".precision"] = int(hit[vis].sum()) * 1000000 // max(1, int(vis.sum()))
    return out


def composite_white(image, destination):
    """Source-over on opaque white in the display space of the locked board."""
    rgba = overlay._still(image, subject=True)
    rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    with destination.open("xb") as out:
        rgb.save(out, format="PNG")
    return np.asarray(overlay._still(destination), np.int32)


def metrics(root, report, strokes, *, white=False, anchors=None):
    if not report["provenance_verified"]:
        raise ValueError("Unverified Blender replay")
    scores = {"face_replay": 1000000 * int(report["passed"]), "pixel_match": 1000000}
    lashes = {}
    gallery = []
    for k in ANGLES:
        directory = root / "replay"
        ref = directory / (k + "-reference.png")
        image = directory / (k + "-capture.png")
        overlay.compare(ref, image, root / k)
        if anchors:
            drops = compare_drops(Image.open(ref), Image.open(image))
            write_once(root / k / "earrings.json", drops)
            scores[k + ".earring.f1"] = drops["score"]
        gallery.append(Image.open(root / k / "overlay-50.png").convert("RGB"))
        bars = [gold_bars(Image.open(f)) for f in (ref, image)]
        pair_scores = []
        for (_, expected), (_, observed) in zip(*bars, strict=False):
            pair_scores.append(face_edges.compare(expected, observed)["f1"])
        score = min(pair_scores, default=1) if len(bars[0]) == len(bars[1]) else 0
        scores[k + ".slide.f1"] = int(score * 1000000)
        write_once(
            root / k / "slides.json",
            dict(
                order="y,x,width,height,area",
                reference=[p[0] for p in bars[0]],
                capture=[p[0] for p in bars[1]],
                f1=pair_scores,
            ),
        )
        a, b = [np.asarray(Image.open(f).convert("RGBA"), np.int32) for f in (ref, image)]
        final = composite_white(image, root / k / "white.png") if white else b
        if white:
            if np.any(a[:, :, 3] != 255):
                raise ValueError("White comparison requires an opaque reference")
            write_once(
                root / k / "final.json",
                dict(
                    reference=sha256(ref),
                    raw=sha256(image),
                    white=sha256(root / k / "white.png"),
                    different_pixels=int(np.any(a != final, axis=2).sum()),
                    raw_alpha_differences=int((a[:, :, 3] != b[:, :, 3]).sum()),
                ),
            )
        if not np.array_equal(a, final):
            scores["pixel_match"] = 0
        masks = face_edges.unpack(np.asarray(Image.open(directory / (k + "-reference-parts.png"))))
        actual = face_edges.unpack(np.asarray(Image.open(directory / (k + "-parts.png"))))
        edges = face_edges._edge_samples(masks["hair"], actual["hair"], False, 1)
        if edges is None:
            raise ValueError("Missing hair measurement")
        box, *samples = edges
        start = round(540 * a.shape[0] / 1254)
        counts = [int(t[max(0, start - box[0].start) :].sum()) for t in samples]
        nr, nc, hr, hc = counts
        scores[k + ".lower_hair.f1"] = 2000000 * hr * hc // max(1, hr * nc + hc * nr)
        for n in PARTS:
            m = report["views"][k][n]
            # Both hidden is a visibility check. Never use it in visible averages.
            if m is None:
                if masks[n].any():
                    raise ValueError("Visible reference marked hidden")
                f1 = rgb = 1000000
            else:
                f1 = int(m["f1"] * 1000000)
                err = np.abs(a[masks[n], :3] - b[masks[n], :3])
                total = err.size * 255
                rgb = (total - int(err.sum())) * 1000000 // total if total else 0
            scores[k + "." + n + ".f1"] = f1
            scores[k + "." + n + ".rgb"] = rgb
        lashes[k] = measure_lashes(root, k, strokes) if strokes else {}
    if strokes and not all(lashes.values()):
        raise ValueError("Missing lash objects")
    scores["lashes"] = min((v for row in lashes.values() for v in row.values()), default=1000000)
    write_once(root / "lashes.json", lashes)
    sheet = Image.new("RGB", (1600, 800), "white")
    for i, im in enumerate(gallery):
        sheet.paste(
            im.resize((400, 400), Image.Resampling.LANCZOS), (400 * (i % 4), 400 * (i // 4))
        )
    sheet.save(root / "overlay.png")
    return scores


def prove(scores, anchors=None):
    rules = []
    for i, (key, limit) in enumerate(thresholds(anchors)["portrait"].items()):
        value = scores[key]
        op = ">=" if value >= limit else "<"
        rules.append(
            f"(defthm check{i} ((n i64)) (requires (= n 1)) (and (= n 1) ({op} {value} {limit})))"
        )
    program = "\n".join(rules) + "\n"
    return program, verify_program(program, len(rules), subject="Blender portrait decisions")


def inspect(folder, plan, row):
    from .supervision import Inspection, files

    root = folder.parent.parent / "portrait"
    check_inputs(root.parent, plan)
    output = folder / "measurement"
    if output.exists():
        # Pending output is never trusted as evidence after an interruption.
        if output.is_symlink() or not output.is_dir():
            raise ValueError("Invalid pending measurement")
        output.rename(folder / ("interrupted-" + fingerprint(files(output))))
    if not output.exists():
        with TemporaryDirectory(dir=folder) as temp:
            trial = Path(temp).resolve() / "measurement"
            shutil.copytree(root, trial)
            if files(trial) != plan.blender:
                raise ValueError("Changed inspection input")
            reg = trial / "registration.json"
            data = read_json(reg)
            model = data["source"]["file"]
            source = local(folder / "work", model)
            if sha256(source) != row["files"][model]:
                raise ValueError("Changed Blender work")
            shutil.copyfile(source, trial / model)
            if sha256(source) != data["source"]["sha256"]:
                data["source"]["sha256"] = sha256(source)
                reg.write_text(json.dumps(data, indent=2, ensure_ascii=False))
            # Scoped verifier authority applies only to the exact registered inputs
            # and the frozen model digest, never to a worker-provided manifest.
            token = face_replay._gateway_registration.set((reg, sha256(reg)))
            try:
                manifest = face_replay.capture(reg)
                report = face_edges.evaluate(manifest)
            finally:
                face_replay._gateway_registration.reset(token)
            if report["source_sha256"] != row["files"][model]:
                raise ValueError("Replay source mismatch")
            face_review.write_review(manifest, report, trial / "review.html")
            write_once(trial / "report.json", report)
            strokes = {}
            for p in (trial / "guides").glob("*.json"):
                group = read_json(p)
                if group.keys() & strokes.keys():
                    raise ValueError("Repeated guide angle")
                strokes.update(group)
            scores = metrics(
                trial, report, strokes, white=plan.white_background, anchors=plan.earring_vertices
            )
            if strokes and "Cranium" in data["objects"]:
                from astrally.blender_bridge.runner import resolve_blender

                script = Path(__file__).with_name("_portrait_probe.py")
                subprocess.run(
                    [
                        resolve_blender(),
                        "-b",
                        "--factory-startup",
                        "--disable-autoexec",
                        "--python-exit-code",
                        "1",
                        "-P",
                        str(script),
                        "--",
                        json.dumps(plan.earring_vertices),
                        str(trial),
                    ],
                    cwd=trial,
                    check=True,
                    stdout=subprocess.PIPE,
                )
                contacts = read_json(trial / "geometry/contacts.json")
                if plan.earring_vertices:
                    wire = [v for r in contacts.values() for v in r["wire_gap_mm"].values()]
                    scores["earring_binding"] = (
                        int(len(wire) == 128 and max(wire) <= 0.001) * 1000000
                    )
                clear = [x for r in contacts.values() for x in r["clearance_mm"].values()]
                gaps = [x for r in contacts.values() for x in r["lash_gap_mm"].values()]
                scores["cheek_clearance"] = 1000000 * int(
                    len(contacts) == 64 and bool(clear) and min(clear) >= 0
                )
                scores["lash_binding"] = 1000000 * int(len(gaps) == 64 and max(gaps) <= 0.001)
            else:
                scores.update(cheek_clearance=0, lash_binding=0)
            program, proof = prove(scores, plan.earring_vertices)
            (trial / "checks.lisp").write_text(program)
            write_once(
                trial / "scores.json", dict(scores=scores, proof=proof, evidence=row["digest"])
            )
            trial.rename(output)
    result = read_json(local(output, "scores.json"))
    if result["evidence"] != row["digest"] or result["proof"]["status"] != "proved":
        raise ValueError("Unbound measurement")
    row["measurement"] = fingerprint(files(output))
    images = {
        k: base64.b64encode(
            (
                output / k / "white.png"
                if plan.white_background
                else output / "replay" / (k + "-capture.png")
            ).read_bytes()
        ).decode()
        for k in ANGLES
    }
    row["captures"] = gateway.save_captures(folder, images, gateway.views(plan))
    scores = result["scores"]
    failed = [k for k, v in thresholds(plan.earring_vertices)["portrait"].items() if scores[k] < v]
    scores.update({"view." + k: v["score"] for k, v in row["captures"].items()})
    return Inspection(
        evidence=row["digest"],
        measurements=scores,
        diagnosis="Below required threshold: " + ", ".join(failed)
        if failed
        else "Measured. Visual review required.",
    )


class Worker(ai_team.Worker):
    def run(self, folder, packet, writable):
        if self.role == "reviewer":
            if packet["payload"]["kind"] == "quality_board" and "髪留め" in self.task:
                track = exposure_plan(
                    {k: folder / "work" / v["reference"] for k, v in packet["views"].items()}
                )
                if "イヤリング" in self.task:
                    track["earring"] = {
                        "constraint": (
                            "Continuous view correction with wire attached to one fixed "
                            "lobe vertex per side. Separate geometric attachment check "
                            "at 64 yaw angles. Measure gold drop exposure even where "
                            "hair obscures the attachment."
                        ),
                        "visible_xywh_area": {
                            k: [
                                item[:-1]
                                for item in amber(Image.open(folder / "work" / v["reference"]))
                            ]
                            for k, v in packet["views"].items()
                        },
                    }
                return ai_team._review(
                    folder, packet, self.task, self.public, studio="portrait", track=track
                )
            return super().run(folder, packet, writable)
        if not writable or self.role not in ("maker", "designer"):
            raise ValueError("Blender capture is host-owned")
        source = packet["blender_model"]
        shutil.copyfile(source, folder / "work" / source.name)
        if packet.get("blender_edits"):
            from ._portrait_edit import apply

            apply(folder / "work" / source.name, packet["blender_edits"])
