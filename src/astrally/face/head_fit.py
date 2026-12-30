"""Joint bounded contour and facial landmark fitting. No texture inputs to the solver."""

import json
import time
from pathlib import Path

import numpy as np
from PIL import Image

from astrally.movie.project import sha256
from astrally.production import opencv_accel

from . import head_template, studio_head
from .head_check import anchors, conflicts, load_pack, measure, prove
from .head_template import Raster, frame, project


class Model:
    def __init__(self, kind="custom"):
        if kind not in ("studio", "custom"):
            raise ValueError("Invalid template")
        self.corrected = None
        self.kind = kind
        self.module = studio_head if kind == "studio" else head_template
        self.base, self.faces, self.owner, *roles = self.module.template()
        self.face_roles = np.concatenate(
            [
                roles[0]
                if roles and name == "Head"
                else np.full(len(q), self.module.GROUPS[name], np.uint8)
                for name, (_, q) in self.faces.items()
            ]
        )
        self.anchors = self.module.ANCHORS
        self.render = Raster(self.faces)
        self.names, axes, columns, limits = zip(
            *self.module.controls(self.base, self.owner), strict=True
        )
        self.weights = np.stack(columns, axis=1)
        self.axes = np.array(axes)
        self.limit = np.float32(limits)
        self.basis = np.eye(3, dtype="f")[self.axes]

    def vertices(self, values):
        if (
            values.shape != self.limit.shape
            or not np.isfinite(values).all()
            or (abs(values) > self.limit).any()
        ):
            raise ValueError("Invalid template controls")
        if self.corrected is not None:
            previous, adjusted = self.corrected
            if not np.array_equal(previous, values):
                raise ValueError("Changed controls after lattice fit")
            return adjusted
        vertices = self.base + self.weights @ (self.basis * values[:, None])
        if np.max(abs(vertices)) > 500:
            raise ValueError("Template exceeds the projection diagnostic bounds")
        return vertices

    def read_values(self, path):
        values = json.loads(path.read_text())
        if values.keys() != set(self.names):
            raise ValueError("Expected the full control set")
        return np.array([values[k] for k in self.names], dtype="f")

    def capture(self, cam, v, shape):
        projection = project(v, cam)
        idx, depth, face = self.render(projection, shape, faces=True)
        actual = np.where(idx < 0, 0, self.face_roles[face])
        return projection, idx, actual, depth


def edge(mask):
    import cv2

    binary = mask.astype("uint8")
    return (binary - cv2.erode(binary, np.ones((3, 3), "uint8"))) > 0


