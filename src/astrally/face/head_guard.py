"""Fail closed between a diagnostic fit, assembly, global shape, detail and texture."""

import json
import math

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.scripts.cel_law import verify_program

from .head_check import PARTS, VIEWS, prove
from .regions import ORBIT

PRIMARY = ("front", "oblique")
LAW = """
(defun advance ((layers i64) (whole i64) (masters i64) (other i64)
                (conflicts i64) (losses i64) (review i64)) i64
  (if (and (= layers 1) (= whole 1) (= masters 1) (= other 1)
           (= conflicts 0) (= losses 0) (= review 1)) 1 0))
(defthm no-shortcut ((a i64) (b i64) (c i64) (d i64) (e i64) (f i64) (g i64))
  (requires (or (not (= a 1)) (not (= b 1)) (not (= c 1)) (not (= d 1))
                (not (= e 0)) (not (= f 0)) (not (= g 1))))
  (= (advance a b c d e f g) 0))
(defthm clean-path ((n i64)) (requires (= n 1))
  (= (advance n n n n 0 0 n) 1))
"""


def overlap(a, b):
    union = int(np.count_nonzero(a | b))
    if not union or not a.any():
        raise ValueError("Empty whole-shape reference")
    count = int(np.count_nonzero(a & b))
    return dict(intersection=count, union=union, iou=count / union)


def whole(ref, actual):
    if actual.shape != ref.shape or actual.max() > 6:
        raise ValueError("Invalid full-size capture")
    result = dict(
        subject=overlap(ref > 0, actual > 0),
        head=overlap((ref > 0) & (ref <= 4), (actual > 0) & (actual <= 4)),
    )
    if (ref == 1).any():
        result["face"] = overlap(ref == 1, actual == 1)
    return result


def check_layers(folder, source, cameras):
    evidence = read_json(folder / "layers.json")
    views = evidence["views"]
    if (
        evidence["scene"] != source
        or views.keys() != VIEWS.keys()
        or read_json(folder / "cameras.json") != cameras
        or len(evidence["hashes"]) != 24
    ):
        raise ValueError("Stale or incomplete head / hair assembly")
    seen = set()
    totals = {}
    for name, c in cameras.items():
        masks = []
        for layer in ("head", "hair", "assembly"):
            file = folder / f"{name}-{layer}.png"
            digest = sha256(file)
            if digest != evidence["hashes"][file.name] or digest in seen:
                raise ValueError("Changed or duplicate layer")
            seen.add(digest)
            with Image.open(file) as image:
                if image.mode != "RGBA" or image.size != (c["width"], c["height"]):
                    raise ValueError("Mismatched layer camera")
                masks.append(np.asarray(image)[:, :, 3] >= 128)
        h, g, combined = masks
        totals[name] = dict(
            shared=int((h & g).sum()),
            visible_hair=int((g & ~h).sum()),
            delta=int(((h | g) ^ combined).sum()),
            union=int((h | g).sum()),
        )
    contact = read_json(folder / "contact.json")
    if evidence["contact"] != contact:
        raise ValueError("Changed contact evidence")
    hit = contact["intersections"]
    if set(hit) not in (
        {"Bob", "Lining", "Fringe.R", "Fringe.L", "Locks"},
        {"Bob", "Underhair", "Temple0", "Temple1", "Locks", "SideLocks"},
    ):
        raise ValueError("Incomplete hair/ear inspection")
    counts = [row[k] for row in hit.values() for k in ("ear_l", "ear_r")]
    if not all(type(n) is int and 0 <= n <= 1000000 for n in counts):
        raise ValueError("Invalid intersection counts")
    roots = contact["locks_to_head"]
    gap = roots["max_mm"]
    if (
        type(roots["count"]) is not int
        or roots["count"] != 294
        or type(gap) not in (int, float)
        or not math.isfinite(gap)
        or not 0 <= gap <= 500
    ):
        raise ValueError("Invalid lock root evidence")
    return totals, sum(counts), math.ceil(gap * 1000)


