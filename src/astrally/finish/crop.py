"""Subpixel cel extraction with linear-light filtering and straight sRGB output."""

from pathlib import Path

import numpy as np

from astrally.movie.project import read_json, sha256

from . import crop_native
from .storage import new_take, write


def linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def srgb(c):
    x = c.clip(0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def _image(path, mask=False):
    import cv2 as cv

    image = cv.imread(str(path), cv.IMREAD_UNCHANGED)
    if image is None or image.dtype not in (np.uint8, np.uint16):
        raise ValueError(f"Expected an 8/16-bit image at {path}")
    if mask:
        if image.ndim != 2:
            raise ValueError("Use a single-channel coverage matte")
    elif image.ndim != 3 or image.shape[2] not in (3, 4):
        raise ValueError("Use an RGB or RGBA image")
    return image.astype("f") / np.iinfo(image.dtype).max


def _write(path, image):
    import cv2 as cv

    values = np.rint(image.clip(0, 1) * 65535).astype(np.uint16)
    if not cv.imwrite(str(path), values) or not np.array_equal(values, cv.imread(str(path), -1)):
        raise OSError(f"Could not verify {path}")


def refine_paths(color, paths, segments):
    """Fit selected spans once on the source. Lock the result across exposures."""
    import cv2 as cv

    result = [np.array(q, dtype=np.float64, copy=True) for q in paths]
    if not segments:
        return result
    if any(
        q.ndim != 2 or q.shape[1] != 2 or len(q) < 3 or not np.isfinite(q).all() for q in result
    ):
        raise ValueError("Invalid contour")
    # Mean of the three channels avoids assuming an RGB vs BGR channel order.
    intensity = cv.GaussianBlur(color.astype("f").mean(axis=2), (0, 0), 0.7)
    for segment in segments:
        index = segment.get("path", 0)
        start, stop = segment["first"], segment["last"]
        radius = segment.get("radius", 6)
        direction = segment.get("edge", "either")
        if (
            not all(type(v) is int for v in (index, start, stop, radius))
            or not 0 <= index < len(paths)
            or not 0 <= start < stop < len(paths[index])
            or not 1 <= radius <= 32
            or direction not in ("falling", "rising", "either")
        ):
            raise ValueError("Invalid contour refinement range, direction or radius")
        path = result[index]
        # A positive distance is to the right of the path in Cartesian coordinates.
        # In a clockwise image path this points outwards.
        tangent = (np.roll(path, -1, axis=0) - np.roll(path, 1, axis=0))[start : stop + 1]
        norm = np.linalg.norm(tangent, axis=1, keepdims=True)
        if np.any(norm < 1e-6):
            raise ValueError("Degenerate path tangent")
        normal = np.column_stack((tangent[:, 1], -tangent[:, 0])) / norm
        points = path[start : stop + 1]
        distance = np.arange(-radius * 4, radius * 4 + 1) / 4
        xy = points[:, None, :] + normal[:, None, :] * distance[None, :, None]

        def sample(offset, xy=xy, normal=normal):
            return cv.remap(
                intensity,
                (xy + normal[:, None, :] * offset).astype("f"),
                None,
                cv.INTER_LINEAR,
                borderMode=cv.BORDER_REPLICATE,
            )

        contrast = sample(-1.1) - sample(1.1)
        if direction == "either":
            contrast = np.abs(contrast)
        if direction == "rising":
            contrast = -contrast
        cost = 0.055 * (distance / radius) ** 2 - contrast.clip(0, 1)
        # Continuity penalizes jumping to the next mesh wire or eyelash.
        step = np.linalg.norm(np.diff(points, axis=0), axis=1).clip(0.5, 6)
        transition = 0.15 * (distance[:, None] - distance[None, :]) ** 2
        back = np.zeros(cost.shape, np.int32)
        for i, space in enumerate(step, 1):
            scores = cost[i - 1, :, None] + transition / space
            back[i] = scores.argmin(axis=0)
            cost[i] += scores.min(axis=0)
        choices = np.empty(len(cost), np.int32)
        choices[-1] = cost[-1].argmin()
        for i in range(len(cost) - 2, -1, -1):
            choices[i] = back[i + 1, choices[i + 1]]
        sigma = float(segment.get("smooth", 0.9))
        if not 0.1 <= sigma <= 12:
            raise ValueError("Expected contour smoothing between 0.1 and 12 samples")
        # Filter offsets, not positions, and taper the ends to the pinned path.
        # Averaging local normals avoids folding inside a concave corner.
        vec = cv.GaussianBlur(normal * distance[choices, None], (1, 0), sigma)
        t = np.arange(len(points))
        gain = np.minimum(t, t[::-1]).clip(0, 5) / 5
        points += vec * (gain**2 * (3 - 2 * gain))[:, None]
    return result


def coverage(size, contours, matrix, samples=8):
    """Even-odd paths, source pixel centres at integer coordinates. Sample at destination."""
    w, h = size
    if samples not in (1, 2, 4, 8, 16) or not contours:
        raise ValueError("Expected contours and 1, 2, 4, 8 or 16 samples per axis")
    # Integrate horizontal spans exactly and supersample only vertically.
    # Evaluate the path at its final scale, so a close-up never magnifies
    # a low resolution alpha channel or a staircase in a previous crop.
    rows, crossings = [], []
    for contour in contours:
        q = np.array(contour, dtype=float)
        if q.ndim != 2 or q.shape[1] != 2 or len(q) < 3 or not np.isfinite(q).all():
            raise ValueError("Invalid closed path")
        p = q @ matrix[:, :2].T + matrix[:, 2] + 0.5
        if not np.isfinite(p).all() or abs(p).max() > 1e8:
            raise ValueError("Contour outside raster range")
        for (x0, y0), (x1, y1) in zip(p, np.roll(p, -1, axis=0), strict=True):
            top, bottom = sorted((y0, y1))
            lo = max(0, int(np.ceil(top * samples - 0.5)))
            hi = min(h * samples, int(np.ceil(bottom * samples - 0.5)))
            if lo >= hi:
                continue
            k = np.arange(lo, hi)
            rows.append(k)
            crossings.append(x0 + ((k + 0.5) / samples - y0) * ((x1 - x0) / (y1 - y0)))
    if not rows:
        return np.zeros((h, w), "f")
    y, x = np.concatenate(rows), np.concatenate(crossings).clip(0, w)
    order = np.lexsort((x, y))
    x, y = x[order], y[order]
    if len(y) % 2 or (y[::2] != y[1::2]).any():
        raise ValueError("Unpaired contour intersections")
    return crop_native.spans(size, samples, x, y)


def _extend(color, matte, inset):
    # Replace already mixed edge colors with the nearest clean sample. Do not
    # shrink the silhouette. Padding is for the reconstruction filter only.
    import cv2 as cv

    core = (matte > 0.995).astype(np.uint8)
    if inset:
        core = cv.erode(core, cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * inset + 1,) * 2))
    if not np.any(core):
        raise ValueError("No opaque interior for color extension")
    _, labels = cv.distanceTransformWithLabels(
        1 - core, cv.DIST_L2, 5, labelType=cv.DIST_LABEL_PIXEL
    )
    table = np.empty((int(labels.max()) + 1, 3), "f")
    table[labels[core != 0]] = color[core != 0]
    return table[labels]


