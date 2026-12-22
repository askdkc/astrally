"""Shot-space rigid landmarks, articulated links and camera-independent holds."""

from __future__ import annotations

import math
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, FiniteFloat

from astrally.finish.storage import new_take, write
from astrally.movie.project import Name, Record, Sha, Text, fingerprint, read_json, sha256

from .patches import Point
from .pose import Frame, Positive

XY = Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]


class Part(Record):
    kind: Literal["face", "hand", "prop", "rigid"]
    root: Name
    marks_m: dict[Name, Point] = Field(min_length=3)


class Arm(Record):
    shoulder: Name
    elbow: Name
    wrist: Name
    hand: Name
    upper_m: Positive
    forearm_m: Positive
    tolerance_m: Positive


class Interval(Record):
    start: Frame
    end: int = Field(alias="endExclusive", gt=0)


class Hold(Interval):
    hand: Name
    prop: Name
    tolerance_m: Positive
    tolerance_deg: Positive = Field(le=180)


class Gap(Interval):
    # Endpoints can be a node (e.g. animated jaw) or part.mark.
    a: str
    b: str
    min_m: FiniteFloat = Field(ge=0)
    max_m: Positive


class Cel(Record):
    source_sha256: Sha
    matte_sha256: Sha | None = None
    points_px: dict[str, XY] = Field(min_length=3)
    max_error_px: Positive


class PartMotion(Record):
    parts: dict[Name, Part] = Field(min_length=1)
    arms: dict[Name, Arm] = Field(default_factory=dict)
    holds: dict[Name, Hold] = Field(default_factory=dict)
    gaps: dict[Name, Gap] = Field(default_factory=dict)
    cels: dict[Name, Cel] = Field(default_factory=dict)
    tolerance_px: Positive


def noncollinear(points, name):
    p = np.array(points)
    if np.linalg.matrix_rank(p - p[0], tol=1e-9) < 2:
        raise ValueError(f"{name} needs three non-collinear marks")


def validate(scene):
    spec = scene.part_motion
    if spec is None:
        return
    points = set()
    roots = set()
    for key, part in spec.parts.items():
        if part.root not in scene.nodes or part.root in roots:
            raise ValueError(f"Missing or shared rigid root {part.root} for {key}")
        roots.add(part.root)
        noncollinear(list(part.marks_m.values()), key)
        points.update(f"{key}.{m}" for m in part.marks_m)
    if spec.arms.keys() & spec.parts.keys():
        raise ValueError("Arm and part names must be distinct")
    for key, a in spec.arms.items():
        joints = {a.shoulder, a.elbow, a.wrist}
        if (
            len(joints) != 3
            or joints - scene.nodes.keys()
            or not any(joints <= set(actor.joints) for actor in scene.characters.values())
        ):
            raise ValueError(f"Expected one character's shoulder, elbow and wrist for {key}")
        points.update(f"{key}.{m}" for m in ("shoulder", "elbow", "wrist"))
        roots.update(joints)
        hand = spec.parts.get(a.hand)
        if hand is None or hand.kind != "hand" or hand.root != a.wrist:
            raise ValueError(f"Arm {key} must end at the protected hand root")
    for key, part in spec.parts.items():
        if (
            part.kind in ("face", "hand")
            and sum(part.root in actor.joints for actor in scene.characters.values()) != 1
        ):
            raise ValueError(f"Expected one character owner for {key}")
    for gap in spec.gaps.values():
        roots.update({gap.a, gap.b} & scene.nodes.keys())
    for actor in scene.characters.values():
        for accent in actor.accents:
            if accent.joint in roots:
                raise ValueError(f"Cannot offset protected root {accent.joint} in screen space")
    for span in (*spec.gaps.values(), *spec.holds.values()):
        if not scene.start <= span.start < span.end <= scene.end:
            raise ValueError("Part motion interval outside shot")
    for key, g in spec.gaps.items():
        if g.a == g.b or {g.a, g.b} - points - scene.nodes.keys() or g.min_m > g.max_m:
            raise ValueError(f"Invalid distance limits or anchors for {key}")
    for key, h in spec.holds.items():
        if (
            h.hand not in spec.parts
            or spec.parts[h.hand].kind != "hand"
            or h.prop not in spec.parts
            or spec.parts[h.prop].kind != "prop"
        ):
            raise ValueError(f"Invalid hand / prop for hold {key}")
    used = set()
    for name, cel in spec.cels.items():
        members = {m.split(".")[0] for m in cel.points_px}
        if cel.points_px.keys() - points or members - spec.parts.keys() or members & used:
            raise ValueError(f"Missing or multiply bound part in cel {name}")
        # Never allow a partial set of points to conceal a change of shape.
        if set(cel.points_px) != {m for m in points if m.split(".")[0] in members}:
            raise ValueError(f"Include every protected mark in {name}")
        noncollinear(list(cel.points_px.values()), name)
        if len(members) > 1 and not any(
            members == {h.hand, h.prop} and h.start == scene.start and h.end == scene.end
            for h in spec.holds.values()
        ):
            raise ValueError(f"Only a continuously held hand and prop may share a cel: {name}")
        if cel.max_error_px > spec.tolerance_px:
            raise ValueError(f"Cel {name} fit must respect the shot tolerance")
        used.update(members)
    for hold in spec.holds.values():
        group = {hold.hand, hold.prop}
        for name, cel in spec.cels.items():
            bound = {m.split(".")[0] for m in cel.points_px}
            if group & bound and not group <= bound:
                raise ValueError(f"Use one connected grip cel or separate 3D geometry for {name}")