def decision(
    coverage, contacts, global_counts, failed, regressed, contradictions, reviewed, root_um
):
    mandatory = {name + "." + part for name, parts in PARTS.items() for part in parts}
    if (
        set(coverage) != set(VIEWS)
        or set(global_counts) != set(VIEWS)
        or not set(failed) <= mandatory
        or not set(regressed) <= set(failed)
        or not all(
            type(i) is int and 0 <= i <= 10000000 for i in (contacts, contradictions, root_um)
        )
        or type(reviewed) is not bool
    ):
        raise ValueError("Invalid guard evidence")
    laws = []
    layer_checks = []
    global_checks = []

    def add(checks, ok, expr):
        checks.append((bool(ok), expr))

    # Quantisation allowance for a lock which starts at an actual scalp vertex.
    add(layer_checks, root_um <= 10, f"(<= {root_um} 10)")
    add(layer_checks, contacts == 0, f"(= {contacts} 0)")
    for name in VIEWS:
        row = coverage[name]
        a, b, d, u = [row[k] for k in ("shared", "visible_hair", "delta", "union")]
        if not (
            all(type(n) is int and 0 <= n <= 16777216 for n in (a, b, d, u))
            and a + b <= u
            and u > 0
        ):
            raise ValueError("Invalid layer coverage")
        # Allow raster rounding at antialiased edges. A composite cannot
        # replace missing geometry or erase a material part of the union.
        add(
            layer_checks,
            min(a, b) > 0 and 1000 * d <= u,
            f"(and (> {a} 0) (> {b} 0) (<= (* 1000 {d}) {u}))",
        )
        row = global_counts[name]
        expected = {"subject", "head"} if name == "back" else {"subject", "head", "face"}
        if row.keys() != expected:
            raise ValueError("Incomplete whole-shape coverage")
        for key in sorted(expected):
            i, u = row[key]["intersection"], row[key]["union"]
            if not (type(i) is type(u) is int and 0 <= i <= u <= 16777216 and u > 0):
                raise ValueError("Invalid whole-shape measurement")
            if key == "face" and name not in PRIMARY:
                continue
            threshold = 95 if name in PRIMARY else 90
            add(global_checks, 100 * i >= threshold * u, f"(>= (* 100 {i}) (* {threshold} {u}))")
    primary = {s for s in mandatory if s.split(".")[0] in PRIMARY}
    remaining = mandatory - primary
    missed = set(failed)
    flags = []
    blockers = []
    for label, checks in [
        ("assembly", layer_checks),
        ("whole", global_checks),
        ("primary", [(not (primary & missed), f"(= {len(primary - missed)} 33)")]),
        ("supplemental", [(not (remaining & missed), f"(= {len(remaining - missed)} 61)")]),
    ]:
        ok = all(x for x, _ in checks)
        if not ok:
            blockers.append(label)
        flags.append(int(ok))
        expr = " ".join(expr for _, expr in checks)
        laws.append(
            f"(defthm check-{label} ((n i64)) (requires (= n {int(ok)})) (= (= n 1) (and {expr})))"
        )
    for name, issue in [
        ("conflicts", contradictions),
        ("regression", len(regressed)),
        ("review", not reviewed),
    ]:
        if issue:
            blockers.append(name)
    args = " ".join(map(str, [*flags, contradictions, len(regressed), int(reviewed)]))
    laws.append(
        f"(defthm measured-advance ((n i64)) (requires (= n {int(not blockers)})) "
        f"(= n (advance {args})))"
    )
    source = LAW + "\n".join(laws)
    proof = verify_program(source, len(laws) + 2, subject="head workflow transitions")
    return dict(
        primary_passed=len(primary - missed),
        supplemental_passed=len(remaining - missed),
        ear_intersections=contacts,
        max_root_gap_um=root_um,
        next_action=(
            "repair_" + blockers[0]
            if blockers and blockers[0] != "review"
            else "visual_review"
            if blockers
            else "texture"
        ),
        whole=global_counts,
        blockers=blockers,
        regressed=sorted(regressed),
        texture_allowed=not blockers,
        lispect=dict(**proof, program=source),
    )


def require_detail(report):
    blockers = report["blockers"]
    if report["lispect"]["status"] != "proved" or set(blockers) & {
        "whole",
        "assembly",
        "conflicts",
        "regression",
    }:
        raise ValueError(f"Repair assembly, whole shape or references before detail: {blockers}")


def review_complete(review, source, pin):
    """Check fields only. Approval also requires the host channel in audit()."""
    if not review:
        return False
    if review.get("source_sha256") != source or review.get("reference_lock") != pin:
        raise ValueError("Visual review is for another revision")
    outcomes = review.get("checks", {})
    return (
        isinstance(review.get("reviewer"), str)
        and review["reviewer"].strip().casefold() not in {"", "astra", "self", "codex"}
        and outcomes.keys()
        == {"identity", "hair_attachment", "ear_contact", "profile", "orbit", "whole"}
        and all(v == "pass" for v in outcomes.values())
    )


