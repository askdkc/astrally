"""A single photograph to an editable Gaussian head and facial controls."""

from __future__ import annotations

import json
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def prepare(source, models):
    """Detect a single face, center the head and remove the original background."""
    import cv2
    from onnxruntime import InferenceSession

    with Image.open(source) as im:
        image = ImageOps.exif_transpose(im).convert("RGBA")
        image.thumbnail((1440, 1440))
    w, h = image.size
    rgb = np.asarray(image)[:, :, :3]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    try:
        detector = cv2.FaceDetectorYN.create(str(models / "yunet.onnx"), "", (w, h), 0.75)
        _, faces = detector.detect(bgr)
    except cv2.error as exc:
        raise ValueError(f"Face detector failed: {exc}") from exc
    if faces is None or len(faces) != 1:
        raise ValueError("Supply one clear, forward-facing portrait")
    face = faces[0]
    left, right = face[4:8].reshape(2, 2)
    eyes = (left + right) / 2
    distance = np.linalg.norm(right - left)
    if distance < 32:
        raise ValueError("Portrait too small")
    if image.getextrema()[3][0] < 255:
        alpha = np.asarray(image)[:, :, 3] / 255
    else:
        blob = cv2.dnn.blobFromImage(bgr, 1 / 127.5, (192, 192), (127.5,) * 3, swapRB=True)
        try:
            net = InferenceSession(str(models / "segment.onnx"), providers=["CPUExecutionProvider"])
            output = net.run(None, {net.get_inputs()[0].name: blob})[0]
        except Exception as exc:
            raise ValueError(f"Portrait segmentation failed: {exc}") from exc
        alpha = cv2.resize(output[0, 1], (w, h))
    x, y = np.rint(eyes).astype(int)
    if not (0 <= x < w and 0 <= y < h) or alpha[y, x] < 0.5:
        raise ValueError("Missing foreground at detected eyes")
    alpha = np.clip((alpha - 0.15) / 0.7, 0, 1)[:, :, None]
    matte = np.round(255 + alpha * (rgb.astype("f") - 255)).astype("uint8")
    span = max(4.5 * distance, 1.55 * face[3])
    angle = np.degrees(np.arctan2(*(right - left)[::-1]))
    transform = cv2.getRotationMatrix2D(tuple(map(float, eyes)), float(angle), 518 / span)
    transform[:, 2] += np.array([258.5, 211]) - eyes
    crop = cv2.warpAffine(
        matte, transform, (518, 518), flags=cv2.INTER_LANCZOS4, borderValue=(255,) * 3
    )
    return crop, dict(box=face.tolist(), working_size=[w, h], image_to_crop=transform.tolist())


def gaussian_model(attributes):
    """Convert predicted WXYZ and physical standard deviations to covariance factors."""
    a = attributes
    if a.shape != (20018, 14) or not np.isfinite(a).all():
        raise ValueError("Invalid LAM output")
    w, x, y, z = a[:, 10:].T
    o = x * 0
    cross = np.stack([o, -z, y, z, o, -x, -y, x, o], axis=-1).reshape(-1, 3, 3)
    rotation = np.eye(3) + 2 * (cross @ cross + cross * w[:, None, None])
    model = np.zeros((len(a), 25), np.float32)
    model[:, :3] = a[:, :3]
    model[:, 3:12] = (rotation * a[:, None, 7:10]).reshape(-1, 9)
    model[:, 12] = np.clip(a[:, 6], -12, 10)
    model[:, 13:16] = a[:, 3:6]
    return model


def subdivide(template, faces, shapes):
    """Recover the FLAME edge midpoint order from the actual checkpoint topology."""
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [0, 2]], faces[:, [1, 2]]]), axis=1)
    pairs = np.unique(edges[edges[:, 0] < 5023], axis=0)
    ordered = pairs[np.argsort(pairs[:, 1])]
    if (
        shapes.shape != (52, 5023, 3)
        or ordered.shape != (29990, 2)
        or not np.array_equal(ordered[:, 1], np.repeat(np.arange(5023, 20018), 2))
    ):
        raise ValueError("Expected LAM-20K and matching ARKit targets")
    ids = ordered[:, 0].reshape(-1, 2)
    if not np.allclose(template[5023:], template[ids].mean(1), atol=1e-6):
        raise ValueError("Template subdivision mismatch")
    return np.concatenate([shapes, shapes[:, ids].mean(2)], axis=1).astype("f")