def targets(ref):
    import cv2

    guides = {}
    for code in range(1, 6):
        contour = edge(ref == code)
        if not contour.any():
            continue
        _, labels = cv2.distanceTransformWithLabels(
            (~contour).astype("uint8"), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        y, x = np.where(contour)
        coords = np.zeros((len(x) + 1, 2), "i")
        coords[labels[y, x]] = np.stack((x, y), 1)
        guides[code] = (labels, coords)
    return guides


def exposed_edge(mask, depth):
    """Occluding contours move with the visible, nearer patch.

    Do not move the scalp underneath the boundary when an ear or lock obscures
    it. Keep smooth, contiguous anatomical boundaries in the fit.
    """
    import cv2

    local_max = cv2.dilate(depth, np.ones((3, 3), "uint8"))
    return edge(mask) & (depth + 2.5 >= local_max)


def residuals(name, cam, projection, ids, actual, depth, guides, mapping):
    # Pixel-contour ICP, downweight outliers and balance small structures.
    for code, (labels, coords) in guides.items():
        boundary = exposed_edge(actual == code, depth)
        y, x = np.where(boundary)
        if not len(x):
            continue
        ix = slice(None, None, 3)
        x, y = x[ix], y[ix]
        delta = coords[labels[y, x]] - np.stack((x, y), 1)
        if code in (3, 4):
            # Symmetric contour correspondences prevent the ear collapsing into the hair.
            import cv2

            yy, xx = np.where(boundary)
            target = coords[1::3]
            _, reverse = cv2.distanceTransformWithLabels(
                (~boundary).astype("uint8"),
                cv2.DIST_L2,
                5,
                labelType=cv2.DIST_LABEL_PIXEL,
            )
            nearest = np.zeros((len(xx) + 1, 2), "i")
            nearest[reverse[yy, xx]] = np.stack((xx, yy), 1)
            source = nearest[reverse[target[:, 1], target[:, 0]]]
            gap = target - source
            yield (
                ids[source[:, 1], source[:, 0]],
                gap,
                2.7 / np.sqrt(1 + (np.linalg.norm(gap, axis=1) / 20) ** 2),
            )
        distance = np.linalg.norm(delta, axis=1)
        scale = 3.0 if code in (3, 4) else 1.2 if code == 2 else 1.0
        yield ids[y, x], delta, scale / np.sqrt(1 + (distance / 14) ** 2)
    for part, xy in cam.features.items():
        i = anchors(name, part, mapping)
        delta = np.array(xy) - projection[i, :2]
        # High resolution original images constrain the local feature planes.
        span = np.linalg.norm(np.ptp(xy, axis=0))
        strength = (22 if cam.origin != "inferred" else 12) * np.clip(104 / span, 0.75, 2.5)
        yield i, delta, strength / np.sqrt(1 + (np.linalg.norm(delta, axis=1) / 14) ** 2)


def step(model, values, pack, labels, guides):
    v = model.vertices(values)
    # Fit in millimetres with a stiffer prior around the ear root than the rim.
    stiffness = np.array(
        [
            1200
            if key.startswith(("section_", "rim_", "mandible_"))
            else 1350
            if "_point_" in key
            else 9200
            if key.startswith(("pinna", "ear", "helix", "lobule"))
            else 5500
            for key in model.names
        ]
    )
    normal = np.diag(stiffness / model.limit.astype(float) ** 2)
    # Neighbouring sections of the same anatomical structure should move
    # together. Limit alternating signs which produce a flared temple or rim.
    for prefix, count, penalty in (
        []
        if model.kind == "studio"
        else [("section", 8, 180), ("rim", 8, 360), ("mandible", 5, 120)]
    ):
        for side in ("r", "l"):
            for axis in range(3):
                indices = [model.names.index(f"{prefix}_{side}_{i}_{axis}") for i in range(count)]
                derivative = np.diff(np.eye(count), axis=0)
                normal[np.ix_(indices, indices)] += penalty * (derivative.T @ derivative)
    # Penalise relative displacement between nearby facial points. Coupling
    # the vermilion borders prevents an isolated lip or canthus from protruding.

    for indices in model.anchors.values():
        for axis in range(3):
            for i, vertex in enumerate(indices):
                for j in range(i):
                    separation = np.linalg.norm(model.base[vertex] - model.base[indices[j]])
                    if separation > 25:
                        continue
                    delta = model.weights[vertex] - model.weights[indices[j]]
                    delta = delta * (model.axes == axis)
                    normal += np.outer(delta, delta) * (14000 / max(10, separation) ** 2)
    rhs = -normal @ values
    for name, cam in pack.views.items():
        p, idx, actual, depth = model.capture(cam, v, labels[name].shape)
        directions = frame(cam.yaw, cam.pitch, cam.roll)[:2, model.axes] * cam.px_m / 1000
        data = list(residuals(name, cam, p, idx, actual, depth, guides[name], model.anchors))
        ids, errors, weight = [np.concatenate(group) for group in zip(*data, strict=True)]
        if cam.origin != "inferred":
            weight *= 2.15
        basis = model.weights[ids] * weight[:, None]
        for axis in [0, 1]:
            jacobian = basis * directions[axis]
            normal += jacobian.T @ jacobian
            rhs += jacobian.T @ (errors[:, axis] * weight)
    # Projected coordinate descent reassigns work to neighbouring controls
    # when a local deformation reaches its anatomical bound.
    normal += np.eye(len(values)) * 100
    inc = np.linalg.solve(normal, rhs)
    lower = np.maximum(-2.5, -model.limit - values)
    upper = np.minimum(2.5, model.limit - values)
    inc = np.clip(inc, lower, upper)
    residual = rhs - normal @ inc
    for _ in range(9):
        for i in range(len(values)):
            gap = np.clip(inc[i] + residual[i] / normal[i, i], lower[i], upper[i]) - inc[i]
            inc[i] += gap
            residual -= normal[:, i] * gap
    return np.clip(values + 0.74 * inc.clip(-2.5, 2.5), -model.limit, model.limit).astype("f")


def save_capture(out, name, ref, actual, depth, cam):
    Image.fromarray(actual).save(out / f"{name}-parts.png")
    dz = np.maximum(depth, -300)
    y, x = np.gradient(dz * cam.px_m / 1000)
    grey = np.clip(88 + 150 * (0.6 * y + 0.4 * x + 0.7) / np.sqrt(1 + y * y + x * x), 0, 255)
    grey[actual == 0] = 248
    Image.fromarray(grey.astype("uint8")).save(out / f"{name}-depth.png")
    color = np.uint8(
        [
            [244, 244, 244],
            [213, 192, 174],
            [70, 77, 94],
            [199, 122, 72],
            [199, 122, 72],
            [171, 162, 147],
            [86, 101, 102],
        ]
    )
    diff = color[actual]
    diff[(actual != ref) & (ref != 0)] = [234, 63, 63]
    diff[(actual != ref) & (actual != 0) & (ref == 0)] = [32, 156, 235]
    Image.fromarray(diff).save(out / f"{name}-residual.png")


def evaluate(out, model, v, pack, labels, pin):
    rows = {}
    for name, cam in pack.views.items():
        ref = labels[name]
        projection, _, actual, depth = model.capture(cam, v, ref.shape)
        save_capture(out, name, ref, actual, depth, cam)
        rows[name] = measure(name, cam, ref, actual, projection, model.anchors)
    report = dict(
        **prove(rows),
        views=rows,
        reference_lock=pin,
        template_sha256=model.module.template_digest(),
        template=model.kind,
        origins={k: c.origin for k, c in pack.views.items()},
        certified=False,
        visual_review="pending",
    )
    return report


def draft(out, model, values, pack, labels, pin):
    out.mkdir()
    params = dict(zip(model.names, values.tolist(), strict=True))
    (out / "parameters.json").write_text(json.dumps(params, indent=2))
    np.save(out / "vertices.npy", model.vertices(values))
    v = np.load(out / "vertices.npy", allow_pickle=False)
    report = evaluate(out, model, v, pack, labels, pin)
    report["mesh_sha256"] = sha256(out / "vertices.npy")
    (out / "shape.json").write_text(json.dumps(report, indent=2))
    return report


def solve(out, pack, labels, pin, start, iterations, kind="custom", *, contour_backend="cpu"):
    begin = time.monotonic()
    model = Model(kind)
    values = model.read_values(start) if start else np.zeros_like(model.limit)
    initial = draft(out / "initial", model, values, pack, labels, pin)
    history = []
    if not initial["shape_passed"]:
        guides = {k: targets(a) for k, a in labels.items()}
        from .head_contour import distances, refine

        start_contour = min(16, iterations - iterations // 2)
        if contour_backend == "opencv-metal":
            start_contour = min(start_contour, iterations - 1)
        for iteration in range(iterations):
            if iteration == start_contour:
                fields = {k: distances(a, backend=contour_backend) for k, a in labels.items()}
            if iteration < start_contour:
                changed = step(model, values, pack, labels, guides)
            else:
                changed = refine(model, values, pack, labels, fields)
            history.append(dict(zip(model.names, changed.tolist(), strict=True)))
            values = changed
    (out / "steps.json").write_text(json.dumps(history))
    fitted = draft(out / "fitted", model, values, pack, labels, pin)
    (out / "timing.json").write_text(json.dumps(dict(fit_and_checks_s=time.monotonic() - begin)))
    return model, values, fitted


def reopen(out, pack, labels, model, values, pin):
    from astrally.blender_bridge.runner import run_blender_script, verify_metal_traces
    from astrally.movie.project import read_json

    from .match import check_unique
    from .regions import LABELS, ORBIT

    dest = out / "reopened"
    dest.mkdir()
    groups_by_object = model.module.GROUPS
    groups = {
        k: [name for name, role in groups_by_object.items() if role == i]
        for i, k in enumerate(LABELS, 1)
    }
    cameras = {
        k: dict(
            width=labels[k].shape[1],
            height=labels[k].shape[0],
            yaw=v.yaw,
            pitch=v.pitch,
            roll=v.roll,
            cx=v.cx,
            cy=v.cy,
            px_m=v.px_m,
        )
        for k, v in pack.views.items()
    }
    job = dict(
        head="Head", objects=groups, cameras=cameras, geometry_only=True, template=model.kind
    )
    (dest / "job.json").write_text(json.dumps(job))
    scene = out / "portrait.blend"
    digest = sha256(scene)
    result = run_blender_script(
        Path(__file__).with_name("match_blender.py"),
        [str(dest)],
        blender_args=["--factory-startup", "--disable-autoexec", "--debug-cycles", str(scene)],
        render=True,
        cycles_device="metal",
        timeout=900,
    )
    log = dest / "blender.log"
    log.write_text(result.stdout + result.stderr)
    if not result.success:
        raise ValueError(log.read_text()[-1800:])
    verify_metal_traces(log, 2 * len(cameras) + len(ORBIT))
    audit = read_json(dest / "audit.json")
    v = np.load(dest / "reopened.npy", allow_pickle=False)
    if (
        audit["cameras"] != cameras
        or audit["objects"] != groups
        or read_json(dest / "job.json") != job
        or not np.allclose(v, model.vertices(values), rtol=0, atol=0.0001)
    ):
        raise ValueError("Template or camera drift on reopening")
    rows = {}
    seen = set()
    hashes = {}
    for name, cam in pack.views.items():
        with Image.open(dest / f"{name}-ids.png") as img:
            if img.mode != "RGBA" or img.size != labels[name].shape[::-1]:
                raise ValueError("Missing ID capture")
            raw = np.asarray(img)
            actual = ((raw[:, :, :3] >= 128) @ np.uint8([1, 2, 4])).astype("uint8")
            actual[raw[:, :, 3] < 128] = 0
            if actual.max() > 6:
                raise ValueError("Invalid ownership")
        hashes[f"{name}-ids.png"] = sha256(dest / f"{name}-ids.png")
        projection = project(v, cam)
        rows[name] = measure(name, cam, labels[name], actual, projection, model.anchors)
        _, depth = model.render(projection, actual.shape)
        save_capture(dest, name, labels[name], actual, depth, cam)
    for name in [*cameras, *(f"orbit-{i:02}" for i in range(len(ORBIT)))]:
        file = dest / f"{name}.png"
        with Image.open(file) as image:
            if image.mode != "RGBA" or not image.getbbox():
                raise ValueError("Missing clay capture")
            check_unique(image.convert("RGBa"), seen)
        hashes[file.name] = sha256(file)
    report = dict(
        **prove(rows),
        views=rows,
        reference_lock=pin,
        template_sha256=model.module.template_digest(),
        template=model.kind,
        origins={k: c.origin for k, c in pack.views.items()},
        source_sha256=digest,
        captures=hashes,
        certified=False,
        visual_review="pending",
    )
    if sha256(scene) != digest or any(sha256(dest / k) != h for k, h in hashes.items()):
        raise ValueError("Head changed during inspection")
    (dest / "shape.json").write_text(json.dumps(report, indent=2))
    return report


def fit(
    path, pin, out, start=None, iterations=10, kind="studio", prior=None, *, contour_device="auto"
):
    import asyncio

    from astrally import creation, creation_mcp
    from astrally.blender_bridge.runner import run_blender_script

    from .workflow import preflight

    if not 1 <= iterations <= 100:
        raise ValueError("Use 1 to 100 solver iterations per revision")
    path = path.resolve(strict=True)
    pack, labels = load_pack(path, pin)
    live = preflight(path.parent, pack.humanoit)
    if not (
        live["connected"]
        and live["preflight"]["result"]["ok"]
        and live["fit_proof"]["result"]["ok"]
    ):
        raise ValueError("Failed live face preflight")
    contour_backend = opencv_accel.contour_backend(contour_device)
    out = out.resolve()
    out.mkdir(parents=True)
    (out / "preflight.json").write_text(json.dumps(live, indent=2))
    recipe = creation.Creation.model_validate(
        dict(
            version="astrally.creation/1",
            master="model.blend",
            parts=dict(
                head=dict(kind="face", authoring="humanoit", objects=["Head"]),
                hair=dict(kind="hair", objects=["Bob"]),
                **(
                    {} if kind == "studio" else dict(collar=dict(kind="cloth", objects=["Sweater"]))
                ),
            ),
        )
    )
    (out / "parts.json").write_text(recipe.model_dump_json(indent=2, exclude_none=True))
    plan = creation.plan(recipe)
    plan["mcp"] = dict(astrally=asyncio.run(creation_mcp.check_recipe(recipe, plan)))
    (out / "plan.json").write_text(json.dumps(plan, indent=2))
    diagnosis = conflicts(pack, studio_head.ANCHORS if kind == "studio" else head_template.ANCHORS)
    (out / "diagnosis.json").write_text(json.dumps(diagnosis, indent=2))
    from astrally.movie.project import read_json

    from .head_guard import boundary, guard_prior

    if prior is not None:
        from .head_primary import optimize, schedule

        if kind != "studio" or start is not None:
            raise ValueError("Master refit requires a Studio prior instead of --start")
        prior = prior.resolve(strict=True)
        model = Model(kind)
        initial, before = guard_prior(prior, pin, pack, model, labels)
        (out / "prior.json").write_text(json.dumps(before, indent=2))
        from .head_guard import require_detail

        require_detail(before)
        values = model.read_values(prior / "fitted/parameters.json")
        if (prior / "lattice.npz").exists():
            restore_fit(prior, model, values)
            # Store the replay chain, not a loose replacement vertex array.
            import shutil

            parent = read_json(prior / "report.json")
            for i, digest in enumerate([*parent.get("parents", []), parent["lattice_sha256"]]):
                src = prior / (
                    f"parent-{i}.npz" if i < len(parent.get("parents", [])) else "lattice.npz"
                )
                if sha256(src) != digest:
                    raise ValueError("Changed parent lattice")
                shutil.copyfile(src, out / f"parent-{i}.npz")
        v = model.vertices(values)
        if not np.allclose(
            v, np.load(prior / "reopened/reopened.npy", allow_pickle=False), atol=0.0001, rtol=0
        ):
            raise ValueError("Prior controls do not reproduce the saved head")
        draft(out / "initial", model, values, pack, labels, pin)
        begin = time.monotonic()
        corrected = optimize(
            model, v, pack, labels, schedule(iterations), [], out, contour_backend=contour_backend
        )
        model.corrected = (values.copy(), corrected)
        trial = draft(out / "fitted", model, values, pack, labels, pin)
        (out / "timing.json").write_text(
            json.dumps(dict(fit_and_checks_s=time.monotonic() - begin))
        )
    else:
        model, values, trial = solve(
            out, pack, labels, pin, start, iterations, kind, contour_backend=contour_backend
        )
        initial = read_json(out / "initial/shape.json")
    result = run_blender_script(
        Path(__file__).with_name("head_blender.py"),
        [str(out)],
        blender_args=["--factory-startup", "--disable-autoexec"],
    )
    (out / "build.log").write_text(result.stdout + result.stderr)
    if not result.success:
        raise ValueError((result.stdout + result.stderr)[-1400:])
    # An eight-camera clay fit is the diagnostic used to obtain the reviewed model.
    # It must never attest that the character or the artwork is approved.
    source_pin = sha256(out / "model.blend")

    def check_clay():
        if load_pack(path, pin)[0] != pack or sha256(out / "model.blend") != source_pin:
            raise ValueError("Changed head-fit inputs")
        return dict(art_guard=dict(
            status="head_fit_only", art_approved=False, references_sha256=pin,
            model_sha256=source_pin,
        ))

    stage = creation._assemble_checked(
        recipe, out, out / "portrait.blend", None, 600, require_mcp=True, check_art=check_clay
    )
    (out / "stage.json").write_text(json.dumps(stage, indent=2))
    saved = reopen(out, pack, labels, model, values, pin)
    if stage["sha256"] != saved["source_sha256"] or load_pack(path, pin)[0] != pack:
        raise ValueError("Changed stage or reference")
    guard = boundary(out, pack, labels, pin, model, trial, saved, diagnosis, initial)
    if sha256(out / "portrait.blend") != stage["sha256"] or load_pack(path, pin)[0] != pack:
        raise ValueError("Changed inputs after layer verification")
    passed = not (set(guard["blockers"]) - {"review"})
    summary = dict(
        contour_backend=contour_backend,
        shape_passed=passed,
        texture_blocked=not guard["texture_allowed"],
        primary_passed=guard["primary_passed"],
        supplemental_passed=guard["supplemental_passed"],
        blockers=guard["blockers"],
        guard_sha256=sha256(out / "guard.json"),
        lattice_sha256=sha256(out / "lattice.npz") if prior else None,
        parents=[
            sha256(out / f"parent-{i}.npz") for i in range(len(list(out.glob("parent-*.npz"))))
        ],
        next_action=guard["next_action"],
        incompatible_tracks=len(diagnosis["conflicts"]),
        source_sha256=stage["sha256"],
        reference_lock=pin,
        below_target=sorted(set(trial["below_target"] + saved["below_target"])),
        proof=saved["lispect"]["status"],
        parameters_sha256=sha256(out / "fitted/parameters.json"),
        template_sha256=model.module.template_digest(),
        template=model.kind,
        visual_review="pending",
        certified=False,
    )
    (out / "report.json").write_text(json.dumps(summary, indent=2))
    from .head_review import review

    review(out, pack, path.parent)
    if passed:
        from astrally.production.visual import head_request

        challenge = head_request(out, stage["sha256"], pin)
        (out / "review-request.json").write_text(json.dumps(challenge, indent=2))
        summary["review_id"] = challenge["review_id"]
    return summary


def before_texture(fit_dir, lock, pin, out):
    """Recompute both geometry passes. Never use a caller-provided pass flag."""
    from astrally.movie.project import read_json

    from .workflow import preflight

    if fit_dir is None and lock is None and pin is None:
        return None
    if not (fit_dir and lock and pin):
        raise ValueError("Provide --head-fit, --head-lock and --head-pin together")
    fit_dir = fit_dir.resolve(strict=True)
    lock = lock.resolve(strict=True)
    pack, labels = load_pack(lock, pin)
    report = read_json(fit_dir / "report.json")
    if (
        report.get("shape_passed") is not True
        or set(report.get("blockers", ["missing"])) - {"review"}
        or report.get("reference_lock") != pin
        or sha256(fit_dir / "portrait.blend") != report.get("source_sha256")
        or conflicts(pack)["conflicts"]
    ):
        raise ValueError("Head geometry blocked before texture")
    from astrally.production.visual import approved_head

    review = approved_head(fit_dir, report["source_sha256"], pin)
    if sha256(fit_dir / "guard.json") != report.get("guard_sha256"):
        raise ValueError("Changed workflow guard")
    live = preflight(lock.parent, pack.humanoit)
    if not (
        live["connected"]
        and live["preflight"]["result"]["ok"]
        and live["fit_proof"]["result"]["ok"]
    ):
        raise ValueError("Failed face preflight")
    out.mkdir()
    (out / "preflight.json").write_text(json.dumps(live, indent=2))
    model = Model(report.get("template", "custom"))
    if sha256(fit_dir / "fitted/parameters.json") != report.get(
        "parameters_sha256"
    ) or model.module.template_digest() != report.get("template_sha256"):
        raise ValueError("Changed template or controls")
    values = model.read_values(fit_dir / "fitted/parameters.json")
    if report.get("lattice_sha256"):
        restore_fit(fit_dir, model, values)
    if not draft(out / "check", model, values, pack, labels, pin)["shape_passed"]:
        raise ValueError("Head geometry failed remeasurement")
    # Reopen the exact source in an isolated workspace.
    import shutil

    shutil.copyfile(fit_dir / "portrait.blend", out / "portrait.blend")
    saved = reopen(out, pack, labels, model, values, pin)
    if (
        not saved["shape_passed"]
        or saved["source_sha256"] != report["source_sha256"]
        or load_pack(lock, pin)[0] != pack
    ):
        raise ValueError("Reopened geometry failed before texture")
    from .head_guard import boundary

    checked = boundary(
        out,
        pack,
        labels,
        pin,
        model,
        read_json(out / "check/shape.json"),
        saved,
        conflicts(pack, model.anchors),
        read_json(fit_dir / "initial/shape.json"),
        review,
    )
    if (
        sha256(fit_dir / "portrait.blend") != saved["source_sha256"]
        or approved_head(fit_dir, saved["source_sha256"], pin) != review
    ):
        raise ValueError("Changed scene or review during texture preflight")
    if not checked["texture_allowed"]:
        raise ValueError("Lispect workflow blocked texture")
    points = out / "reopened/reopened.npy"
    return dict(reference_lock=pin, points=str(points.resolve()), sha256=sha256(points))


def restore_fit(folder, model, values):
    from astrally.movie.project import read_json

    from .head_primary import replay

    rep = read_json(folder / "report.json")
    if sha256(folder / "lattice.npz") != rep["lattice_sha256"]:
        raise ValueError("Changed lattice")
    v = model.vertices(values)
    for i, digest in enumerate(rep.get("parents", [])):
        path = folder / f"parent-{i}.npz"
        if sha256(path) != digest:
            raise ValueError("Changed parent lattice")
        v = replay(v, model.owner, path)
    v = replay(v, model.owner, folder / "lattice.npz")
    model.corrected = (values.copy(), v)
