"""Image-space evidence for reflective regions and shadows of the removed subject."""

import numpy as np


def _rim(rgba, box):
    """Search for a coherent outer contour even when its interior has multiple labels."""
    x0, y0, x1, y1 = box
    size = max(x1 - x0, y1 - y0)
    h, w = rgba.shape[:2]
    # A fragmented patch may only cover the top or bottom of the reflector.
    cx, cy, r = np.meshgrid(
        np.linspace(x0 + size / 2, x1 - size / 2, 7) if x1 - x0 < size else [(x0 + x1) / 2],
        np.linspace(y0 + size / 2, y1 - size / 2, 7) if y1 - y0 < size else [(y0 + y1) / 2],
        size * np.array([0.49, 0.50, 0.51, 0.52, 0.54]),
    )
    cx, cy, r = [v.reshape(-1, 1) for v in (cx, cy, r)]
    angle = np.arange(96) * (2 * np.pi / 96)
    dx, dy = np.cos(angle), np.sin(angle)

    def sample(radius):
        x = np.clip((cx + dx * radius).astype(int), 0, w - 1)
        y = np.clip((cy + dy * radius).astype(int), 0, h - 1)
        return rgba[y, x, :3].astype(np.int16)

    step = np.clip(r * 0.045, 1.5, 4)
    contrast = np.abs(sample(r - step) - sample(r + step)).max(2)
    scores = (contrast >= 24).sum(1)
    best = int(np.argmax(scores))
    return cx[best, 0], cy[best, 0], r[best, 0], int(scores[best]) * 1000 // 96