def camera(angle, width=512):
    import cv2

    rot = np.diag([1.0, -1.0, -1.0]) @ cv2.Rodrigues(np.array([0.0, np.deg2rad(angle), 0]))[0]
    k = width * 2.25
    mid = (width - 1) / 2
    return dict(
        R=rot.tolist(),
        centre=(-rot[2] * 0.8).tolist(),
        K=[[k, 0, mid], [0, k, mid], [0, 0, 1]],
        size=[width, width],
        split="generated",
    )


def complete_cranium(model, vertices, faces, raster):
    """Fit a continuous back surface where LAM collapses the occluded skull.

    Use the learned offsets that stay near their bind locations. Diffuse the
    observed displacement and appearance across the template adjacency. Add
    tangent-aligned surface Gaussians at triangle barycentres on the far side.
    """
    v = vertices
    offsets = model[:, :3] - v
    trust = np.exp(-np.sum(offsets**2, axis=1) / (0.012**2)) * np.clip(model[:, 12] + 3, 0, 1)
    edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    u, t = np.vstack([edges, edges[:, ::-1]]).T
    degree = np.bincount(u, minlength=len(v)).clip(1)

    def smooth(x):
        return np.column_stack(
            [np.bincount(u, weights=c[t], minlength=len(v)) / degree for c in x.T]
        )

    delta = offsets * trust[:, None]
    for _ in range(5):
        delta = 0.8 * smooth(delta) + 0.2 * delta
    fitted = v + delta
    # Robust seed colors in the visible skin region. The unseen rear inherits
    # the closest reliable scalp and neck colors, never a second photo.
    skin = (v[:, 2] > 0.025) & (v[:, 1] > 0.035) & (trust > 0.15)
    if not np.any(skin):
        raise ValueError("No reliable facial appearance")
    from .multiview import View

    cam = camera(0, 256)
    view = View(
        "frontal",
        np.zeros((256, 256, 4), "f"),
        np.array(cam["K"]),
        np.array(cam["R"]),
        np.array(cam["centre"]),
        "",
    )
    rgb = raster.render(model, view)[0]
    q = (fitted - view.centre) @ view.R.T @ view.K.T
    x, y = np.rint(q[:, :2] / q[:, 2:]).astype(int).T.clip(0, 255)
    samples = rgb[y, x, :3]
    pigment = np.median(samples[skin], axis=0)
    observed = ((v[:, 2] > 0.003) & (rgb[y, x, 3] > 0.92))[:, None]
    color = np.where(observed, samples, pigment)
    for _ in range(24):
        color = np.where(observed, samples, smooth(color))
    tri = fitted[faces]
    centre = tri.mean(axis=1)
    a = tri[:, 1] - tri[:, 0]
    b = tri[:, 2] - tri[:, 0]
    normal = np.cross(a, b)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-10)
    # Occlusion support under the cheeks and scalp. Never bridge the openings
    # swept by the upper and lower lip, or the eyelid contact surfaces.
    horizontal, vertical, depth = centre.T
    eyes = (abs(abs(horizontal) - 0.032) < 0.021) & (abs(vertical - 0.019) < 0.019)
    lips = (abs(horizontal) < 0.034) & (abs(vertical + 0.044) < 0.022)
    mask = ~((eyes | lips) & (depth > 0.01))
    result = np.zeros((mask.sum(), 25), np.float32)
    inset = 0.002 + 0.007 * np.clip((depth[mask] + 0.006) / 0.042, 0, 1)
    result[:, :3] = centre[mask] - inset[:, None] * normal[mask]
    tangent = np.stack((a * 0.55, b * 0.55, normal * 0.0006), axis=2)
    result[:, 3:12] = tangent[mask].reshape(-1, 9)
    result[:, 12] = np.clip(1.7 - depth[mask] * 110, -3, 3)
    light = np.array([-0.47, 0.82, 0.32])
    illumination = 0.77 + 0.28 * np.maximum(0, normal[mask] @ light) + 0.10 * normal[mask, 1]
    result[:, 13:16] = color[faces[mask]].mean(1) * illumination[:, None]
    model = model.copy()
    far = (v[:, 2] < -0.038) & (np.linalg.norm(offsets, axis=1) > 0.028)
    model[far & (model[:, 2] < -0.05), 12] = -10
    # Remove detached background predictions outside the local template envelope.
    from cv2 import flann_Index

    tree = flann_Index(np.ascontiguousarray(fitted.astype("f")), dict(algorithm=1, trees=2))
    _, distance = tree.knnSearch(np.ascontiguousarray(model[:, :3]), 1, params={"checks": 16})
    model[distance[:, 0] > 0.014**2, 12] = -10
    # Use surface samples on the occiput. Learned front splats which
    # extend behind the fitted ear plane produce streaks when seen edge-on.
    posterior = np.clip((-model[:, 2] - 0.002) / 0.023, 0, 1)
    crown = np.clip((model[:, 1] - 0.1) / 0.03, 0, 1)
    model[:, 12] -= 10 * posterior * np.clip((np.abs(model[:, 0]) - 0.031) / 0.018 + crown, 0, 1)
    cloud = np.vstack((model, result))
    match_temples(cloud, len(model))
    return cloud, faces[mask]


