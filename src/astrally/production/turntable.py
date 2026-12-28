"""A diagnostic scan from one measured revolution. Never issue a production fit receipt."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field, FiniteFloat

from astrally.direct import mesh_scan
from astrally.direct.shot import Asset
from astrally.harness.runner import _mesh
from astrally.movie import media
from astrally.movie.project import Name, Record, fingerprint, read_json, sha256

from . import volume
from .board import write_once

TARGET = 0.95


class Box(Record):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    def check(self, width, height):
        if self.x + self.width > width or self.y + self.height > height:
            raise ValueError("Turntable crop or region exceeds its image")

    def slices(self):
        return np.s_[self.y : self.y + self.height, self.x : self.x + self.width]


class Frame(Record):
    yaw: FiniteFloat = Field(ge=-360, le=360)
    mask: Asset
    axis_x: FiniteFloat | None = None


class Plan(Record):
    version: Literal["astrally.turntable/1"]
    original_video: Asset
    crop: Box
    first_frame: int = Field(default=0, ge=0, le=1_000_000)
    frames: list[Frame] = Field(min_length=16, max_length=1800)
    quad_normals: bool = False
    fit_views: int = Field(default=8, ge=8, le=64, multiple_of=8)
    focal_px: FiniteFloat | None = Field(default=None, gt=0)
    regions: dict[Name, Box] = Field(default_factory=dict, max_length=16)

    def split(self):
        """Choose by angle, never by elapsed time or the score of a candidate."""
        w, h = self.crop.width, self.crop.height
        if min(w, h) < 8 or w * h > 4_194_304 or w * h * len(self.frames) > 300_000_000:
            raise ValueError("Expected a crop of 8px or larger, up to 4 MP and 300 MP total")
        if w * h * self.fit_views > 64_000_000:
            raise ValueError("Fitting views exceed 64 MP")
        for region in self.regions.values():
            region.check(w, h)
        if "whole" in self.regions:
            raise ValueError("The region name 'whole' is reserved")
        yaw = np.array([f.yaw for f in self.frames])
        if yaw[0] != 0 or yaw[-1] == 0 or (np.diff(yaw) * np.sign(yaw[-1]) < 0).any():
            raise ValueError("Start at the front and supply monotone unwrapped yaw")
        step = 180 / self.fit_views
        selected = []
        for angle in np.arange(2 * self.fit_views) * step:
            errors = abs(abs(yaw) - angle)
            index = int(errors.argmin())
            if errors[index] >= step / 2:
                raise ValueError(f"Missing turntable coverage near {angle:g} degrees")
            selected.append(index)
        return selected[::2], selected[1::2]

    def camera(self, index):
        row = self.frames[index]
        w, h = self.crop.width, self.crop.height
        x = w / 2 if row.axis_x is None else row.axis_x
        if not 0 < x < w:
            raise ValueError("Rotation axis outside the source crop")
        return volume.TurnCamera(azimuth=row.yaw, width=w / h, axis_x=x, focal_px=self.focal_px)


def _decode(path, plan, folder):
    """Keep the registered panel only. Decode in display order without resampling."""
    args = ["-v", "error", *media._input(path)]
    streams = json.loads(
        media._run(
            [
                "ffprobe",
                *args,
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
            ]
        )
    )
    if not streams.get("streams"):
        raise ValueError("Missing video stream")
    video = streams["streams"][0]
    box = plan.crop
    box.check(video["width"], video["height"])
    start, count = plan.first_frame, len(plan.frames)
    filters = (
        f"trim=start_frame={start}:end_frame={start + count},format=rgb24,"
        f"crop={box.width}:{box.height}:{box.x}:{box.y}:exact=1"
    )
    raw = folder / "crop.rgb"
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-xerror",
        "-noautorotate",
        *args,
        "-map",
        "0:v:0",
        "-vf",
        filters,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        str(raw),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=600, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Turntable video decode timed out") from exc
    if proc.returncode or raw.stat().st_size != box.width * box.height * count * 3:
        raise ValueError(f"Cannot decode the complete turn: {proc.stderr[-300:]!r}")
    return np.memmap(raw, mode="r", dtype=np.uint8, shape=(count, box.height, box.width, 3))


def _mask(plan, index, root):
    asset = plan.frames[index].mask
    path = asset.resolve(root)
    with Image.open(path, formats=["PNG"]) as im:
        if (
            im.size != (plan.crop.width, plan.crop.height)
            or im.mode not in ("L", "1")
            or im.n_frames != 1
        ):
            raise ValueError(f"Expected one crop-sized grayscale PNG mask: {asset.file}")
        pixels = np.asarray(im.convert("L"))
    if not np.isin(pixels, [0, 255]).all() or pixels.min() == pixels.max():
        raise ValueError(f"Expected both background 0 and foreground 255: {asset.file}")
    return pixels > 0


def _hull(plan, fit, masks, resolution):
    """Carve a shared surface. Bound the grid by the crop and stream small slabs."""
    w, h = plan.crop.width, plan.crop.height
    step = 1 / resolution
    radius = int(np.ceil(resolution * min(w / h, 1) / 2))
    shape = (2 * radius + 2, 2 * radius + 2, resolution + 2)
    field = np.zeros(shape, dtype=np.float32)
    origin = -(np.array(shape) - 1) * step / 2
    constraints = [(plan.camera(i), masks[i].astype(float)) for i in fit]
    for lo in range(1, resolution + 1, 4):
        hi = min(resolution + 1, lo + 4)
        points = (
            np.mgrid[1 : shape[0] - 1, 1 : shape[1] - 1, lo:hi].reshape(3, -1).T * step + origin
        )
        coverage = np.zeros(len(points))
        for view, mask in constraints:
            coverage += volume._sample(mask, view.project(points, (w, h)))
        # Allow occasional inconsistent training masks. All views still count in replay.
        votes = len(fit) - len(fit) // 16
        block = field[1:-1, 1:-1, lo:hi]
        block[:] = (coverage - (votes - 1)).clip(0, 1).reshape(block.shape)
    return volume._surface(field, origin, step)


def _silhouettes(mesh, cameras, masks):
    coverage, scores = {}, {}
    for i, camera in cameras.items():
        _, alpha = volume.render(mesh, camera, masks[i].shape[::-1], [128, 128, 128, 255])
        coverage[i] = alpha.astype(np.float32)
        actual = alpha >= 0.5
        scores[i] = float((actual & masks[i]).sum() / (actual | masks[i]).sum())
    return coverage, scores


def _weaker_regions(regions, masks, before, after):
    weaker = set()
    for name, box in regions.items():
        area = box.slices()
        for i, mask in masks.items():
            ref = mask[area]
            old = before[i][area] >= 0.5
            new = after[i][area] >= 0.5
            if (new & ref).sum() * (old | ref).sum() < (old & ref).sum() * (new | ref).sum():
                weaker.add(name)
                break
    return sorted(weaker)


def _protect(mesh, candidate, cameras, size, radius, boxes):
    """Pin one shared set of vertices across all affected training projections."""
    base = np.asarray(mesh["vertices"])
    moved = np.asarray(candidate["vertices"])
    scale = np.ones(len(base))
    for camera in cameras.values():
        for points in (base, moved):
            x, y = camera.project(points, size).T
            for box in boxes:
                distance = np.maximum.reduce(
                    [box.x - x, x - box.x - box.width, box.y - y, y - box.y - box.height]
                )
                scale = np.minimum(scale, (distance / radius - 1).clip(0, 1))
    return dict(mesh, vertices=(base + (moved - base) * scale[:, None]).tolist())


def _refine(mesh, cameras, masks, resolution, regions):
    """Optimize only against training frames and preserve their passing views."""
    coverage, scores = _silhouettes(mesh, cameras, masks)
    radius = max(1.0, next(iter(masks.values())).shape[0] / resolution)
    trials = [dict(minimum=min(scores.values()), accepted=True)]
    for gain in (0.85, 0.5):
        if min(scores.values()) >= TARGET:
            break
        candidate = volume.deform(mesh, cameras, masks, coverage, gain, radius)
        updated, values = _silhouettes(candidate, cameras, masks)
        protect = _weaker_regions(regions, masks, coverage, updated)
        if protect:
            size = next(iter(masks.values())).shape[::-1]
            candidate = _protect(
                mesh, candidate, cameras, size, radius, [regions[key] for key in protect]
            )
            updated, values = _silhouettes(candidate, cameras, masks)
        accept = (
            not _weaker_regions(regions, masks, coverage, updated)
            and min(values.values()) > min(scores.values())
            and not any(values[i] < TARGET <= scores[i] for i in scores)
        )
        trials.append(dict(minimum=min(values.values()), accepted=accept, protected=protect))
        if accept:
            mesh, scores, coverage = candidate, values, updated
    return mesh, trials


def _confidence(mesh, cameras, height, *, quad_normals=False):
    """Keep grazing views from smearing landmarks across a rotating surface."""
    if quad_normals:
        points, _, normals = mesh_scan.quad_normals(mesh["vertices"], mesh["faces"])
    else:
        points = np.asarray(mesh["vertices"])
        faces = volume._triangles(mesh["faces"])
        a, b, c = points[faces].transpose(1, 0, 2)
        areas = np.cross(b - a, c - a)
        normals = np.zeros_like(points)
        for indices in faces.T:
            np.add.at(normals, indices, areas)
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
    result = {}
    for i, view in cameras.items():
        axis = np.cross(*view.axes())
        if view.focal_px is not None:
            # One world unit spans the crop height at the axis.
            axis = axis * view.focal_px + points * height
            axis /= np.linalg.norm(axis, axis=1, keepdims=True)
        result[i] = np.abs((normals * axis).sum(axis=1)) ** 6
    return result


def _build(plan, fit, masks, frames, resolution):
    mesh = _hull(plan, fit, masks, resolution)
    cameras = {i: plan.camera(i) for i in fit}
    art = {i: Image.fromarray(frames[i]) for i in fit}
    mesh, trials = _refine(mesh, cameras, masks, resolution, plan.regions)
    colored = volume.calibrate(
        mesh,
        cameras,
        masks,
        art,
        [128, 128, 128],
        confidence=_confidence(mesh, cameras, plan.crop.height, quad_normals=plan.quad_normals),
    )
    return colored, trials


def _metrics(ref, actual, rgb, render, box):
    area = box.slices()
    a, b = ref[area], actual[area]
    if not a.any():
        raise ValueError("A measured region has no reference foreground")
    union = int((a | b).sum())
    overlap = a & b
    error = np.abs(rgb[area][overlap].astype(np.int16) - render[area][overlap]).sum()
    # Missing or extra foreground has maximum error, irrespective of backdrop color.
    return dict(
        iou=float(overlap.sum() / union), rgb=float((overlap.sum() - error / (3 * 255)) / union)
    )


def _measure(mesh, view, regions, rgb, mask):
    image, alpha = volume.render(mesh, view, mask.shape[::-1], [128, 128, 128, 255])
    render = np.asarray(image)[:, :, :3]
    actual = alpha >= 0.5
    scores = {name: _metrics(mask, actual, rgb, render, box) for name, box in regions.items()}
    return scores, image, actual


def _summary(rows, region):
    stats = {}
    for key in ("iou", "rgb"):
        values = [row["scores"][region][key] for row in rows]
        stats[key] = dict(
            mean=sum(values) / len(values),
            minimum=min(values),
            worst_frame=rows[values.index(min(values))]["frame"],
            below_target=[row["frame"] for row, s in zip(rows, values, strict=True) if s < TARGET],
        )
    return stats


def _review(plan, root, frames, mesh, previous, fit, hold, out):
    regions = {
        "whole": Box(x=0, y=0, width=plan.crop.width, height=plan.crop.height),
        **plan.regions,
    }
    rows = []
    worst = 2.0
    losses = []
    for i, rgb in enumerate(frames):
        frame = plan.first_frame + i
        view = plan.camera(i)
        mask = _mask(plan, i, root)
        scores, image, actual = _measure(mesh, view, regions, rgb, mask)
        row = dict(
            frame=frame,
            yaw=view.azimuth,
            scores=scores,
            split="fit" if i in fit else "reserved" if i in hold else "other",
        )
        if previous is not None:
            before, _, _ = _measure(previous, view, regions, rgb, mask)
            row["previous"] = before
            for name, part in scores.items():
                for metric, value in part.items():
                    if value < TARGET <= before[name][metric]:
                        losses.append(dict(frame=frame, region=name, metric=metric))
        rows.append(row)
        if scores["whole"]["iou"] < worst:
            worst = scores["whole"]["iou"]
            residual = np.zeros_like(rgb)
            residual[mask] = [255, 127, 104]
            residual[actual] = [75, 189, 254]
            residual[mask & actual] = [81, 96, 111]
            weakest = (Image.fromarray(rgb), image, Image.fromarray(residual))
    for stem, im in zip(("reference", "render", "difference"), weakest, strict=True):
        im.save(out / f"weakest-{stem}.png")
    summary = {
        label: {key: _summary(subset, key) for key in regions}
        for label, subset in [
            ("all", rows),
            ("fit", [rows[i] for i in fit]),
            ("reserved", [rows[i] for i in hold]),
        ]
    }
    write_once(out / "frames.json", dict(frames=rows, regressions=losses))
    return dict(
        summary=summary,
        regressions=losses,
        target=TARGET,
        frames_sha256=sha256(out / "frames.json"),
        measurements_passed=all(
            not m["below_target"] for part in summary["all"].values() for m in part.values()
        ),
    )


def _inspect(plan, root, frames, fit, hold, out):
    """Check every observation before fitting. Keep RGB and masks visible side by side."""
    selected = fit[:: len(fit) // 8]
    sheet = Image.new("RGB", (960, 2 * 264), "#14181c")
    draw = ImageDraw.Draw(sheet)
    masks = {}
    clipped = []
    for i, rgb in enumerate(frames):
        plan.camera(i)
        mask = _mask(plan, i, root)
        for name, region in plan.regions.items():
            if not mask[region.slices()].any():
                raise ValueError(f"Region {name} lacks foreground at frame {plan.first_frame + i}")
        if any(edge.any() for edge in (mask[0], mask[-1], mask[:, 0], mask[:, -1])):
            clipped.append(plan.first_frame + i)
        if i in fit:
            masks[i] = mask
        if i in selected:
            j = selected.index(i)
            x, y = 240 * (j % 4), 264 * (j // 4)
            for dx, picture in [
                (0, Image.fromarray(rgb)),
                (120, Image.fromarray(mask).convert("RGB")),
            ]:
                picture.thumbnail((116, 230))
                sheet.paste(
                    picture, (x + dx + (120 - picture.width) // 2, y + (230 - picture.height) // 2)
                )
            draw.text(
                (x + 10, y + 235), f"Frame {plan.first_frame + i}   {plan.frames[i].yaw:g} deg"
            )
    sheet.save(out / "reference.png")
    return masks, dict(
        clipped=clipped,
        fit=[i + plan.first_frame for i in fit],
        reserved=[i + plan.first_frame for i in hold],
    )


def _reopen(path):
    _mesh(path)
    data = read_json(path)
    if "colors_srgb" not in data:
        raise ValueError("Replay requires a world mesh with vertex colors")
    return {
        key: np.asarray(data[key]) if key != "faces" else volume._triangles(data[key])
        for key in ("vertices", "faces", "colors_srgb")
    }


def run(
    path: Path,
    out: Path,
    *,
    resolution: int | None = None,
    mesh: Path | None = None,
    previous: Path | None = None,
):
    if resolution is not None and (mesh is not None or not 16 <= resolution <= 192):
        raise ValueError("Choose a resolution from 16 to 192 or an existing mesh")
    if previous and not (resolution or mesh):
        raise ValueError("Previous mesh comparison requires a candidate")
    plan = Plan.model_validate(read_json(path))
    fit, hold = plan.split()
    root = path.parent
    video = plan.original_video.resolve(root)
    report = dict(
        version="astrally.turntable-report/1",
        diagnostic_only=True,
        art_approved=False,
        original_video_sha256=plan.original_video.sha256,
        plan_sha256=fingerprint(
            plan.model_dump(exclude=set() if plan.quad_normals else {"quad_normals"})
        ),
        count=len(plan.frames),
    )
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        frames = _decode(video, plan, Path(tmp))
        masks, selection = _inspect(plan, root, frames, fit, hold, out)
        report.update(selection)
        if resolution:
            data, trials = _build(plan, fit, masks, frames, resolution)
            mesh = out / "mesh.json"
            with mesh.open("x") as target:
                json.dump(data, target, separators=(",", ":"), allow_nan=False)
            report.update(resolution=resolution, fit_trials=trials)
        if mesh:
            report.update(mesh_sha256=sha256(mesh))
            if previous:
                report.update(previous_sha256=sha256(previous))
            result = _review(
                plan,
                root,
                frames,
                _reopen(mesh),
                _reopen(previous) if previous else None,
                fit,
                hold,
                out,
            )
            if sha256(mesh) != report["mesh_sha256"] or (
                previous and sha256(previous) != report["previous_sha256"]
            ):
                raise ValueError("Mesh changed during replay")
            report.update(result)
        del frames
    plan.original_video.resolve(root)
    for row in plan.frames:
        row.mask.resolve(root)
    if Plan.model_validate(read_json(path)) != plan:
        raise ValueError("Turntable plan changed during the run")
    write_once(out / "report.json", report)
    return report
