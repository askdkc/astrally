"""Fit the actor to registered foregrounds while keeping one deformable cloud."""

import json
import math
import time

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256

from .multiview import View


def reference(folder, name, item, width):
    import cv2

    path = folder / item["file"]
    if path.resolve() != path or path.parent != folder or sha256(path) != item["sha256"]:
        raise ValueError("Changed or external reference")
    x0, y0, x1, y1 = item["crop"]
    values = [item[key] for key in ("scale", "yaw", "pitch", "roll", "exposure", "black", "blink")]
    if not (
        np.isfinite([*values, *item["principal"], *item["torso"]]).all()
        and 0.1 <= item["exposure"] <= 2
        and 0 <= item["blink"] <= 1
        and 100 <= item["scale"] <= 20000
        and 100 <= item["torso"][3] <= 20000
        and 64 <= x1 - x0 <= 4096
        and 64 <= y1 - y0 <= 4096
        and (y1 - y0) <= 3 * (x1 - x0)
    ):
        raise ValueError("Invalid reference calibration")
    with Image.open(path) as im:
        if not 0 <= x0 < x1 <= im.width or not 0 <= y0 < y1 <= im.height:
            raise ValueError("Invalid image crop")
        rgb = np.array(im.convert("RGB").crop(item["crop"]), dtype="f")
    rgb = np.clip((rgb - item["black"]) / (255 * item["exposure"]), 0, 1)
    mask = np.zeros(rgb.shape[:2], np.uint8)
    contour = np.array(item["outline"], np.int32) - [x0, y0]
    cv2.fillPoly(mask, [contour.astype(np.int32)], 255)
    # Refine the portrait silhouette within the hand-registered contour band.
    gc = np.full(mask.shape, cv2.GC_PR_BGD, np.uint8)
    gc[mask > 0] = cv2.GC_PR_FGD
    band = np.ones((41, 41), np.uint8)
    gc[cv2.erode(mask, band) > 0] = cv2.GC_FGD
    gc[cv2.dilate(mask, band) == 0] = cv2.GC_BGD
    if item["role"] == "fit" and name == "front":
        cv2.setRNGSeed(21)
        cv2.grabCut(np.asarray(rgb * 255, np.uint8), gc, None, None, None, 2, cv2.GC_INIT_WITH_MASK)
        mask = (gc % 2).astype("f")
    else:
        mask = mask.astype("f") / 255
    if name in ("right", "back34"):
        # The insets are tinted by the translucent navy interface.
        rgb = np.clip((rgb - [0.0, 0.055, 0.12]) * [1.04, 1.015, 1.01], 0, 1).astype("f")
    rgba = np.dstack((rgb * mask[:, :, None], mask))
    angle, pitch, roll = np.radians([item[k] for k in ["yaw", "pitch", "roll"]])

    def rotation(*xyz):
        return cv2.Rodrigues(np.array(xyz, float))[0]

    r = (
        rotation(0, 0, roll)
        @ rotation(pitch, 0, 0)
        @ np.diag([1.0, -1.0, -1.0])
        @ rotation(0, angle, 0)
    )
    distance = 1.24
    centre = np.array([0.0, 0.0, -0.042]) - r[2] * distance
    f = item["scale"] * distance
    cx, cy = item["principal"]
    k = np.array([[f, 0, cx - x0], [0, f, cy - y0], [0, 0, 1.0]])
    return View(name, rgba, k, r, centre, item["sha256"]).resized(width)