def _sample(data, matrix, size):
    import cv2 as cv

    # Area prefilter when reducing more than 2:1. Preserve the pixel-centre convention.
    h, w = data.shape[:2]
    reduction = max(1, int(1 / np.linalg.svd(matrix[:, :2], compute_uv=False).max()))
    if reduction > 1:
        dims = (max(1, w // reduction), max(1, h // reduction))
        data = cv.resize(data, dims, interpolation=cv.INTER_AREA)
        factor = np.array([w, h]) / dims
        matrix = matrix.copy()
        matrix[:, 2] += matrix[:, :2] @ ((factor - 1) * 0.5)
        matrix[:, :2] *= factor

    return crop_native.resample(data, matrix, size)


def extract(color, matrix, size, *, contours=None, alpha=None, inset=0, samples=8, softness=0):
    """Return associated linear RGB and coverage. Channel order is preserved."""
    import cv2 as cv

    matrix = np.asarray(matrix, dtype=float)
    if (
        matrix.shape != (2, 3)
        or not np.isfinite(matrix).all()
        or abs(np.linalg.det(matrix[:, :2])) < 1e-10
    ):
        raise ValueError("Expected an invertible 2x3 affine transform")
    if (
        len(size) != 2
        or not all(0 < k <= 16384 for k in size)
        or not 0 <= inset <= 8
        or not 0 <= softness <= 8
    ):
        raise ValueError("Invalid output dimensions, inset or edge softness")
    h, w = color.shape[:2]
    if color.shape != (h, w, 3) or not np.isfinite(color).all():
        raise ValueError("Expected finite three-channel color")
    rgb = linear(np.clip(color.astype("f"), 0, 1))
    if contours is not None:
        if alpha is not None:
            raise ValueError("Specify either a matte or contours")
        source = coverage((w, h), contours, np.eye(2, 3), samples)
        mask = coverage(size, contours, matrix, samples)
        padded = _extend(rgb, source, inset)
        premul = _sample(padded, matrix, size) * mask[..., None]
    else:
        if alpha is None:
            alpha = np.ones((h, w), "f")
        if (
            alpha.shape != (h, w)
            or not np.isfinite(alpha).all()
            or alpha.min() < 0
            or alpha.max() > 1
        ):
            raise ValueError("Invalid source matte or dimensions")
        if inset:
            rgb = _extend(rgb, alpha, inset)
        data = np.dstack((rgb * alpha[..., None], alpha)).astype("f")
        layer = _sample(data, matrix, size)
        mask = layer[:, :, 3].clip(0, 1)
        premul = np.clip(layer[:, :, :3], 0, mask[..., None])
        bounds = [[[-0.5, -0.5], [w - 0.5, -0.5], [w - 0.5, h - 0.5], [-0.5, h - 0.5]]]
        support = coverage(size, bounds, matrix, samples)
        mask *= support
        premul *= support[..., None]
    if softness:
        # Filter both channels together. Blurring straight RGB leaks plate colors.
        premul = cv.GaussianBlur(premul, (0, 0), softness)
        mask = cv.GaussianBlur(mask, (0, 0), softness)
    return premul, mask


def clean_plate(plate, old_mask, *, guard=3, clean=None):
    """Clear the entire previous footprint before placing a new contour."""
    import cv2 as cv

    if old_mask.shape != plate.shape[:2] or not 0 <= guard <= 64:
        raise ValueError("Invalid removal mask dimensions or guard")
    support = (old_mask > 0).astype("u1")
    if guard:
        support = cv.dilate(
            support, cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * guard + 1,) * 2)
        )
    if clean is None:
        if support.all():
            raise ValueError("Need a clean plate for full-frame removal")
        # Extrapolation is an estimate. Never feed this repair into the next frame.
        clean = np.stack(
            [cv.inpaint(ch, support, 3, cv.INPAINT_NS) for ch in cv.split(plate.astype("f"))],
            axis=-1,
        )
    if clean.shape != plate.shape:
        raise ValueError("Plate and clean background must match")
    # Feather only *outside* the erase guard so the old object cannot shine through.
    fade = cv.GaussianBlur(support.astype("f"), (5, 5), 0.92)
    weight = np.maximum(support, fade)
    return np.where(weight[:, :, None] > 0, plate + (clean - plate) * weight[:, :, None], plate)