def _pose(row, name):
    return np.asarray(row["nodes"][name], dtype=float)


def _relative(row, hand, prop):
    a, b = (_pose(row, part.root) for part in (hand, prop))
    return a[:, :3].T @ np.column_stack((b[:, :3], b[:, 3] - a[:, 3]))


def _landmarks(spec, row):
    points = {}
    for key, part in spec.parts.items():
        mat = _pose(row, part.root)
        for name, offset in part.marks_m.items():
            points[f"{key}.{name}"] = mat[:, :3] @ offset + mat[:, 3]
    for key, arm in spec.arms.items():
        for name in ("shoulder", "elbow", "wrist"):
            points[f"{key}.{name}"] = _pose(row, getattr(arm, name))[:, 3]
    return points


def _similarity(cel, targets):
    # Constrained least squares, never shear, reflections or separate X and Y scales.
    names = sorted(cel.points_px)
    a = np.array([cel.points_px[n] for n in names])
    b = np.array([targets[n][:2] for n in names])
    x, y = a - a.mean(0), b - b.mean(0)
    d = (x * x).sum()
    c = (x * y).sum() / d
    s = (x[:, 0] @ y[:, 1] - x[:, 1] @ y[:, 0]) / d
    if not math.isfinite(c + s) or math.hypot(c, s) < 1e-9:
        raise ValueError("Collapsed cel projection")
    basis = np.array([[c, -s], [s, c]])
    offset = b.mean(0) - basis @ a.mean(0)
    errors = np.linalg.norm(a @ basis.T + offset - b, axis=1)
    worst = int(errors.argmax())
    return dict(
        source_to_output=np.column_stack((basis, offset)).tolist(),
        worst_mark=names[worst],
        max_error_px=float(errors[worst]),
    )