def registration(item):
    import cv2

    yaw, pitch, roll = np.radians([item[k] for k in ["yaw", "pitch", "roll"]])
    tyaw, cx, cy, scale = item["torso"]

    def rotation(*xyz):
        return cv2.Rodrigues(np.array(xyz, float))[0]

    basis = np.diag([1.0, -1.0, -1.0])
    head = rotation(0, 0, roll) @ rotation(pitch, 0, 0) @ basis @ rotation(0, yaw, 0)
    torso = rotation(0.055, 0, 0) @ basis @ rotation(0, np.deg2rad(tyaw), 0)
    target = np.array([cx, cy]) - item["principal"]
    target = target / item["scale"] * 1.24
    loc = np.array([target[0], target[1], 1.225])
    pivot = np.array([0.0, -0.121, 0.014])
    matrix = head.T @ torso
    shift = head.T @ (loc - [0, 0, 1.24]) - matrix @ pivot + [0, 0, -0.042]
    shift = np.clip(shift, -0.018, 0.018)
    return matrix.astype("f"), shift.astype("f")


def expression(rig, weights):
    import base64

    offsets = np.zeros((20018, 3), "f")
    for name, w in weights.items():
        t = rig["targets"][name]
        a = np.frombuffer(base64.b64decode(t["records"]), "<u2").reshape(-1, 7)
        use = a[:, 0] < 20018
        offsets[a[use, 0]] += w * a[use, 1:4].view("<i2") * np.array(t["scale"][:3])
    return offsets


def pose(model, item, rig, body):
    result = model.copy()
    if item.get("blink"):
        result[:20018, :3] += expression(
            rig, dict(eyeBlinkLeft=item["blink"], eyeBlinkRight=item["blink"])
        )
        for lid in rig.get("lids", {}).values():
            lo, hi = lid["range"]
            if hi <= len(model):
                blink = item["blink"]
                result[lo:hi, 1] -= np.asarray(lid["travel"]) * blink
                result[lo:hi, 2] += lid["depth"] * blink * (2 - blink)
    if item.get("jaw"):
        result[:20018, :3] += expression(rig, {"jawOpen": item["jaw"]})
    mat, shift = registration(item)
    result[body, :3] = model[body, :3] @ mat.T + shift
    result[body, 3:12] = (mat @ model[body, 3:12].reshape(-1, 3, 3)).reshape(-1, 9)
    result[body, 16:] = (model[body, 16:].reshape(-1, 3, 3) @ mat.T).reshape(-1, 9)
    return result


def lids(start):
    """Additional upper lid coverage in the measured canonical eye sockets."""
    u, t = np.meshgrid(np.linspace(-1, 1, 34), np.linspace(0, 1, 13))
    arc = np.sqrt(1 - u * u)
    travel = (t * 0.014 * arc).ravel().tolist()
    depth = 0.014
    panels, controls = [], {}
    for sign, name in ((-1, "eyeBlinkRight"), (1, "eyeBlinkLeft")):
        xyz = np.stack(
            (
                sign * (0.031 + 0.014 * u),
                0.019 + 0.014 * arc - 0.0006 * u,
                0.039 - 0.004 * u - 0.003 * u * u + 0.004 * np.sin(t * 3) - depth,
            ),
            -1,
        )
        row = np.zeros((u.size, 25), "f")
        row[:, :3] = xyz.reshape(-1, 3)
        row[:, [3, 7, 11]] = [0.00086, 0.00096, 0.00045]
        row[:, 12] = np.clip((0.8 - abs(u.ravel())) * 30, -11, 3) - 3 * np.clip(
            (0.35 - t.ravel()) / 0.35, 0, 1
        )
        row[:, 13:16] = np.array([0.95, 0.695, 0.54]) * (
            1.02 - 0.18 * t * t - 0.10 * abs(u)
        ).reshape(-1, 1)
        panels.append(row)
        controls[name] = dict(range=[start, start + len(row)], travel=travel, depth=depth)
        start += len(row)
    return np.vstack(panels), controls