def match_temples(cloud, learned_count):
    """Fit first-order angular color between front and grazing observations.

    At the front the predicted color is preserved. At grazing incidence
    regularize both layers towards their shared neighboring surface color.
    """

    def smoothstep(x):
        x = np.clip(x, 0, 1)
        return x * x * (3 - 2 * x)

    x, y, z = cloud[:, :3].T
    w = (
        smoothstep((0.040 - z) / 0.028)
        * smoothstep((abs(x) - 0.037) / 0.018)
        * smoothstep((z + 0.045) / 0.038)
    )
    surface = np.arange(len(cloud)) >= learned_count
    for side in (-1, 1):
        sample = surface & (z > -0.055) & (z < -0.022) & (side * x > 0.042)
        active = (side * x > 0) & (w > 0)
        if not sample.any() or not active.any():
            continue
        fallback = np.median(cloud[sample, 13:16], axis=0)
        heights = np.arange(-0.2, 0.17, 0.008)
        rows = []
        for h in heights:
            band = sample & (abs(y - h) < 0.018)
            rows.append(np.median(cloud[band, 13:16], axis=0) if band.any() else fallback)
        target = np.column_stack([np.interp(y[active], heights, c) for c in np.array(rows).T])

        def direction(camera, points=cloud[active, :3]):
            d = points - camera
            return d / np.linalg.norm(d, axis=1, keepdims=True)

        front = direction([0, 0, 0.8])
        grazing = direction([side * 0.8, 0, 0])
        axis = np.array([-0.815 * side, 0, 0.185])
        shift = (
            w[active, None] * (target - cloud[active, 13:16]) / ((grazing - front) @ axis)[:, None]
        )
        cloud[active, 13:16] -= shift * (front @ axis)[:, None]
        cloud[active, 16:] += (shift[:, :, None] * axis).reshape(-1, 9)


def bind_targets(template, faces, shapes, extra):
    """Pair each Gaussian with positional and angular blendshape derivatives.

    Fit the local infinitesimal rotation from all one-ring edges in a
    least-squares sense. Interpolate at the added triangle samples.
    """
    up = subdivide(template, faces, shapes)
    edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    u, t = edges.T
    e = template[t] - template[u]
    # Normal matrix for cross(omega, edge) = change in edge.
    mat = np.eye(3) * np.sum(e**2, axis=1)[:, None, None] - e[:, :, None] * e[:, None, :]

    def reduce_edges(values):
        return np.stack(
            [np.bincount(u, weights=col, minlength=len(template)) for col in values.T], axis=-1
        )

    inverse = np.linalg.inv(reduce_edges(mat.reshape(-1, 9)).reshape(-1, 3, 3) + np.eye(3) * 1e-7)
    for delta in up:
        rhs = reduce_edges(np.cross(e, delta[t] - delta[u]))
        omega = (inverse @ rhs[:, :, None])[:, :, 0]
        target = np.column_stack((delta, omega))
        if len(extra):
            target = np.vstack([target, target[extra].mean(1)])
        yield target.astype("f")


def blend_packet(template, faces, shapes, extra):
    import base64

    from .performance import NAMES

    targets = {}
    for name, target in zip(NAMES, bind_targets(template, faces, shapes, extra), strict=True):
        if not np.isfinite(target).all():
            raise ValueError("Invalid pose derivative")
        units = np.max(np.abs(target), axis=0) / 32767
        quantized = np.rint(target / np.maximum(units, 1e-12)).astype("<i2")
        active = np.flatnonzero(np.any(quantized, axis=1))
        if not len(active):
            continue
        packet = np.column_stack((active.astype("<u2"), quantized[active].view("<u2"))).astype(
            "<u2"
        )
        targets[name] = dict(
            scale=units.tolist(), records=base64.b64encode(packet.tobytes()).decode("ascii")
        )
    return targets