def audit(out, labels, pin, initial, trial, saved, diagnosis, review=None, *, write=True):
    source = sha256(out / "portrait.blend")
    if saved["source_sha256"] != source or any(
        r["reference_lock"] != pin for r in (initial, trial, saved)
    ):
        raise ValueError("Unbound face revision")
    dest = out / "reopened"
    if len(saved["captures"]) != 2 * len(VIEWS) + len(ORBIT):
        raise ValueError("Missing orbit or primary captures")
    for name in [
        *VIEWS,
        *(n + "-ids" for n in VIEWS),
        *(f"orbit-{i:02}" for i in range(len(ORBIT))),
    ]:
        file = dest / f"{name}.png"
        if sha256(file) != saved["captures"][file.name]:
            raise ValueError("Changed camera evidence")
    coverage, contacts, root_um = check_layers(
        out / "layers", source, read_json(dest / "job.json")["cameras"]
    )
    global_counts = {}
    for name in VIEWS:
        with Image.open(dest / f"{name}-ids.png") as im:
            rgba = np.asarray(im)
            actual = (rgba[:, :, :3] >= 128) @ np.uint8([1, 2, 4])
            actual[rgba[:, :, 3] < 128] = 0
        global_counts[name] = whole(labels[name], actual)
    failed = set(prove(trial["views"])["below_target"]) | set(prove(saved["views"])["below_target"])
    regressed = failed - set(prove(initial["views"])["below_target"])
    if review is not None:
        from astrally.production.visual import read_review

        challenge = review["challenge"]
        payload = challenge["payload"]
        authenticated = read_review(challenge)
        if (
            not authenticated
            or payload["kind"] != "head"
            or payload["reference_lock"] != pin
            or payload["source_sha256"] != source
            or authenticated
            != {
                k: v
                for k, v in review.items()
                if k not in {"source_sha256", "reference_lock", "challenge"}
            }
        ):
            raise ValueError("Invalid independent review")
    report = decision(
        coverage,
        contacts,
        global_counts,
        failed,
        regressed,
        len(diagnosis["conflicts"]),
        review_complete(review, source, pin),
        root_um,
    )
    report.update(
        source_sha256=source,
        reference_lock=pin,
        layers_sha256=sha256(out / "layers/layers.json"),
        captures_sha256=sha256(dest / "shape.json"),
    )
    if write:
        (out / "guard.json").write_text(json.dumps(report, indent=2))
    return report


def guard_prior(folder, pin, pack, model, labels):
    """A revision may repair failures. It cannot inherit a pass or switch inputs."""
    from .head_check import conflicts
    from .head_layers import run

    report = read_json(folder / "report.json")
    path = folder / "portrait.blend"
    source = sha256(path)
    if (
        source != report["source_sha256"]
        or report["reference_lock"] != pin
        or report["template"] != model.kind
        or sha256(folder / "fitted/parameters.json") != report["parameters_sha256"]
    ):
        raise ValueError("Changed prior head or pinned references")
    if "guard_sha256" in report:
        if sha256(folder / "guard.json") != report["guard_sha256"]:
            raise ValueError("Changed previous guard proof")
        guard = read_json(folder / "guard.json")
        if (
            guard["source_sha256"] != source
            or guard["layers_sha256"] != sha256(folder / "layers/layers.json")
            or guard["captures_sha256"] != sha256(folder / "reopened/shape.json")
        ):
            raise ValueError("Changed previous assembly evidence")
    previous = read_json(folder / "reopened/shape.json")
    job = read_json(folder / "reopened/job.json")
    for name, cam in pack.views.items():
        h, w = labels[name].shape
        if job["cameras"][name] != dict(
            width=w,
            height=h,
            yaw=cam.yaw,
            pitch=cam.pitch,
            roll=cam.roll,
            cx=cam.cx,
            cy=cam.cy,
            px_m=cam.px_m,
        ):
            raise ValueError("Camera drift since prior revision")
    if not (folder / "layers").exists():
        run(path, folder / "layers", job["cameras"])
    checks = audit(
        folder,
        labels,
        pin,
        previous,
        read_json(folder / "fitted/shape.json"),
        previous,
        conflicts(pack, model.anchors),
        write=False,
    )
    if (
        "assembly" in checks["blockers"]
        and not checks["ear_intersections"]
        and checks["max_root_gap_um"] <= 10
    ):
        raise ValueError("Repair invalid assembly evidence before continuing")
    return previous, checks


def boundary(out, pack, labels, pin, model, trial, saved, diagnosis, initial, review=None):
    from .head_layers import run

    run(out / "portrait.blend", out / "layers", read_json(out / "reopened/job.json")["cameras"])
    return audit(out, labels, pin, initial, trial, saved, diagnosis, review)