def initialise(base, geometry, rig):
    from .actor import gaussian_model
    from .studio import assemble
    from .uniform import locks, tailored_layers

    current, parts = assemble(gaussian_model(np.load(base / "prediction.npy")), geometry)
    original = np.load(base / "gaussians.npy")
    if not np.array_equal(current, original):
        raise ValueError("Saved bind cloud failed template replay")
    layers = tailored_layers(geometry)
    m = current.copy()
    hair, body = parts["bob"][0], parts["female"][0]
    # Take out only clothing predictions. The trained face retains its indices.
    m[:hair, 12][m[:hair, 1] < -0.113] = -12
    # Underlying bust and sleeves sit beneath separate tailored panels.
    body_support = m[body : body + 17800]
    body_support[:, 0] *= 0.88
    body_support[:, 2] = -0.055 + (body_support[:, 2] + 0.055) * 0.8
    body_support[:, 1] -= 0.015
    m[hair:body, 1] = 0.012 + 1.012 * (m[hair:body, 1] - 0.012)
    layers["locks"] = locks(m[hair:body])
    # Prevent the original bust surface from penetrating the new vest.
    body_support[:, 2] = np.clip(body_support[:, 2], -0.113, -0.004)
    body_support[:, 0] *= 0.91
    body_support[:, 12] -= 2
    # Front tips should taper forwards rather than splay away from the cheek.
    tx, ty, tz = m[hair:body, :3].T
    front = np.clip((tz + 0.05) / 0.055, 0, 1)
    tx *= 1 - 0.07 * front
    ty -= 0.013 * front * np.clip(-ty / 0.06, 0, 1)
    tz += 0.014 * front
    head = m[:hair]
    # Shorten the nape in back, keep the two long cheek locks.
    ty += 0.006 * np.clip((-tz - 0.062) / 0.056, 0, 1) * np.clip((-ty - 0.015) / 0.048, 0, 1)
    # The bridge recedes into the cheek. Protect the lip ring and eyelids.
    xx, yy, zz = head[:, :3].T
    jaw = np.exp(-(((yy + 0.078) / 0.023) ** 2)) * np.clip((zz - 0.005) / 0.024, 0, 1)
    zz -= jaw * 0.009
    # Keep stray learned points inside the side contour of the bob.
    outer = (np.abs(xx) > 0.068) & (zz < -0.012) & (yy > -0.11)
    head[outer, 12] -= 4
    # Shape the right part around the pinna on the fitted anatomy.
    for layer in [m[hair:body], layers["locks"]]:
        ax, ay, az = layer[:, :3].T
        arc = np.clip((-0.052 - ax) / 0.029, 0, 1) * np.exp(-(((ay - 0.004) / 0.041) ** 2))
        lift = np.exp(-(((az + 0.048) / 0.033) ** 2)) * arc
        ax += 0.026 * lift
        az -= 0.018 * arc * np.clip((0.01 - az) / 0.034, 0, 1)
    # Follow the ear shell of the pinned anatomical master.
    from .gate import DATA
    from .studio import _axes, _surface

    xx0, yy0, zz0 = geometry["female"].T
    ear_xyz = np.column_stack((xx0 * 1.07, zz0 - 1.51, -yy0 - 0.087))
    with np.load(DATA / "female.npz") as mesh:
        tris = mesh["tri"]
    mid = ear_xyz[tris].mean(1)
    near = (mid[:, 0] < -0.067) & (mid[:, 1] > -0.036) & (mid[:, 1] < 0.031) & (mid[:, 2] < -0.016)
    ear, norm = _surface(ear_xyz, tris[near], 1200, 83)
    _axes(ear, norm, [0.2, 1.0, 0.01], 0.00125, 0.00135, 0.0005)
    ear[:, 13:16] = np.array([0.97, 0.66, 0.48]) * (
        0.61 + 0.27 * abs(norm[:, 0, None]) + 0.11 * norm[:, 1, None]
    )
    # Set the pinna into the temple. Darken the recess behind the helix.
    crease = np.exp(-(((ear[:, 2] + 0.047) / 0.010) ** 2) - ((ear[:, 1] - 0.004) / 0.018) ** 2)
    ear[:, 13:16] *= 0.86 - 0.25 * crease[:, None]
    ear[:, 0] += 0.002 * crease
    layers["ear"] = ear

    # Ease the nasal bridge and clear the lip plane on the two profiles.
    nose = np.exp(-((xx / 0.014) ** 2 + ((yy + 0.002) / 0.019) ** 2)) * np.clip(
        (zz - 0.045) / 0.018, 0, 1
    )
    zz -= 0.004 * nose
    # Keep the visible cheek envelope smooth as incidence approaches grazing.
    cheek = (np.abs(xx) < 0.058) & (zz > 0.002) & (yy < 0.011) & (yy > -0.09)
    far = np.clip((abs(xx) - 0.018) / 0.021, 0, 1) * np.clip((0.013 - yy) / 0.02, 0, 1)
    fade = np.clip((zz - 0.003) / 0.015, 0, 1) * cheek * far
    c = np.array([0.982, 0.728, 0.545])
    # Regularize the *directional* color only. Preserve the front for acting.
    change = (c - head[:, 13:16]) * fade[:, None] * 0.64
    head[:, 16:] += np.stack(
        (-np.sign(xx[:, None]) * change, change * 0, change * 0), axis=-1
    ).reshape(-1, 9)
    # Retreat from the bright hair edge near the cheek without moving the mouth.
    head[:, 1] = head[:, 1] * 0.93 + 0.001
    # Preserve the supplied wide eye openings through the brow transition.
    eye = np.exp(-(((abs(xx) - 0.032) / 0.019) ** 4) - ((yy - 0.019) / 0.014) ** 4) * np.clip(
        (zz - 0.011) / 0.022, 0, 1
    )
    yy += (yy - 0.019) * 0.13 * eye
    xx += (xx - np.sign(xx) * 0.032) * 0.075 * eye
    head[:, 0] *= 1.015
    chin = (yy < -0.055) & (yy > -0.095) & (zz > 0.01) & (abs(xx) < 0.044)
    head[chin, 13:16] += 0.17 * (c - head[chin, 13:16])
    # Fill the lower bridge from the fitted skin surface; keep the nostril
    # and lip seam splats free to move with their expression targets.
    edge = (abs(xx) < 0.029) & (yy < -0.015) & (yy > -0.074) & (zz > 0.022)
    midline = np.exp(-(((yy + 0.036) / 0.011) ** 2)) * (np.abs(xx) < 0.019)
    amount = (0.32 * edge * (1 - midline))[:, None]
    rgb = (c - head[:, 13:16]) * amount
    # Use the view Z coefficient to preserve frontal color at grazing incidence.
    head[:, 13:16] += rgb
    head[:, 18:25:3] += rgb
    # Lower the tailored shell to expose the measured neck and shorten its stand.
    for name, layer in layers.items():
        if name not in ("neck", "locks", "ear"):
            layer[:, 1] -= 0.004
    neck = layers["neck"]
    neck[:, 1] = neck[:, 1] * 1.12
    neck[:, 13:16] *= np.clip((-0.08 - neck[:, 1]) * 3 + 0.96, 0.78, 1.04)[:, None]
    # Shared pattern corrections from the fit views. Blend the displacement
    # through the neck so the garment follows the shoulder sockets.
    offset = np.array([0.00625, -0.0045, -0.021], np.float32)
    scale = np.array([0.97, 1.0, 1.0175], np.float32)
    for name, layer in layers.items():
        if name not in ("neck", "ear", "locks"):
            layer[:, :3] = layer[:, :3] * scale + offset
            layer[:, 3:12].reshape(-1, 3, 3)[:] *= scale[None, :, None]
    body_support[:, :3] += offset
    curve = np.clip((-neck[:, 1] - 0.05) / 0.064, 0, 1)
    neck[:, :3] += offset * curve[:, None]
    neck[:, 2] += 0.012 * (1 - curve)
    # Stabilise the reference side locks in the uncovered temple transition.
    fringe = layers["locks"]
    fringe[:, 1] += (
        0.003 * np.clip((-fringe[:, 2] - 0.048) / 0.06, 0, 1) * np.clip(-fringe[:, 1] / 0.05, 0, 1)
    )

    # Anchor the lower bob at the neck rather than cutting it off above the band.
    for layer in (m[hair:body], layers["locks"]):
        u, v, d = layer[:, :3].T
        nape = np.clip((-d - 0.05) / 0.07, 0, 1) * np.clip((-v - 0.008) / 0.048, 0, 1)
        v -= 0.009 * nape
        # Tuck ends below the jaw behind the ear so the far side cannot
        # project into the opening between the chin and the shirt.
        tip = np.clip((-v - 0.069) / 0.04, 0, 1) * np.clip((d + 0.067) / 0.045, 0, 1)
        d -= 0.029 * tip
        v += 0.009 * tip
        d += 0.006 * nape
        layer[:, 13:16] *= 1 - 0.23 * nape[:, None]
    # Small changes to individual ends follow the existing 3D locks.
    for layer in (m[hair:body], layers["locks"]):
        u, v, d = layer[:, :3].T
        curl = np.clip((-v - 0.036) / 0.035, 0, 1)
        a = np.arctan2(u, -d - 0.042)
        v += curl * (0.006 * np.cos(14 * a) + 0.004 * np.sin(23 * a))
        u *= 1 - 0.034 * curl
        d += curl * 0.004
    body_ids = np.arange(body, body + 17800)
    start = len(m)
    for key, layer in layers.items():
        parts[key] = [start, start + len(layer)]
        start += len(layer)
    layers["lids"], rig["lids"] = lids(start)
    parts["lids"] = [start, start + len(layers["lids"])]
    return (
        np.vstack([m, *layers.values()]),
        parts,
        np.r_[body_ids, np.arange(len(m), parts["locks"][0])],
    )