def load_shapes(path):
    import io

    from .performance import NAMES

    root = "pretrained_models/human_model_files/flame_assets/"
    with tarfile.open(path, "r:") as archive:
        names = json.load(archive.extractfile(root + "pred_expression.json"))["names"]
        if names != NAMES:
            raise ValueError("Rig control order mismatch")
        data = archive.extractfile(root + "flame/flame_arkit_bs.npy").read()
    return np.load(io.BytesIO(data), allow_pickle=False).astype("f")


def generate_views(out, model, raster, parts=None):
    from .multiview import View

    cameras = {}
    folder = out / "generated"
    folder.mkdir()

    def render(angle):
        name = "front" if angle == 0 else f"yaw{angle:+d}"
        cam = camera(angle)
        if parts:
            import cv2

            r = cv2.Rodrigues(np.array([0.112, 0.0, 0.0]))[0] @ np.array(cam["R"])
            cam.update(
                R=r.tolist(),
                centre=(-r[2] * 0.8).tolist(),
                K=[[1024, 0, 255.5], [0, 1024, 230], [0, 0, 1]],
            )
        view = View(
            name,
            np.zeros((512, 512, 4), "f"),
            np.array(cam["K"]),
            np.array(cam["R"]),
            np.array(cam["centre"]),
            "",
        )
        pred = raster.render(model, view)[0]
        background = np.array([0.014, 0.104, 0.165], np.float32) if parts else 0.07
        image = pred[:, :, :3] + (1 - pred[:, :, 3:]) * background
        Image.fromarray(np.rint(image.clip(0, 1) * 255).astype("uint8")).save(
            folder / f"{name}.png", compress_level=2
        )
        return name, cam

    with ThreadPoolExecutor(max_workers=1 if hasattr(raster, "timings") else 4) as pool:
        cameras.update(pool.map(render, (0, 30, 60, 90, 135, 180, -135, -90, -60, -30)))
    return cameras


def build(source, models, out, audio=None, credit="", *, profile, device, gate):
    import time

    from safetensors import SafetensorError

    from astrally.movie.project import sha256

    from .gaussians import Raster
    from .lam import LAM
    from .performance import speech_track
    from .train import dump, write_ply, write_viewer

    start = time.perf_counter()
    if not gate["connected"] or gate["preflight"]["result"]["ok"] is not True:
        raise ValueError("MCP and Lispect preflight required")
    from .fitting import prepare_humanoit
    from .gate import prove

    fitting, geometry = prepare_humanoit(profile)
    gate["humanoit"] = fitting
    gate["fit_proof"] = prove(gate["connected"], gate["inventory"], fitting=fitting)
    for name in ("model.safetensors", "human.tar", "yunet.onnx", "segment.onnx"):
        if not (models / name).is_file():
            raise ValueError(f"Missing {models / name}. See docs/FaceAvatar.md")
    if not source.is_file():
        raise ValueError("Missing source portrait")
    out.mkdir(exist_ok=False, parents=True)
    np.savez_compressed(out / "humanoit-fit.npz", **geometry)
    with ThreadPoolExecutor(max_workers=4) as pool:
        native = pool.submit(Raster)
        portrait = pool.submit(prepare, source, models)
        shapes_job = pool.submit(load_shapes, models / "human.tar")
        audio_job = pool.submit(speech_track, audio) if audio else None
        try:
            network = LAM(models / "model.safetensors")
        except SafetensorError as exc:
            raise ValueError(f"Invalid LAM checkpoint: {exc}") from exc
        prepared, registration = portrait.result()
        before = time.perf_counter()
        attributes = network.predict(prepared)
        inference = time.perf_counter() - before
        raster = native.result()
        shapes = shapes_job.result()
        speech = audio_job.result() if audio_job else None
    np.save(out / "prediction.npy", attributes)
    Image.fromarray(prepared).save(out / "input.png")
    parts = {}
    if profile == "female-bob":
        from .studio import assemble

        model, parts = assemble(gaussian_model(attributes), geometry)
        extra = []
    else:
        model, extra = complete_cranium(
            gaussian_model(attributes), network.template, network.faces, raster
        )
    np.save(out / "gaussians.npy", model)
    model = np.load(out / "gaussians.npy", allow_pickle=False)
    renderer = raster
    if device == "metal":
        from .metal import MetalViews

        renderer = MetalViews(raster)
    with ThreadPoolExecutor(max_workers=2) as pool:
        export = pool.submit(write_ply, out / "neutral.ply", model)
        previews = pool.submit(generate_views, out, model, renderer, parts)
        targets = blend_packet(network.template, network.faces, shapes, extra)
        cameras = previews.result()
        export.result()
    rig = dict(targets=targets, speech=speech, parts=parts)
    if profile == "female-bob":
        from .studio import measure

        gate["components"] = measure(model, parts, raster, cameras, geometry)
        gate["postflight"] = prove(
            gate["connected"], gate["inventory"], gate["components"], fitting=fitting
        )
    dump(out / "mcp-lispect.json", gate)
    dump(out / "rig.json", rig)
    dump(out / "cameras.json", cameras)
    credit = "LAM-20K · He et al. · Inferred views from one photograph" + (
        f" · {credit}" if credit else ""
    )
    write_viewer(out, model, cameras, credit, "front", rig=rig)
    report = dict(
        version="astrally.face-actor/1",
        profile=profile,
        device=device,
        metal=getattr(renderer, "timings", []),
        mcp_lispect=sha256(out / "mcp-lispect.json"),
        viewer_sha256=sha256(out / "viewer.html"),
        rig_sha256=sha256(out / "rig.json"),
        source_sha256=sha256(source),
        model="3DAIGC/LAM-20K",
        credit=credit,
        source_views=1,
        generated_views=len(cameras),
        gaussians=len(model),
        predicted=len(attributes),
        inferred_surface=len(model) - len(attributes),
        rig_channels=list(targets),
        audio_sha256=sha256(audio) if audio else None,
        registration=registration,
        phonemes=len(rig["speech"]["cues"]) if audio else 0,
        inference_seconds=inference,
        total_seconds=time.perf_counter() - start,
        peak_mlx_bytes=network.mx.get_peak_memory(),
        checkpoint_sha256=sha256(out / "gaussians.npy"),
        diagnostic_only=True,
    )
    dump(out / "report.json", report)
    return report