def reflectors(rgba, ids, owners, authored, residual, lib, leaf):
    """Return a separate optical ownership map. Never rewrite the observed segmentation."""
    h, w = ids.shape
    effective = ids.copy()
    codes = np.zeros_like(ids)
    counts = np.bincount(ids.ravel(), minlength=256)
    protected = {owners[name] for name in authored if name in owners}
    groups = {}
    for owner in np.argsort(-counts):
        i = int(owner)
        if not i or i == residual or counts[i] < 24 or counts[i] > ids.size * 0.4:
            continue
        mask = ids == i
        x, y = np.flatnonzero(mask.any(0)), np.flatnonzero(mask.any(1))
        width, height = int(x[-1] - x[0] + 1), int(y[-1] - y[0] + 1)
        if min(width, height) < max(7, max(width, height) * 0.45):
            continue
        cx, cy, r, rim = _rim(rgba, (x[0], y[0], x[-1] + 1, y[-1] + 1))
        if cx - r < 0 or cy - r < 0 or cx + r > w or cy + r > h:
            continue
        x0, y0 = int(cx - r), int(cy - r)
        yy, xx = np.ogrid[y0 : min(h, int(cy + r + 1)), x0 : min(w, int(cx + r + 1))]
        disk = (xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= r * r
        sy, sx = np.nonzero(disk)
        sy += y0
        sx += x0
        pixels = rgba[sy, sx]
        labels = ids[sy, sx]
        within = np.bincount(labels, minlength=256)
        locked = any(within[k] for k in protected if k != i) or codes[sy, sx].any()
        light = pixels[:, :3].astype(np.int32) @ [54, 183, 19] >> 8
        glints = (light >= 218) & (pixels[:, :3].min(1) >= 180)
        if not leaf(
            "reflective_shell",
            rim,
            glints.sum() * 1000 // len(light),
            light.max() - np.percentile(light, 20),
            within[i] * 1000 // counts[i],
            within[i] * 1000 // len(light),
            np.all(pixels[:, 3] == 255),
            locked,
        ):
            continue
        # Retain partial, unrelated neighbours at the fitted boundary.
        margin = np.bincount(
            ids[yy, xx][(xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= (r + 1.5) ** 2].ravel(),
            minlength=256,
        )
        member = (margin * 100 >= counts * 90) & (within > 0)
        # Permit antialiasing around a curved edge, never join another island.
        for k in np.flatnonzero(member & (within < counts)):
            if k == residual or k in protected:
                continue
            yy, xx = np.nonzero(ids == k)
            if np.any((xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 > (r + max(3, r * 0.08)) ** 2):
                member[k] = False
        member[i] = True
        if residual:
            member[residual] = within[i] * 100 < len(labels) * 93
        use = member[ids]
        use[ids == residual] = False
        use[sy, sx] = member[labels]
        sy, sx = np.nonzero(use)
        pixels = rgba[sy, sx]
        base = np.median(pixels[:, :3], axis=0).astype(np.uint8)
        kind = np.empty(len(pixels), np.uint8)
        if lib.reflection_codes(
            len(pixels), pixels.ctypes.data, base.ctypes.data, kind.ctypes.data
        ):
            raise RuntimeError("Lispect reflection classification failed")
        if within[i] * 100 >= len(labels) * 93:
            kind[kind == 3] = 1
        effective[sy, sx] = i
        codes[sy, sx] = kind
        groups[i] = dict(
            rim_per_mille=rim,
            pixels=len(pixels),
            glints=int((kind == 2).sum()),
            reflected=int((kind == 3).sum()),
            fragments=[
                int(k) for k in np.flatnonzero(member & (within > 0)) if k not in (i, residual)
            ],
        )
    enclosed_glints(rgba, ids, protected, residual, effective, codes, groups, leaf)
    return effective, codes, groups


def enclosed_glints(rgba, ids, protected, residual, effective, codes, groups, leaf):
    """A glint on a non-circular face needs a closed rim and a darker host."""
    candidates = np.unique(ids[(rgba[..., :3].min(axis=2) >= 200) & (rgba[..., 3] == 255)])
    counts = np.bincount(ids.ravel(), minlength=256)
    for label in candidates:
        i = int(label)
        if i in (0, residual) or counts[i] < 3 or counts[i] > ids.size // 20 or i in groups:
            continue
        y, x = np.nonzero(ids == i)
        if (
            (effective[y, x] != i).any()
            or not x.min()
            or not y.min()
            or x.max() + 1 == ids.shape[1]
            or y.max() + 1 == ids.shape[0]
        ):
            continue
        ring = np.concatenate(
            [ids[y + dy, x + dx] for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))]
        )
        rim = np.bincount(ring[ring != i], minlength=256)
        k = int(rim.argmax())
        if k in (0, residual) or (effective[ids == k] != k).any():
            continue
        if counts[k] > ids.size * 0.65 or np.any(rgba[y, x, 3] != 255):
            continue
        pixels = rgba[y, x, :3]
        contrast = int(pixels.mean() - rgba[ids == k, :3].mean())
        if not leaf(
            "enclosed_glint",
            rim[k] * 1000 // rim.sum(),
            counts[i] * 1000 // counts[k],
            (pixels.min(axis=1) >= 200).sum() * 1000 // len(x),
            contrast,
            i in protected,
        ):
            continue
        effective[y, x] = k
        codes[y, x] = 2
        group = groups.setdefault(
            k,
            dict(
                pixels=int(counts[k]),
                glints=0,
                reflected=0,
                fragments=[],
                rim_per_mille=int(rim[k] * 1000 // rim.sum()),
            ),
        )
        group["pixels"] += len(y)
        group["glints"] += len(y)
        group["fragments"].append(i)


def remove_shadow(rgba, ids, fields, focus, rows, lib, leaf):
    """Estimate local incident colour on the receiving plane, outside the contact patch."""
    h, w = ids.shape
    x0, y0, x1, foot = rows[focus]["box"]
    width, height = x1 - x0, foot - y0
    size = min(width, height)
    weight = np.zeros_like(ids, dtype=np.uint16)
    result = rgba.copy()
    if size < 8 or foot + size // 6 >= h:
        return result, weight, None
    center = (x0 + x1) // 2
    left, right = max(0, center - size), min(w, center + size)
    bottom = min(h, foot + max(3, size // 4))
    # Sample across the full footprint, beyond the usual contact shadow.
    strip = np.s_[foot + size // 6 : bottom, left:right]
    reference_ids = ids[strip]
    receiver = int(np.bincount(reference_ids.ravel()).argmax())
    if (
        receiver == focus
        or receiver not in rows
        or rows[receiver]["role"] not in {"support", "ground", "backdrop", "panel"}
    ):
        return result, weight, None
    lit = (reference_ids == receiver) & (rgba[strip][..., 3] == 255)
    covered = lit.sum(0)
    good = np.flatnonzero(covered >= max(2, len(lit) // 4))
    if len(good) < size // 2:
        return result, weight, None
    # Median bins suppress isolated highlights. Interpolate across missing columns.
    step = max(3, size // 18)
    samples = []
    for start in range(0, right - left, step):
        stop = start + step
        mask = lit[:, start:stop]
        if mask.sum() >= max(3, mask.size // 4):
            samples.append(
                (
                    left + start + mask.shape[1] / 2,
                    np.median(rgba[strip][:, start:stop, :3][mask], axis=0),
                )
            )
    if len(samples) < 3:
        return result, weight, None
    x, colors = zip(*samples, strict=True)
    reference = np.stack(
        [np.interp(np.arange(left, right), x, c) for c in np.array(colors).T], axis=1
    )
    ref = np.rint(reference).astype("u1")
    # Flat artwork allows a single swatch when the unshadowed samples agree.
    samples_rgb = rgba[strip][lit, :3]
    flat = (
        np.ptp(ref, axis=0).max() <= 3
        and np.ptp(np.percentile(samples_rgb, [10, 90], axis=0), axis=0).max() <= 3
    )
    if flat:
        ref[:] = np.rint(np.percentile(samples_rgb, 90, axis=0))
    elif lit.all() and len(lit) >= 5:
        # A slowly varying horizontal ramp can be sampled column by column.
        # Reject textured or vertically changing surfaces before doing so.
        samples_rgb = rgba[strip][..., :3]
        high = np.percentile(samples_rgb, 90, axis=0)
        if (
            np.percentile(high - np.percentile(samples_rgb, 10, axis=0), 90) <= 3
            and np.abs(np.diff(high, axis=0)).max() <= 2
        ):
            ref[:] = np.rint(high)
            flat = True
    # A long soft shadow may still attenuate the first sampling band.
    # Test independent rows on opposite sides of the object. Only extend the
    # window on a continuous receiver with matching, slowly varying colours.
    far = min(h, foot + size // 2)
    confirmed = False
    if y0 >= 3 and far >= bottom + 4:
        stripe = np.s_[far - 3 : far, left:right]
        above = np.s_[y0 - 3 : y0, left:right]
        color = rgba[stripe][0, :, :3]
        confirmed = (
            (ids[stripe] == receiver).all()
            and (ids[above] == receiver).all()
            and (rgba[stripe][..., 3] == 255).all()
            and (rgba[above][..., 3] == 255).all()
            and (rgba[stripe][..., :3] == color).all()
            and (rgba[above][..., :3] == color).all()
            and np.abs(np.diff(color.astype(int), axis=0)).max() <= 2
        )
        if confirmed:
            ref[:] = color
            bottom = far
            flat = True
    top = y0 if flat else max(y0, foot - size // 2)
    crop = np.s_[top:bottom, left:right]
    dy, dx = np.ogrid[top:bottom, left:right]
    dy = (dy - foot) / size
    dx = (dx - center) / size
    # Fall off before the contact points of neighbouring objects.
    taper = np.clip((0.57 - np.abs(dx)) / 0.22, 0, 1) * np.clip((0.21 - dy) / 0.06, 0, 1)
    if flat:
        taper = np.clip((0.85 - np.abs(dx)) / 0.15, 0, 1) * np.clip((0.25 - dy) / 0.04, 0, 1)
    if confirmed:
        taper = np.clip((1 - np.abs(dx)) / 0.10, 0, 1) * np.clip((0.5 - dy) / 0.10, 0, 1)
    # Nearby supports can carry overlapping shadows. Keep the side of the
    # contact patch closest to another object out of the correction.
    for i, row in rows.items():
        if i in (focus, receiver) or row["role"] not in ("round_object", "column", "foreground"):
            continue
        a, b, c, d = row["box"]
        if abs(d - foot) > size * 0.25 or c - a < size * 0.10:
            continue
        offset = ((a + c) / 2 - center) / size
        if abs(offset) < 0.3:
            continue
        taper *= np.clip((abs(offset) * 0.60 - np.sign(offset) * dx) / 0.14, 0, 1)
    surface = ids[crop]
    eligible = ((surface == receiver) & (dy >= -0.5)) | (
        (fields["fill_owner"][crop] == focus) & (fields["behind_id"][crop] == receiver)
    )
    # Never turn a smooth illumination gradient into a cast shadow. Require
    # a local trough immediately under the contact with light on either side.
    for i, row in rows.items():
        if i in (focus, receiver):
            continue
        a, b, c, d = row["box"]
        # A penumbra may split into several short, offset runs. Only
        # extend across these if the receiving ramp is independently known
        # and the fragment agrees with its chromaticity under attenuation.
        near = b <= foot + max(1, size // 14) and d >= foot and a < center < c
        flat_run = False
        if (
            confirmed
            and b <= foot + size * 0.14
            and d >= foot - size * 0.08
            and a >= center - size * 0.55
            and c <= center + size * 0.55
        ):
            observed = np.array(row["vector"][:3])
            expected = ref[(a + c) // 2 - left].astype(float)
            scale = observed.sum() / max(1, expected.sum())
            flat_run = scale < 0.98 and np.max(np.abs(observed - scale * expected)) <= 4
        if leaf(
            "contact_island",
            near or flat_run,
            c - a >= 2 * (d - b) or flat_run,
            d - b <= size * 0.2 and c - a <= size * 1.25,
            max(row["vector"][:3]) < np.median(ref) * 0.8 or flat_run,
            row["meaning"]["basis"] in ("authored", "example"),
        ):
            eligible |= (surface == i) | (
                (fields["fill_owner"][crop] == focus) & (fields["behind_id"][crop] == i)
            )
    contact = eligible & (np.abs(dx) < 0.28) & (dy >= 0) & (dy <= 0.13)
    sides = (
        (surface == receiver) & (np.abs(dx) > 0.30) & (np.abs(dx) < 0.70) & (dy >= 0) & (dy <= 0.15)
    )
    value = rgba[crop][..., :3].astype(np.int32) @ [54, 183, 19] >> 8
    if contact.sum() < max(3, size // 2) or not sides.any():
        return result, weight, None
    low = np.percentile(value[contact], 25)
    if low > np.percentile(value[sides], 75) * 0.80 or low > np.median(ref) * 0.80:
        return result, weight, None
    sy, sx = np.nonzero(eligible & (taper > 0))
    pixels = rgba[crop][sy, sx]
    reference = ref[sx]
    window = np.rint(taper[sy, sx] * 256).astype(np.uint16)
    gain = np.zeros(len(sy), np.uint16)
    if lib.relight(len(sy), int(flat), *(a.ctypes.data for a in (pixels, reference, window, gain))):
        raise RuntimeError("Lispect shadow correction failed")
    # Where independent samples above and below the missing surface agree,
    # use their exact colour instead of a quantized interpolation. This is
    # restricted to the estimate inside the removed object.
    if flat and y0 >= 3:
        above = np.s_[y0 - 3 : y0, left:right]
        agrees = (ids[above] == receiver).all(0) & (rgba[above][..., :3] == ref).all((0, 2))
        direct = (
            (surface[sy, sx] == focus)
            & agrees[sx]
            & (window == 256)
            & (pixels[:, 3] == 255)
            & (fields["behind_id"][crop][sy, sx] == receiver)
            & (np.abs(pixels[:, :3].astype(int) - reference).max(1) <= 3)
        )
        pixels[direct, :3] = reference[direct]
        gain[direct] = 256
    gain[np.all(rgba[crop][sy, sx] == pixels, axis=1)] = 0
    weight[crop][sy, sx] = gain
    result[crop][sy, sx] = pixels
    return result, weight, receiver