def audit_images(folder, refs, model, rig, body, raster, width=320):
    import cv2

    results = {}
    images = []
    for name, (v, item) in refs.items():
        pred = raster.render(pose(model, item, rig, body), v)[0]
        err = abs(pred - v.rgba)

        def pack(a):
            img = a[:, :, :3] + (1 - a[:, :, 3:]) * 0.15
            return np.round(img.clip(0, 1) * 255).astype("uint8")

        a = pack(v.rgba)
        b = pack(pred)
        comparison = np.hstack((a, b, np.uint8((err[:, :, :3] * 4).clip(0, 1) * 255)))
        Image.fromarray(comparison).save(folder / f"{name}.png")
        target = v.rgba[:, :, 3] > 0.5
        output = pred[:, :, 3] > 0.5
        results[name] = dict(
            mae=float(err[:, :, :3].mean()),
            iou=float((target & output).sum() / (target | output).sum()),
        )
        panel = np.zeros(
            (
                max(round(width * len(x.rgba) / x.rgba.shape[1]) for x, _ in refs.values()),
                width * 2,
                3,
            ),
            np.uint8,
        )
        pair = cv2.resize(
            np.hstack((a, b)),
            (width * 2, round(width * len(a) / a.shape[1])),
            interpolation=cv2.INTER_AREA,
        )
        panel[: len(pair)] = pair
        images.append(panel)
    Image.fromarray(
        np.vstack([np.hstack(images[i : i + 2]) for i in range(0, len(images), 2)])
    ).save(folder / "sheet.jpg", quality=94)
    (folder / "metrics.json").write_text(json.dumps(results, indent=2))
    return results


