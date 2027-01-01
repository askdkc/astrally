"""Verifier-owned replay of a host-pinned face registration."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import ContextVar, copy_context
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import numpy as np
from PIL import Image
from pydantic import Field

from astrally.blender_bridge.runner import blender_worker, resolve_blender
from astrally.direct.shot import Asset
from astrally.movie.project import Record, Sha, Text, fingerprint, read_json, sha256

from . import face_parts
from .face_edges import (
    ANGLES,
    BITS,
    PARTS,
    VERSION,
    _file,
    _image,
    border,
    check_camera,
    reference_coverage,
    unpack,
    visible_bits,
)
from .face_passes import _strand_lines, extract, read_passes
from .overlay import _still

WORKER = Path(__file__).with_name("_face_blender.py")
FACE_BORDER = "geometry-face-border/1"
FACE_BIT = 1 << PARTS.index("face")
JAW_BIT = 1 << PARTS.index("jaw")
HAIR_BIT = 1 << PARTS.index("hair")
TEXTURE_BIT = 1 << PARTS.index("texture")


class Camera(Record):
    yaw: float
    pitch: float
    roll: float
    x: float
    y: float
    pixels_per_mm: float = Field(gt=0)
    samples_per_pixel: float = Field(ge=1, le=8)


class Mask(Asset):
    image_sha256: Sha
    definition: face_parts.Definition | None = None


class View(Record):
    panel: Asset
    crop: list[int] = Field(min_length=4, max_length=4)
    reference_parts: Mask
    camera: Camera
    jaw_start_y: int | None = Field(default=None, ge=0)
    hidden: dict[str, Text]
    reviewed: bool
    origin: Literal["original", "approved_design", "generated_draft"]


class Registration(Record):
    version: Literal["astrally.face-registration/1"]
    source: Asset
    actor: Text
    artwork_sha256: Sha
    frame: int
    center: list[float] = Field(min_length=3, max_length=3)
    basis: list[list[float]]
    objects: dict[Text, str]
    part_definition: face_parts.Definition | None = None
    projection: Literal["study", "board"]
    lines: Literal["geometry", "ink", "geometry-face-border/1"]
    views: dict[str, View]


_gateway_registration = ContextVar("gateway_registration", default=None)


def _registration(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or linked face registration")
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    # This allow-list belongs to the verifier process, never to the request or project.
    if _gateway_registration.get() != (path, digest) and digest not in os.environ.get(
        "ASTRALLY_FACE_PINS", ""
    ).split(","):
        raise ValueError("Missing verifier pin for face registration")
    # Parse the exact bytes checked above with the project's duplicate-key guard.
    with TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "registration.json"
        snapshot.write_bytes(payload)
        data = read_json(snapshot)
    registration = Registration.model_validate(data)
    basis = np.array(registration.basis)
    if (
        basis.shape != (3, 3)
        or not np.allclose(basis @ basis.T, np.eye(3), atol=1e-6)
        or np.linalg.det(basis) < 0
    ):
        raise ValueError("Invalid head basis")
    face_parts.check_definition(
        registration.objects,
        registration.part_definition,
        (view.reference_parts.definition for view in registration.views.values()),
    )
    labels = set(registration.objects.values()) - face_parts.SURFACE_MARKS
    required = set(PARTS) - {"head", "texture", "jaw"}
    if labels - set(PARTS) - {"other"} or not required <= labels:
        raise ValueError("Incomplete face object registration")
    if registration.lines == "ink" and not {"texture", "jaw"} <= labels:
        raise ValueError("Missing visible ink geometry")
    if set(data["views"]) != set(ANGLES):
        raise ValueError("Register all eight face views")
    if registration.lines == FACE_BORDER and "jaw" in labels:
        raise ValueError("Face border geometry cannot include jaw ink")
    for direction, view in registration.views.items():
        if registration.lines == FACE_BORDER:
            if view.jaw_start_y is None or not view.crop[1] <= view.jaw_start_y < view.crop[3]:
                raise ValueError(f"{direction}: register jaw_start_y inside the crop")
        elif "jaw_start_y" in data["views"][direction]:
            raise ValueError("jaw_start_y requires " + FACE_BORDER)
    if registration.projection == "board" and any(
        view.camera.samples_per_pixel != 1 for view in registration.views.values()
    ):
        raise ValueError("Board tolerance requires native panel pixels")
    return data, digest


def _validate_glb(source):
    with source.open("rb") as stream:
        if stream.read(8) != b"glTF\x02\x00\x00\x00":
            raise ValueError("Expected a binary glTF 2 model")
        header = stream.read(12)
        if len(header) != 12:
            raise ValueError("Truncated GLB header")
        _, size, kind = struct.unpack("<II4s", header)
        if kind != b"JSON":
            raise ValueError("Missing GLB document")
        data = json.loads(stream.read(size))
    if any("uri" in entry for k in ("images", "buffers") for entry in data.get(k, [])):
        raise ValueError("Only embedded GLB buffers and images are supported")


def _lower_face(bits, start):
    """Four-connected visible face boundary, including the face side of ear seams."""
    edge = border((bits & FACE_BIT) != 0)
    edge[:start] = False
    return edge


def _check_reference_jaw(mask, view, direction):
    # The pinned reference is cropped. The rendered pass is still full-frame.
    start = view["jaw_start_y"] - view["crop"][1]
    if not np.array_equal((mask & JAW_BIT) != 0, _lower_face(mask, start)):
        raise ValueError(f"{direction}: reference jaw differs from registered lower face border")


def _job(root, registration, temp):
    source = _file(root, registration["source"])
    suffix = source.suffix.lower()
    if suffix not in (".blend", ".glb"):
        raise ValueError("Face replay requires a saved Blender scene or self-contained GLB")
    views = {}
    scale = None
    for direction, view in registration["views"].items():
        scale, _ = check_camera(direction, view["camera"], scale)
        panel = _still(_file(root, view["panel"]))
        left, t, r, b = view["crop"]
        if not (
            0 <= left < r <= panel.width
            and 0 <= t < b <= panel.height
            and panel.width * panel.height <= 12_000_000
        ):
            raise ValueError("Invalid registered face crop")
        mask = _image(root, view["reference_parts"], True)
        if (
            mask.shape != (b - t, r - left)
            or view["reference_parts"]["image_sha256"] != view["panel"]["sha256"]
        ):
            raise ValueError("Reference mask must be registered to panel and crop")
        if registration["lines"] == FACE_BORDER:
            _check_reference_jaw(mask, view, direction)
        if registration["projection"] == "board":
            reference_coverage(direction, view, visible_bits(mask))
        views[direction] = dict(camera=view["camera"], size=panel.size)
    model = temp / ("model" + suffix)
    shutil.copyfile(source, model)
    if sha256(model) != registration["source"]["sha256"]:
        raise ValueError("Changed face model")
    if suffix == ".glb":
        _validate_glb(model)
    job = {key: registration[key] for key in ("frame", "center", "basis", "objects", "projection")}
    job.update(model=model.name, views=views)
    (temp / "job.json").write_text(json.dumps(job, allow_nan=False))
    return max(v["size"][0] * v["size"][1] for v in views.values())


def _render(temp, native=None):
    start = time.monotonic()
    flags = []
    if native is not None:
        from .face_native import IO_WORKER

        flags = ["-t", str(native.threads), "-P", str(IO_WORKER)]
    args = blender_worker(WORKER, str(temp), render=True, device="cpu")
    cmd = [
        resolve_blender(),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        *flags,
        *args,
    ]
    result = subprocess.run(
        cmd, cwd=temp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
    )
    if result.returncode:
        raise ValueError("Blender face replay failed: " + result.stdout[-800:])
    if native is not None:
        native.render_seconds = time.monotonic() - start
    return read_json(temp / "render.json")


def _pin(path):
    return dict(file="replay/" + path.name, sha256=sha256(path))


def _save(path, image):
    image.save(path)
    return _pin(path)


def _pass(out, direction, temp, layer, registration, receipt, native=None):
    ids, combined, crypto = read_passes(temp / (direction + ".exr"), layer)
    view = registration["views"][direction]
    reduce_pass = extract if native is None else native.extract
    bits = reduce_pass(
        ids,
        combined,
        crypto,
        face_parts.coverage_labels(registration["objects"]),
        contours=registration["lines"] == "geometry",
        jaw_y=view["camera"]["y"],
    )
    if registration["lines"] == FACE_BORDER:
        # Both coverage backends return raw memberships with contours disabled.
        # Keep legacy geometry and ink extraction (and its pinned digest) unchanged.
        hair = (bits & HAIR_BIT) != 0
        bits[_strand_lines(hair, crypto[..., 0].view(np.uint32))] |= TEXTURE_BIT
        bits[_lower_face(bits, view["jaw_start_y"])] |= JAW_BIT
    raw = out / (direction + "-passes.npz")
    # Preserve all 32-bit channels and IDs, omitting nondeterministic EXR time metadata.
    np.savez_compressed(
        raw,
        combined=combined,
        crypto=crypto,
        ids=json.dumps(ids, sort_keys=True),
        registration=receipt,
        direction=direction,
    )
    return bits, _pin(raw)


def _overlay(image, reference, capture):
    def edges(mask):
        return np.logical_or.reduce(
            [m if k in ("texture", "jaw") else border(m) for k, m in unpack(mask).items()]
        )

    pixels = np.array(image.convert("RGB")) // 2
    a, b = edges(reference), edges(capture)
    pixels[a] = (255, 108, 82)
    pixels[b] = (64, 185, 255)
    pixels[a & b] = (255, 255, 255)
    return Image.fromarray(pixels)


def _capture(root, temp, out, direction, registration, receipt, layer, native=None):
    view = registration["views"][direction]
    camera, crop = view["camera"], view["crop"]
    original = _file(root, view["panel"])
    snapshot = temp / (direction + ".reference")
    shutil.copyfile(original, snapshot)
    if sha256(snapshot) != view["panel"]["sha256"]:
        raise ValueError("Reference changed during face replay")
    panel = _still(snapshot)
    beauty = _still(temp / (direction + ".png"), subject=True)
    bits, passes = _pass(out, direction, temp, layer, registration, receipt, native)
    if beauty.size != panel.size or bits.shape != (panel.height, panel.width):
        raise ValueError("Mismatched render size")
    left, t, r, b = crop
    mask = bits[t:b, left:r]
    if np.count_nonzero(bits) != np.count_nonzero(mask):
        raise ValueError("Registered crop excludes visible head")
    capture = beauty.crop(crop)
    foreground = np.asarray(capture.convert("L"))[mask != 0]
    if not foreground.size or np.ptp(foreground) == 0:
        raise ValueError("Empty face render")
    ref = _image(root, view["reference_parts"], True)

    def save(label, image):
        return _save(out / f"{direction}-{label}.png", image)

    art = save("reference", panel.crop(crop))
    cg = save("capture", capture)
    if capture.size == beauty.size:
        # A full-frame crop has identical pixels, mode and PNG encoding.
        full = out / f"{direction}-full.png"
        shutil.copyfile(temp / cg["file"], full)
        full_pin = _pin(full)
    else:
        full_pin = save("full", beauty)
    lines = mask & (JAW_BIT | TEXTURE_BIT)
    return dict(
        line_pass=save("lines", Image.fromarray(lines)),
        camera=camera,
        capture_camera_sha256=fingerprint(camera),
        source_sha256=registration["source"]["sha256"],
        panel_sha256=view["panel"]["sha256"],
        origin=view["origin"],
        reviewed=view["reviewed"],
        hidden=view["hidden"],
        crop=crop,
        reference=art,
        capture=cg,
        full=full_pin,
        reference_parts=dict(
            save("reference-parts", Image.fromarray(ref)), image_sha256=art["sha256"]
        ),
        capture_parts=dict(save("parts", Image.fromarray(mask)), image_sha256=cg["sha256"]),
        passes=passes,
        overlay=save("overlay", _overlay(capture, ref, mask)),
    )


def _finished_png(path):
    """A scheduling hint only. Never take this as proof that Blender succeeded."""
    try:
        with path.open("rb") as stream:
            if stream.seek(0, 2) < 12:
                return False
            stream.seek(-12, 2)
            return stream.read() == b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
    except FileNotFoundError:
        return False


def _early_layer(path):
    # The private worker closes the multilayer EXR before starting the PNG.
    # Older EXR layouts without named parts can wait for the worker's final record.
    try:
        import OpenEXR
    except ImportError as exc:
        raise ValueError("Install Astrally [finish] for OpenEXR face passes") from exc

    header = OpenEXR.File(str(path), header_only=True)
    for part in header.parts:
        name = part.name()
        if name and name.endswith(".Combined"):
            return name.removesuffix(".Combined")
    return None


def _render_views(root, temp, registration, digest, pixels, native=None):
    out = temp / "replay"
    out.mkdir()
    # Bound simultaneous EXR, coverage and PNG buffers. The extra worker owns
    # the single Blender subprocess for the entire eight-camera revision.
    workers = min(3, max(1, 3_000_000 // pixels))
    pending = {}
    layer = None
    with ThreadPoolExecutor(max_workers=workers + 1) as pool:
        args = (temp,) if native is None else (temp, native)
        job = pool.submit(copy_context().run, _render, *args)
        for direction in registration["views"]:
            png = temp / f"{direction}.png"
            while not job.done() and not _finished_png(png):
                wait([job], timeout=0.025)
            if job.done():
                job.result()
            if layer is None and not job.done() and (temp / f"{direction}.exr").is_file():
                layer = _early_layer(temp / f"{direction}.exr")
            if layer is None:
                layer = job.result()["layer"]
            pending[direction] = pool.submit(
                _capture, root, temp, out, direction, registration, digest, layer, native
            )
        render = job.result()
        if render["layer"] != layer:
            raise ValueError("View layer changed during face replay")
        return render, {name: pending[name].result() for name in ANGLES}


def _generate(root, registration, digest, temp, native=None):
    pixels = _job(root, registration, temp)
    render, views = _render_views(root, temp, registration, digest, pixels, native)
    definition = {}
    if registration.get("part_definition"):
        definition = dict(
            part_definition=registration["part_definition"],
            definition_sha256=sha256(Path(__file__).with_name("face_parts.py")),
        )
    if registration["lines"] == FACE_BORDER:
        definition.update(
            jaw_start_y={d: v["jaw_start_y"] for d, v in registration["views"].items()},
            contours_sha256=sha256(Path(__file__)),
        )
    return dict(
        version=VERSION,
        registration_sha256=digest,
        source=registration["source"],
        actor=registration["actor"],
        artwork_sha256=registration["artwork_sha256"],
        render=render,
        extraction=dict(
            **definition,
            lines=registration["lines"],
            coverage=0.5,
            depth=8,
            worker_sha256=sha256(WORKER),
            extractor_sha256=sha256(Path(__file__).with_name("face_passes.py")),
        ),
        views=views,
    )


def capture(path):
    from .board import write_once

    path = path.absolute()
    root = path.parent
    target = root / "face-edges.json"
    if path.name != "registration.json" or target.exists() or (root / "replay").exists():
        raise ValueError("Use registration.json in a fresh evidence directory")
    registration, digest = _registration(path)
    with TemporaryDirectory(dir=root) as tmp:
        temp = Path(tmp)
        record = _generate(root, registration, digest, temp)
        (temp / "replay").rename(root / "replay")
        write_once(target, record)
    return target


def _preflight(root, record, registration):
    """Reject impossible inputs cheaply. No positive verdict comes from this step."""
    if record["render"]["frame"] != registration["frame"]:
        raise ValueError("Frame differs from reopened model registration")
    for direction in ANGLES:
        view = registration["views"][direction]
        row = record["views"][direction]
        if (
            row["camera"] != view["camera"]
            or row["capture_camera_sha256"] != fingerprint(view["camera"])
            or row["crop"] != view["crop"]
            or row["panel_sha256"] != view["panel"]["sha256"]
            or row["capture_parts"]["image_sha256"] != row["capture"]["sha256"]
        ):
            raise ValueError(f"{direction}: inconsistent evidence for reopened model")
        left, top, right, bottom = view["crop"]
        image = _file(root, row["capture"])
        with Image.open(image, formats=["PNG"]) as im:
            if im.size != (right - left, bottom - top) or im.width * im.height > 12_000_000:
                raise ValueError(f"{direction}: wrong capture size for reopened model")
            # _capture requires visible head contrast. Uniform luminance anywhere
            # in the entire crop makes that impossible, irrespective of the mask.
            low, high = im.convert("L").getextrema()
            if low == high:
                raise ValueError(f"{direction}: uniform capture cannot match reopened model")


def _artifacts(root, views):
    for direction in ANGLES:
        row = views[direction]
        for name in (
            "reference",
            "capture",
            "reference_parts",
            "capture_parts",
            "passes",
            "full",
            "overlay",
            "line_pass",
        ):
            _file(root, row[name])


def _missing_capture(root, views, registration):
    """A missing visible part has zero recall regardless of edge tolerance."""
    from astrally.direct.event_proof import conjunction
    from astrally.scripts.cel_law import verify_program

    missing = []
    claims = []
    for direction in ANGLES:
        view = registration["views"][direction]
        ref = _image(root, view["reference_parts"], True)
        cg = _image(root, views[direction]["capture_parts"], True)
        left, top, right, bottom = view["crop"]
        if ref.shape != cg.shape or ref.shape != (bottom - top, right - left):
            raise ValueError(f"{direction}: mismatched face masks for reopened model")
        wanted, observed = visible_bits(ref), visible_bits(cg)
        reference_coverage(direction, view, wanted)
        gap = wanted & ~observed
        for part, bit in BITS.items():
            if gap & bit:
                missing.append(f"{direction}.{part}")
                claims.append(f"(missing-face-part {wanted} {observed} {bit})")
    if not missing:
        return None
    # Prove the named omissions from the two measured masks, never from producer scores.
    # Keep large conjunctions within Lispect's limit.
    groups = [conjunction(claims[i : i + 32]) for i in range(0, len(claims), 32)]
    program = f"""