def command(args):
    import asyncio
    import sys
    import wave

    try:
        if args.live and not (0 <= args.port <= 65535 and 0 <= args.http_port <= 65535):
            raise ValueError("Ports must be in 0–65535")
        if args.sample:
            if args.source or args.live or not args.output:
                raise ValueError("Use --sample female-12 with --output and no portrait or --live")
        elif not args.source or (not args.live and (not args.models or not args.output)):
            raise ValueError("Provide a portrait, --models and --output, or select --sample")
        from .gate import connect

        result = asyncio.run(connect(args))
        if args.live:
            return 0
        if args.json:
            print(json.dumps(result))
        elif not args.quiet:
            print(args.output / "viewer.html")
        return 0
    except KeyboardInterrupt:
        return 130
    except (
        ValueError,
        RuntimeError,
        OSError,
        KeyError,
        ImportError,
        wave.Error,
        EOFError,
        tarfile.TarError,
    ) as exc:
        print(json.dumps(dict(error=str(exc))) if args.json else str(exc), file=sys.stderr)
        return 2


def register(commands):
    p = commands.add_parser(
        "face-actor",
        help="Generate a rigged Gaussian head from a single photo, or serve live tracking",
    )
    p.add_argument(
        "source", nargs="?", type=Path, help="Portrait or, with --live, a completed actor directory"
    )
    p.add_argument(
        "--sample", choices=["female-12"], help="Copy the bundled rigged uniform template"
    )
    p.add_argument("--models", type=Path, help="Local LAM and ONNX assets")
    p.add_argument(
        "--humanoit", type=Path, help="Pinned Humanoit checkout (or ASTRALLY_HUMANOIT_HOME)"
    )
    p.add_argument("--profile", choices=["portrait", "female-bob"], default="portrait")
    p.add_argument(
        "--device", choices=["metal", "cpu"], default="metal", help="Generated-view rasterizer"
    )
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--audio", type=Path, help="PCM WAV to recognize and animate")
    p.add_argument("--credit", default="", help="Source credit in report and viewer")
    p.add_argument("--live", action="store_true", help="Receive Live Link Face v6 UDP packets")
    p.add_argument(
        "--bind", default="127.0.0.1", help="UDP interface, use your Mac LAN IP for a phone"
    )
    p.add_argument("--port", default=11111, type=int)
    p.add_argument("--http-port", default=8765, type=int)
    p.add_argument("--subject", help="Only accept this named subject")
    p.set_defaults(func=command)