def run(base, target, out, geometry, record, gate, steps):
    from .gaussians import Raster
    from .metal import MetalViews

    cpu = Raster()
    gpu = MetalViews(cpu)
    rig = read_json(base / "rig.json")
    items = read_json(target / "cameras.json")
    validate_views(items)
    refs = {name: (reference(target, name, item, 512), item) for name, item in items.items()}
    model, parts, body = initialise(base, geometry, rig)
    scores = {}
    for name in ("before", "seed"):
        folder = out / name
        folder.mkdir()
        before = np.load(base / "gaussians.npy") if name == "before" else model
        scores[name] = audit_images(folder, refs, before, rig, body[body < len(before)], gpu, 256)
    np.save(out / "seed.npy", model)
    optimize(out, model, parts, body, rig, refs, steps, cpu, gpu)
    scores["after"] = read_json(out / f"step-{steps}" / "metrics.json")
    return model, parts, body, rig, gpu, scores


def optimize(out, model, parts, body, rig, refs, steps, cpu, gpu):

    from .train import dump

    start = time.perf_counter()
    m = np.zeros_like(model)
    v = np.zeros_like(model)
    bind = model.copy()
    rng = np.random.default_rng(87)
    names = [k for k, (view, item) in refs.items() if item["role"] == "fit"]
    active = []
    arena = {}
    for name in names:
        view, item = refs[name]
        for width in (192, 320, 448):
            a = view.resized(width)
            a.rgba = np.ascontiguousarray(a.rgba[: len(a.rgba) // 8 * 8])
            arena[name, width] = a
    # Independent trust regions for skin, clothing, hair and optical coefficients.
    face = parts["bob"][0]
    limit = np.zeros_like(model)
    limit[:, 16:] = 0.02
    limit[:face, 13:16] = 0.010
    limit[:face, 16:] = 0.009
    limit[face : parts["bob"][1], 13:16] = 0.046
    limit[face : parts["bob"][1], 16:] = 0.019
    limit[parts["female"][0] : parts["neck"][0], 13:16] = 0.024
    limit[parts["neck"][0] :, 13:16] = 0.021
    limit[parts["neck"][0] :, 16:] = 0.015
    limit[parts["locks"][0] :, 13:16] = 0.043
    limit[face : parts["bob"][1], :3] = 0.00036
    limit[face : parts["bob"][1], 3:12] = 0.000075
    limit[face : parts["bob"][1], 12] = 0.4
    limit[parts["locks"][0] :, :3] = 0.00037
    limit[parts["lids"][0] :] = 0
    lower, upper = bind - limit, bind + limit
    errors = []

    for it in range(1, steps + 1):
        progress = it / steps
        width = 192 if progress < 0.19 else 320 if progress < 0.65 else 448
        if not active:
            active = list(rng.permutation(names + ["front", "right34", "left"]))
        k = active.pop()
        observation = arena[k, width]
        item = refs[k][1]
        posed = pose(model, item, rig, body)
        pred, grad = gpu.render(posed, observation, True, background=(0.95 if it % 2 else 0.05))
        if item["blink"] or k == "back34":
            grad[:face] *= 0.05
        elif k != "front":
            grad[:face] *= 0.25
        matrix, _ = registration(item)
        grad[body, :3] = grad[body, :3] @ matrix
        grad[body, 3:12] = (matrix.T @ grad[body, 3:12].reshape(-1, 3, 3)).reshape(-1, 9)
        grad[body, 16:] = (grad[body, 16:].reshape(-1, 3, 3) @ matrix).reshape(-1, 9)
        decay = 0.065**progress
        rates = np.array(
            [0.00015 * decay] * 3 + [0.000035 * decay] * 9 + [0.024] + [0.0045] * 3 + [0.0009] * 9,
            "f",
        )
        rates[12:] *= 1 - 0.92 * progress**3
        correction = math.sqrt(1 - 0.999**it) / (1 - 0.9**it)
        cpu.lib.step(len(model), model, grad, m, v, rates, correction)
        # Preserve the bind IDs and restrict facial drift near lip and eyelid contacts.
        np.clip(model, lower, upper, out=model)
        errors.append(float(np.abs(pred - observation.rgba).mean()))
        if it % 100 == 0 or it == steps:
            with (out / "training.jsonl").open("a") as stream:
                print(
                    json.dumps(
                        dict(
                            step=it,
                            width=width,
                            seconds=time.perf_counter() - start,
                            mean_rgba_error=float(np.mean(errors[-100:])),
                        )
                    ),
                    file=stream,
                )
        if it == steps:
            # At the unobserved angles, suppress chromatic noise without
            # erasing the anisotropic luminance learned along the strands.
            for layer in ("locks", "bob", "vest", "shirt", "neck", "ear"):
                lo, hi = parts[layer]
                light = model[lo:hi, 13:16] - bind[lo:hi, 13:16]
                shade = light @ np.array([0.299, 0.587, 0.114])
                model[lo:hi, 13:16] = bind[lo:hi, 13:16] + 0.12 * light + 0.72 * shade[:, None]
                model[lo:hi, 16:] *= 0.65
                if layer in ("shirt", "vest", "neck"):
                    # Keep reflectance changes on the fabric independent of
                    # projected trim and the inset's translucent background.
                    model[lo:hi, 13:16] = 0.74 * bind[lo:hi, 13:16] + 0.26 * model[lo:hi, 13:16]
                    model[lo:hi, 16:] *= 0.25
            np.clip(model[:, 13:16], 0.0, 1.0, out=model[:, 13:16])
        if it in (200, 600, steps):
            path = out / f"step-{it}"
            path.mkdir()
            np.save(path / "model.npy", model)
            audit_images(path, refs, model, rig, body, gpu, 240)
    dump(out / "parts.json", parts)


def validate_views(items):
    fit = {"front", "left", "right", "left34", "right34", "back34"}
    review = {"close", "speaking"}
    if set(items) != fit | review or any(
        item["role"] != ("fit" if key in fit else "review") for key, item in items.items()
    ):
        raise ValueError("Expected six labeled fit views and two independent review crops")
    if {items[k]["sha256"] for k in fit} & {items[k]["sha256"] for k in review}:
        raise ValueError("Review photos must be separate from training")


def inspect_orbit(out, model, parts, gpu):
    """Saved checkpoints and ablations share the same camera and depth order."""
    import hashlib

    import cv2

    from .actor import camera

    captures = out / "generated"
    captures.mkdir()
    cameras = {}
    contributions = {}
    contact = []
    for angle in (0, -30, 30, -60, 60, -90, 90, -135, 135, 180):
        name = "front" if angle == 0 else f"yaw{angle:+d}"
        cam = camera(angle)
        rotation = cv2.Rodrigues(np.array([0.15, 0.0, 0.0]))[0] @ np.array(cam["R"])
        k = np.array([[2080.0, 0, 383.5], [0, 2080.0, 326.5], [0, 0, 1.0]])
        centre = np.array([0, 0, -0.042]) - rotation[2] * 1.23
        v = View(name, np.zeros((824, 768, 4), "f"), k, rotation, centre, "")
        cameras[name] = dict(
            R=rotation.tolist(),
            K=k.tolist(),
            centre=centre.tolist(),
            size=[768, 824],
            split="generated",
        )
        full = gpu.render(model, v)[0]
        color = full[:, :, :3] + (1 - full[:, :, 3:]) * np.array([0.014, 0.104, 0.165], "f")
        frame = Image.fromarray(np.rint(color.clip(0, 1) * 255).astype("uint8"))
        frame.save(captures / (name + ".png"))
        contact.append(np.asarray(frame.resize((336, 361), Image.Resampling.LANCZOS)))
        for key, witness in dict(
            bob=180, female=90, locks=-60, vest=0, shirt=0, collar_l=0, collar_r=0
        ).items():
            if angle != witness:
                continue
            lo, hi = parts[key]
            block = model[lo:hi]
            ablated = gpu.render(np.vstack((model[:lo], model[hi:])), v)[0]
            contributions[key] = dict(
                start=lo,
                points=hi - lo,
                opaque=int((block[:, 12] > 0).sum()),
                camera=name,
                pixels=int((np.max(abs(full - ablated), axis=2) > 1 / 255).sum()),
                block_sha256=hashlib.sha256(block.tobytes()).hexdigest(),
            )
    Image.fromarray(np.vstack([np.hstack(contact[:5]), np.hstack(contact[5:])])).save(
        out / "views.png"
    )
    return cameras, contributions


def refine(base, target, out, gate, steps):
    from .fitting import prepare_humanoit
    from .gate import prove, verify_live
    from .train import dump, write_ply, write_viewer

    start = time.perf_counter()
    if not gate.get("connected") or gate["preflight"]["result"]["ok"] is not True:
        raise ValueError("MCP connection required")
    if not 100 <= steps <= 3000:
        raise ValueError("Invalid step count")
    for folder, files in (
        (
            base,
            [
                "report.json",
                "mcp-lispect.json",
                "gaussians.npy",
                "prediction.npy",
                "viewer.html",
                "rig.json",
            ],
        ),
        (target, ["cameras.json"]),
    ):
        for file in files:
            if (folder / file).resolve() != folder / file:
                raise ValueError("Linked reference or base")
    verify_live(base)
    source = read_json(base / "report.json")
    if source["profile"] != "female-bob" or source.get("refinement"):
        raise ValueError("Select the original female-bob actor for the reference solve")
    record, geometry = prepare_humanoit("female-bob")
    gate["humanoit"] = record
    gate["fit_proof"] = prove(gate["connected"], gate["inventory"], fitting=record)
    manifest = read_json(target / "cameras.json")
    validate_views(manifest)
    if manifest["front"]["sha256"] != source["source_sha256"]:
        raise ValueError("The actor and garment fit must share the same front portrait")
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "references.json", manifest)
    np.savez_compressed(out / "humanoit-fit.npz", **geometry)
    model, parts, body, rig, gpu, scores = run(base, target, out, geometry, record, gate, steps)
    np.save(out / "gaussians.npy", model)
    model = np.load(out / "gaussians.npy", allow_pickle=False)
    if not np.isfinite(model).all():
        raise ValueError("Non-finite fitted model")
    cameras, components = inspect_orbit(out, model, parts, gpu)
    gate["components"] = components
    gate["comparisons"] = {
        name: [round(scores[stage][name]["mae"] * 1e6) for stage in ("before", "after")]
        for name in manifest
    }
    dump(out / "scores.json", scores)
    dump(out / "measured.json", gate)
    gate["postflight"] = prove(
        gate["connected"],
        gate["inventory"],
        components,
        fitting=record,
        comparisons=gate["comparisons"],
    )
    dump(out / "mcp-lispect.json", gate)
    rig["parts"] = parts
    dump(out / "rig.json", rig)
    dump(out / "cameras.json", cameras)
    write_ply(out / "neutral.ply", model)
    credit = "Director-supplied views · LAM-20K · Humanoit · Mint Bob · Dan Ulrich anatomy · Kyoko"
    write_viewer(out, model, cameras, credit, "front", rig=rig)
    report = dict(
        version="astrally.face-actor/1",
        profile="female-bob",
        refinement=True,
        credit=credit,
        device="metal",
        steps=steps,
        base_sha256=source["checkpoint_sha256"],
        source_sha256=source["source_sha256"],
        references_sha256=sha256(out / "references.json"),
        checkpoint_sha256=sha256(out / "gaussians.npy"),
        mcp_lispect=sha256(out / "mcp-lispect.json"),
        viewer_sha256=sha256(out / "viewer.html"),
        rig_sha256=sha256(out / "rig.json"),
        rig_channels=list(rig["targets"]),
        gaussians=len(model),
        generated_views=len(cameras),
        audio_sha256=source.get("audio_sha256"),
        training_crops=6,
        review_crops=2,
        total_seconds=time.perf_counter() - start,
        diagnostic_only=True,
    )
    dump(out / "report.json", report)
    return report