(defun missing-face-part ((ref i64) (capture i64) (part i64)) bool
  (and (= (logand ref part) part) (= (logand capture part) 0)))
(defthm missing-parts ((n i64)) (requires (= n {len(missing)}))
  (and (> n 0) {conjunction(groups)}))
"""
    return dict(missing_parts=missing, lispect=verify_program(program, 1, subject="face coverage"))


def verify(root, record, *, captures, review_art, native=None, full_diagnostics=False):
    registration, digest = _registration(root / "registration.json")
    if digest != record["registration_sha256"]:
        raise ValueError("Wrong face registration")
    if registration["source"] != record["source"] or set(record["views"]) != set(ANGLES):
        raise ValueError("Incomplete or changed registration for reopened model")
    for direction, expected in (review_art or {}).items():
        if registration["views"][direction]["panel"]["sha256"] != expected:
            raise ValueError("Face panel differs from review artwork")
    _preflight(root, record, registration)
    _artifacts(root, record["views"])
    if registration["projection"] == "board" and native is None and not full_diagnostics:
        rejection = _missing_capture(root, record["views"], registration)
        if rejection is not None:
            _file(root, registration["source"])
            if sha256(root / "registration.json") != digest:
                raise ValueError("Face registration changed during preflight")
            return digest, registration["projection"], rejection
    with TemporaryDirectory() as tmp:
        temp = Path(tmp)
        actual = _generate(root, registration, digest, temp, native)
        if fingerprint(actual) != fingerprint(record):
            raise ValueError("Face evidence differs from reopened model, cameras or passes")
        if captures is not None:
            for direction in ANGLES:
                path, expected = captures[direction]
                full = _still(temp / actual["views"][direction]["full"]["file"])
                if not np.array_equal(_still(path), full) or sha256(path) != expected:
                    raise ValueError(f"{direction}: face render differs from measured fit capture")
    if sha256(root / "registration.json") != digest:
        raise ValueError("Face registration changed during replay")
    _artifacts(root, actual["views"])
    return digest, registration["projection"], None