def evaluate(scene, rows, project):
    """Check every simulation tick, including those skipped at the output rate."""
    spec = scene.part_motion
    first = _landmarks(spec, rows[0])
    fixed_camera = np.asarray(rows[0]["projection"])
    reference = {}
    worst = {}

    def record(key, value, limit, t, unit):
        if not math.isfinite(value) or value > limit + 1.0e-9:
            raise ValueError(
                f"{key} at frame {t} ({scene.fps} Hz): {value:.8g} {unit} exceeds {limit:.8g}"
            )
        if key not in worst or value > worst[key]["value"]:
            worst[key] = dict(value=float(value), unit=unit, frame=t)

    unavailable = {"camera_only": 0, "acting_only": 0}

    def view(points, lens, t, control=None):
        xyz = np.array(list(points.values()))
        if control is None:
            return dict(zip(points, project(xyz, lens, t).tolist(), strict=True))
        # In a tracking shot the fixed camera or subject can be behind the
        # comparison lens. Such points are undefined only in the control.
        valid = xyz @ lens[2, :3] + lens[2, 3] > 0
        unavailable[control] += int((~valid).sum())
        projected = iter(project(xyz[valid], lens, t).tolist())
        return {
            k: next(projected) if shown else None for k, shown in zip(points, valid, strict=True)
        }

    for row in rows:
        t = row["frame"]
        points = _landmarks(spec, row)
        measures = {}
        for key, arm in spec.arms.items():
            p, q, r = (points[f"{key}.{j}"] for j in ("shoulder", "elbow", "wrist"))
            for section, length, expected in (
                ("upper", np.linalg.norm(p - q), arm.upper_m),
                ("forearm", np.linalg.norm(q - r), arm.forearm_m),
            ):
                measures[f"{key}.{section}_m"] = float(length)
                record(f"arm.{key}.{section}", abs(length - expected), arm.tolerance_m, t, "m")
        for key, hold in spec.holds.items():
            if hold.start <= t < hold.end:
                mat = _relative(row, spec.parts[hold.hand], spec.parts[hold.prop])
                ref = reference.setdefault(key, mat)
                distance = float(np.linalg.norm(mat[:, 3] - ref[:, 3]))
                angle = mat[:, :3] @ ref[:, :3].T
                sine = np.linalg.norm(angle - angle.T) / math.sqrt(8)
                turn = math.degrees(math.atan2(sine, (np.trace(angle) - 1) / 2))
                record(f"hold.{key}.slide", distance, hold.tolerance_m, t, "m")
                record(f"hold.{key}.turn", turn, hold.tolerance_deg, t, "deg")
                measures[f"{key}.hold"] = dict(slide_m=distance, turn_deg=turn)
        for key, gap in spec.gaps.items():
            if gap.start <= t < gap.end:
                a, b = (points[n] if n in points else _pose(row, n)[:, 3] for n in (gap.a, gap.b))
                distance = float(np.linalg.norm(a - b))
                if not gap.min_m - 1e-9 <= distance <= gap.max_m + 1e-9:
                    raise ValueError(
                        f"gap.{key} at frame {t} ({scene.fps} Hz): {distance:.8g} m "
                        f"outside [{gap.min_m}, {gap.max_m}]"
                    )
                measures[f"{key}.gap_m"] = distance
        current = np.asarray(row["projection"])
        projected = view(points, current, t)
        cels = {}
        for key, cel in spec.cels.items():
            fit = _similarity(cel, projected)
            record(f"cel.{key}", fit["max_error_px"], cel.max_error_px, t, "px")
            cels[key] = fit
        row["part_motion"] = dict(
            world_m={name: v.tolist() for name, v in points.items()},
            projected=projected,
            camera_only=view(first, current, t, "camera_only"),
            acting_only=view(points, fixed_camera, t, "acting_only"),
            measurements=measures,
            cels=cels,
        )
    return dict(
        status="passed",
        sample_hz=scene.fps,
        samples=len(rows),
        maxima=worst,
        unavailable_control_marks=unavailable,
        artwork_review="pending",
    )


def draw(pen, spec, data, width):
    """Separate rigid reference marks from pose guides on the transparent layer."""
    colors = {"face": "#ff94aa", "hand": "#76f0c8", "prop": "#ffd84c", "rigid": "#ad9cff"}
    for name, point in data["projected"].items():
        part = name.split(".")[0]
        x, y = point[:2]
        r = width * 3
        color = colors[spec.parts[part].kind] if part in spec.parts else "#f4fbff"
        pen.line([(x - r, y), (x + r, y)], color, width)
        pen.line([(x, y - r), (x, y + r)], color, width)
    for key in spec.arms:
        pen.line(
            [tuple(data["projected"][f"{key}.{j}"][:2]) for j in ("shoulder", "elbow", "wrist")],
            "#9cdcfe",
            width,
        )


def _validated_report(report):
    if (
        report.get("version") != "astrally.world/1"
        or report.get("recipe_fingerprint") != fingerprint(report["recipe"])
        or report.get("frames_sha256") != fingerprint(report["frames"])
        or report.get("part_motion", {}).get("status") != "passed"
        or not report["recipe"].get("part_motion")
    ):
        raise ValueError("Changed world report or missing part motion")
    if [r["frame"] for r in report["frames"]] != list(
        range(report["start"], report["endExclusive"])
    ):
        raise ValueError("Incomplete world frame coverage")


