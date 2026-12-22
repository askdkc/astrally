"""Local portrait check. Reopen a single mesh, render five pinned cameras, prove each score."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image
from pydantic import Field, FiniteFloat

from astrally.blender_bridge.runner import run_blender_script, verify_metal_traces
from astrally.direct.shot import Asset
from astrally.movie.project import Record, Text, read_json, sha256
from astrally.production.model_guard import claims
from astrally.scripts.cel_law import verify_program

from . import regions as region_checks

ANGLES = {
    "front": (0, 0),
    "oblique": (30, 55),
    "side": (90, 90),
    "rear_oblique": (125, 150),
    "back": (180, 180),
}


class View(Record):
    regions: region_checks.Annotation | None = None
    yaw: FiniteFloat
    cx: FiniteFloat
    cy: FiniteFloat
    px_m: FiniteFloat = Field(gt=0)
    reference: Asset
    mask: Asset
    origin: Literal["artwork", "observed", "inferred"]


class Portrait(Record):
    version: Literal["astrally.portrait/1", "astrally.portrait/2"]
    objects: dict[str, list[Text]] | None = None
    head: Text
    humanoit: Literal["portrait", "female-bob"]
    views: dict[str, View]


def inputs(path: Path, pin: str):
    if sha256(path) != pin:
        raise ValueError("Portrait reference lock changed")
    setup = Portrait.model_validate(read_json(path))
    if setup.views.keys() != ANGLES.keys():
        raise ValueError("Require front, oblique, side, rear_oblique and back")
    if setup.version.endswith("/2"):
        region_checks.check_groups(setup.objects or {}, setup.head)
    job = {}
    seen = set()
    for name, (lo, hi) in ANGLES.items():
        v = setup.views[name]
        if not lo <= v.yaw <= hi:
            raise ValueError(f"{name}: incorrect camera angle")
        with (
            Image.open(v.reference.resolve(path.parent)) as image,
            Image.open(v.mask.resolve(path.parent)) as mask,
        ):
            w, h = image.size
            if (
                image.size != mask.size
                or min(w, h) < 256
                or w * h > 16_777_216
                or mask.mode != "L"
                or image.mode not in ("RGB", "RGBA")
                or image.n_frames != 1
                or mask.n_frames != 1
                or not (0 < v.cx < w and 0 < v.cy < h)
            ):
                raise ValueError(f"{name}: invalid reference or mask")
            region = np.asarray(mask) >= 128
            if (
                not 0.1 <= region.mean() <= 0.97
                or np.ptp(np.asarray(image.convert("RGB"))[region]) < 10
            ):
                raise ValueError(f"{name}: insufficient reference coverage")
            if setup.version.endswith("/2"):
                if not v.regions:
                    raise ValueError(f"{name}: missing part references")
                region_checks.labels_at(v.regions, path.parent, image.size, region, name)
            check_unique(image.convert("RGB"), seen)
            job[name] = dict(width=w, height=h, yaw=v.yaw, cx=v.cx, cy=v.cy, px_m=v.px_m)
    if sha256(path) != pin:
        raise ValueError("Portrait changed during inspection")
    return setup, job


def check_unique(image, seen):
    import hashlib

    key = hashlib.sha256(image.tobytes()).digest()
    if key in seen:
        raise ValueError("Repeated visible portrait view")
    seen.add(key)


def score(ref, mask, rgba):
    if rgba.shape != (*mask.shape, 4) or ref.shape != (*mask.shape, 3):
        raise ValueError("Mismatched portrait sizes")
    geometry = rgba[:, :, 3] >= 128
    both = mask & geometry
    union = mask | geometry
    count = int(both.sum())
    if not count or not union.any():
        raise ValueError("Empty portrait intersection")
    error = np.abs(ref.astype(np.int16) - rgba[:, :, :3])
    total = int(error[both].sum())
    pixels = int(union.sum())
    diff = np.where(both[:, :, None], error, 0).astype(np.uint8)
    diff[mask ^ geometry] = [255, 0, 128]
    return dict(
        intersection=count,
        union=pixels,
        absolute_rgb_error=total,
        silhouette_iou=count / pixels,
        foreground_rgb=1 - total / (765 * count),
    ), diff


def prove(rows, geometry, *, orbit):
    if rows.keys() != ANGLES.keys():
        raise ValueError("Missing portrait measurement")
    required = [list(a) for a in region_checks.ORBIT]
    if [r["angles"] for r in orbit] != required or len({r["sha256"] for r in orbit}) != len(
        required
    ):
        raise ValueError("Incomplete or repeated orbit evidence")
    tests = []
    laws = []
    part_failures = {}
    failed = []
    for name in ANGLES:
        row = rows[name]
        a, b, e = (row[k] for k in ("intersection", "union", "absolute_rgb_error"))
        if any(type(v) is not int for v in (a, b, e)) or not (
            0 < a <= b <= 16_777_216 and 0 <= e <= a * 765
        ):
            raise ValueError(f"Invalid measurement for {name}")
        tests.extend([f"(>= (* 100 {a}) (* 95 {b}))", f"(<= (* 100 {e}) (* 5 (* 765 {a})))"])
        batch, miss, predicate = region_checks.obligations(name, row["parts"])
        laws.extend(batch)
        tests.append(predicate)
        if miss:
            part_failures[name] = miss
        if miss or a * 100 < 95 * b or e * 100 > 5 * 765 * a:
            failed.append(name)
    # A failed match is a valid diagnostic. Prove equivalence of the verdict
    # with every threshold, including on failed revisions. A verifier error aborts.
    passed = int(not failed)
    checks = claims({"head": geometry}, 1)
    checks.extend(
        [f"(= {len(orbit)} 24)", f"(= {len(laws)} {sum(map(len, region_checks.VISIBLE.values()))})"]
    )
    program = (
        "(defthm portrait-match ((views i64)) (requires (= views 5))\n"
        f" (and (= views {len(rows)}) {' '.join(checks)} "
        f"(= (= {passed} 1) (and {' '.join(tests)}))))"
    )
    program = "\n".join([program, *laws])
    proof = verify_program(program, 1 + len(laws), subject="portrait comparison")
    return dict(
        matched=bool(passed),
        part_failures=part_failures,
        below_target=failed,
        lispect=dict(**proof, program=program),
    )


def match(path, pin, scene, out):
    from .workflow import preflight

    path = path.resolve(strict=True)
    scene = scene.resolve(strict=True)
    out = out.resolve()
    setup, cameras = inputs(path, pin)
    if setup.version != "astrally.portrait/2":
        raise ValueError(
            "Supply astrally.portrait/2 with region masks and boxes for part verification."
        )
    if scene.suffix.lower() != ".blend":
        raise ValueError("Expected an editable .blend")
    digest = sha256(scene)
    live = preflight(path.parent, setup.humanoit)
    if not (
        live["connected"]
        and live["preflight"]["result"]["ok"]
        and live["fit_proof"]["result"]["ok"]
    ):
        raise ValueError("MCP, Humanoit or Lispect preflight failed")
    out.mkdir(parents=True, exist_ok=False)
    (out / "preflight.json").write_text(json.dumps(live, indent=2))
    job = dict(cameras=cameras, head=setup.head, objects=setup.objects)
    (out / "job.json").write_text(json.dumps(job))
    result = run_blender_script(
        Path(__file__).with_name("match_blender.py"),
        [str(out)],
        blender_args=["--factory-startup", "--disable-autoexec", "--debug-cycles", str(scene)],
        render=True,
        cycles_device="metal",
        timeout=900,
    )
    log = out / "blender.log"
    log.write_text(result.stdout + result.stderr)
    if not result.success:
        raise ValueError(log.read_text()[-1400:])
    verify_metal_traces(log, 2 * len(ANGLES) + len(region_checks.ORBIT))
    audit = read_json(out / "audit.json")
    if audit["cameras"] != cameras or audit["objects"] != setup.objects:
        raise ValueError("Changed camera or object assignment")
    rows = {}
    seen = set()
    for name in ANGLES:
        v = setup.views[name]
        capture = out / f"{name}.png"
        with (
            Image.open(v.reference.resolve(path.parent)) as ref,
            Image.open(v.mask.resolve(path.parent)) as mask,
            Image.open(capture) as image,
        ):
            if image.mode != "RGBA" or image.format != "PNG" or image.n_frames != 1:
                raise ValueError("Expected a single transparent capture")
            check_unique(image.convert("RGBa"), seen)
            row, diff = score(
                np.asarray(ref.convert("RGB")), np.asarray(mask) >= 128, np.asarray(image)
            )
            Image.fromarray(diff).save(out / f"{name}-difference.png")
            labels = region_checks.labels_at(
                v.regions, path.parent, image.size, np.asarray(mask) >= 128, name
            )
            part_file = out / f"{name}-parts.png"
            with Image.open(out / f"{name}-ids.png") as ids:
                if ids.mode != "RGBA" or ids.size != image.size:
                    raise ValueError("Expected native ID image")
                raw = np.asarray(ids)
                actual = ((raw[:, :, :3] >= 128) @ np.array([1, 2, 4], dtype=np.uint8)).astype(
                    np.uint8
                )
                actual[raw[:, :, 3] < 128] = 0
                Image.fromarray(actual).save(part_file)
                parts = region_checks.measure(
                    np.asarray(ref.convert("RGB")),
                    labels,
                    np.asarray(image),
                    actual,
                    v.regions.boxes,
                )
            rows[name] = dict(
                parts=parts,
                part_sha256=sha256(part_file),
                reference_parts_sha256=v.regions.labels.sha256,
                **row,
                capture_sha256=sha256(capture),
                reference_sha256=v.reference.sha256,
                mask_sha256=v.mask.sha256,
                origin=v.origin,
            )
    orbit = []
    for i, angles in enumerate(region_checks.ORBIT):
        file = out / f"orbit-{i:02}.png"
        with Image.open(file) as image:
            if image.mode != "RGBA" or image.size != (320, 360) or not image.getbbox():
                raise ValueError(f"Empty rotation capture {i}")
            check_unique(image.convert("RGBa"), seen)
        orbit.append(dict(angles=list(angles), sha256=sha256(file)))
    verdict = prove(rows, audit["geometry"], orbit=orbit)
    if (
        sha256(scene) != digest
        or read_json(out / "job.json") != job
        or read_json(out / "audit.json") != audit
        or any(sha256(out / f"orbit-{i:02}.png") != r["sha256"] for i, r in enumerate(orbit))
        or any(sha256(out / f"{k}-parts.png") != r["part_sha256"] for k, r in rows.items())
        or inputs(path, pin) != (setup, cameras)
        or any(sha256(out / f"{k}.png") != r["capture_sha256"] for k, r in rows.items())
    ):
        raise ValueError("Portrait evidence changed during verification")
    report = dict(
        **verdict,
        views=rows,
        orbit=orbit,
        source_sha256=digest,
        reference_lock=pin,
        audit=audit,
        visual_review="pending",
        certified=False,
    )
    if verdict["matched"]:
        from astrally.production.visual import APPEARANCE, request

        images = {f.name: sha256(f) for f in out.glob("*.png")}
        challenge = request("portrait", pin, digest, images, APPEARANCE)
        (out / "review-request.json").write_text(json.dumps(challenge, indent=2))
        report["review_id"] = challenge["review_id"]
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return report