def over(premul, alpha, plate):
    if plate.shape != premul.shape or plate.shape[:2] != alpha.shape:
        raise ValueError("Output plate does not match destination")
    return np.where(
        alpha[..., None] > 0, srgb(crop_native.composite(premul, alpha, linear(plate))), plate
    )


def options(parser):
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument("--mask", type=Path, help="Source-space grayscale coverage PNG")
    shape.add_argument(
        "--contour", type=Path, help="JSON with closed paths in source pixel centres"
    )
    layout = parser.add_mutually_exclusive_group()
    layout.add_argument("--rect", type=float, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"))
    layout.add_argument(
        "--transform", type=float, nargs=6, help="Row-major source to output affine"
    )
    layout.add_argument("--world", type=Path, help="World take with protected cel registration")
    parser.add_argument("--cel", help="Name of registered cel in the world recipe")
    parser.add_argument("--frame", type=int, help="Absolute display frame of the world take")
    parser.add_argument("--size", type=int, nargs=2, metavar=("W", "H"))
    parser.add_argument("--samples", type=int, choices=[1, 2, 4, 8, 16], default=8)
    parser.add_argument("--inset", type=int, default=0, help="Clean foreground color inset (px)")
    parser.add_argument("--softness", type=float, default=0, help="Destination optical sigma (px)")
    parser.add_argument("--plate", type=Path, help="Destination RGB image")
    parser.add_argument("--remove-mask", type=Path, help="Previous silhouette on plate")
    parser.add_argument("--clean", type=Path, help="Registered clean RGB background")
    parser.add_argument(
        "--guard", type=int, default=3, help="Extra pixels around previous silhouette"
    )


def run(args):
    paths = [args.source, args.mask, args.contour, args.plate, args.remove_mask, args.clean]
    pins = {str(p): sha256(p) for p in paths if p}
    if args.world:
        if args.size or not args.cel or args.frame is None:
            raise ValueError("Use --world with --cel and --frame. The world sets the size")
        world_path = args.world / "report.json"
        pins[str(world_path)] = sha256(world_path)
    elif args.cel is not None or args.frame is not None:
        raise ValueError("--cel and --frame require a world take")
    image = _image(args.source)
    h, w = image.shape[:2]
    matte = image[:, :, 3] if image.shape[2] == 4 else None
    if matte is not None and (args.mask or args.contour):
        if np.any(matte != 1):
            raise ValueError("Use existing transparency or an external mask")
        matte = None
    if args.mask:
        matte = _image(args.mask, True)
    paths = None
    if args.contour:
        recipe = read_json(args.contour)
        paths = refine_paths(image[:, :, :3], recipe["paths"], recipe.get("refine", []))
    x, y, rw, rh = args.rect or (0, 0, w, h)
    if not (0 <= x < x + rw <= w and 0 <= y < y + rh <= h):
        raise ValueError("Crop rectangle outside source")
    size = tuple(args.size or (round(rw), round(rh)))
    sx, sy = size[0] / rw, size[1] / rh
    matrix = np.array([[sx, 0, (0.5 - x) * sx - 0.5], [0, sy, (0.5 - y) * sy - 0.5]])
    if args.world:
        from astrally.direct.part_motion import registered_cel

        matte_hash = pins[str(args.contour or args.mask)] if args.contour or args.mask else None
        size, matrix = registered_cel(
            world_path, args.cel, args.frame, pins[str(args.source)], matte_hash
        )
        if paths is None and (matte is None or not np.any(matte == 0)):
            raise ValueError(
                "Separate the protected cel from the plate with alpha or a pinned matte"
            )
    elif args.transform:
        matrix = np.array(args.transform).reshape(2, 3)
    if args.transform and matte is None and paths is None:
        paths = [[[-0.5, -0.5], [w - 0.5, -0.5], [w - 0.5, h - 0.5], [-0.5, h - 0.5]]]
    if (args.remove_mask and not args.plate) or (args.clean and not args.remove_mask):
        raise ValueError("Use --remove-mask with --plate, and --clean with --remove-mask")
    # A rectangular selection from a packed atlas must not borrow taps
    # from the neighbouring cel, even when magnified.
    local = matrix.copy()
    if args.rect and paths is None and all(float(k).is_integer() for k in (x, y, rw, rh)):
        ix, iy, iw, ih = map(int, (x, y, rw, rh))
        image = image[iy : iy + ih, ix : ix + iw]
        if matte is not None:
            if matte.shape != (h, w):
                raise ValueError("Expected a full source matte")
            matte = matte[iy : iy + ih, ix : ix + iw]
        local[:, 2] += local[:, :2] @ [ix, iy]
    with new_take(args.out) as root:
        premul, alpha = extract(
            image[:, :, :3],
            local,
            size,
            contours=paths,
            alpha=matte,
            inset=args.inset,
            samples=args.samples,
            softness=args.softness,
        )
        if not np.any(alpha):
            raise ValueError("Empty crop")
        straight = np.divide(
            premul, alpha[..., None], out=np.zeros_like(premul), where=alpha[..., None] > 0
        )
        _write(root / "crop.png", np.dstack((srgb(straight), alpha)))
        _write(root / "alpha.png", alpha)
        if paths is not None:
            write(root / "contour.json", {"paths": [np.asarray(q).tolist() for q in paths]})
        if args.plate:
            plate = _image(args.plate)
            if args.remove_mask:
                clean = _image(args.clean) if args.clean else None
                plate = clean_plate(
                    plate, _image(args.remove_mask, True), guard=args.guard, clean=clean
                )
                _write(root / "background.png", plate)
            _write(root / "composite.png", over(premul, alpha, plate))
        if any(sha256(Path(name)) != d for name, d in pins.items()):
            raise ValueError("Input changed during extraction")
        report = dict(
            version="astrally.crop/1",
            **(
                dict(cel=args.cel, frame=args.frame, artwork_review="pending") if args.world else {}
            ),
            backend=crop_native.backend(),
            inputs=pins,
            size=size,
            source_to_output=matrix.tolist(),
            samples=args.samples,
            inset=args.inset,
            softness=args.softness,
            guard=args.guard,
            estimated_background=bool(args.remove_mask and not args.clean),
            outputs={p.name: sha256(p) for p in root.glob("*.png")},
        )
        write(root / "report.json", report)
    return report