def registered_cel(path, key, frame, source_sha256, matte_sha256):
    report = read_json(path)
    _validated_report(report)
    spec = PartMotion.model_validate(report["recipe"]["part_motion"])
    if key not in spec.cels or not report["start"] <= frame < report["endExclusive"]:
        raise ValueError("Unknown protected cel or frame outside the world take")
    cel = spec.cels[key]
    if source_sha256 != cel.source_sha256 or matte_sha256 != cel.matte_sha256:
        raise ValueError("Cel artwork or matte differs from the registered source")
    row = report["frames"][frame - report["start"]]["part_motion"]
    fit = _similarity(cel, row["projected"])
    saved = row["cels"][key]
    if (
        not np.allclose(fit["source_to_output"], saved["source_to_output"], rtol=0, atol=1e-9)
        or fit["max_error_px"] > cel.max_error_px + 1.0e-9
    ):
        raise ValueError("Changed or invalid cel registration")
    return tuple(report["size"]), np.array(fit["source_to_output"])


def compare_camera_take(report, recipe, audit, clock):
    _validated_report(report)

    def acting(data):
        return {k: v for k, v in data.items() if k != "camera"}

    prior = report["part_motion"]
    if (
        report.get("clock") != clock
        or acting(report["recipe"]) != acting(recipe)
        or any(prior[k] != audit[k] for k in ("pose_sha256", "samples", "sample_hz"))
    ):
        raise ValueError("Camera-only revision changed acting, constraints or pose clock")


class Observed(Record):
    frame: Frame
    points_px: dict[str, XY | None]


class Measurements(Record):
    world_sha256: Sha
    source: Text
    source_sha256: Sha
    frames: list[Observed] = Field(min_length=1)


def check(args):
    """Use independently measured pixel coordinates, never fit away the residual."""
    path = args.world / "report.json"
    digest = sha256(path)
    pinned = sha256(args.measurements)
    measured = Measurements.model_validate(read_json(args.measurements))
    if path.is_symlink() or digest != measured.world_sha256:
        raise ValueError("Measurements belong to another world")
    report = read_json(path)
    _validated_report(report)
    source = args.measurements.parent / measured.source
    if (
        source.is_symlink()
        or not source.is_file()
        or sha256(source) != measured.source_sha256
        or source.resolve() in (path.resolve(), args.measurements.resolve())
    ):
        raise ValueError("Expected matching drawing or composite evidence")
    spec = PartMotion.model_validate(report["recipe"]["part_motion"])
    rows = report["frames"]
    if [row["frame"] for row in rows] != [item.frame for item in measured.frames]:
        raise ValueError("Measurements must cover every display frame in order")
    failures = []
    hidden = []
    count = 0
    worst = None

    def on_screen(point):
        return all(0 <= v < limit for v, limit in zip(point, report["size"], strict=True))

    for row, item in zip(rows, measured.frames, strict=True):
        expected = row["part_motion"]["projected"]
        if item.points_px.keys() != expected.keys():
            raise ValueError(f"Missing or unknown marks at frame {item.frame}")
        for name, xy in item.points_px.items():
            uv = expected[name][:2]

            if xy is None or not on_screen(uv) or not on_screen(xy):
                why = "not_observed" if xy is None else "outside_frame"
                hidden.append(dict(frame=item.frame, mark=name, reason=why))
                continue
            count += 1
            error = math.dist(xy, uv)
            record = dict(
                frame=item.frame, mark=name, reference_px=uv, observed_px=xy, error_px=error
            )
            if worst is None or error > worst["error_px"]:
                worst = record
            if error > spec.tolerance_px:
                failures.append(record)
    status = "flagged" if failures else "pending" if hidden else "passed"
    result = dict(
        status=status,
        world_sha256=digest,
        source_sha256=measured.source_sha256,
        measurements_sha256=pinned,
        frames=len(rows),
        checked=count,
        scope="supplied_landmarks",
        hidden=len(hidden),
        tolerance_px=spec.tolerance_px,
        worst=worst,
        violations=len(failures),
        artwork_review="pending",
    )
    with new_take(args.out) as work:
        write(work / "report.json", dict(**result, failures=failures, unmeasured=hidden))
        if (
            sha256(path) != digest
            or sha256(args.measurements) != pinned
            or sha256(source) != measured.source_sha256
        ):
            raise ValueError("Projection inputs changed during check")
    return result
