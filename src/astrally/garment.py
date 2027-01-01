"""Fixed-topology garment cache and independent replay of every measured sample."""

from __future__ import annotations

import hashlib
import json
import math
import struct
import subprocess
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, model_validator

from astrally.production.host_policy import enforce
from astrally.scripts.cel_law import verify_program
from astrally.symplect3d import UPSTREAM

CRATE = UPSTREAM.parent / "symplect-garment"
ENGINE = CRATE / "target/release/symplect-garment"
Index = Annotated[int, Field(ge=0)]
Point = Annotated[list[Annotated[float, Field(ge=-64, le=64)]], Field(min_length=3, max_length=3)]
Triangle = Annotated[list[Index], Field(min_length=3, max_length=3)]
Sha = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Fabric(Record):
    """SI values. Defaults other than thickness are upstream dry cotton."""

    area_density: PositiveFloat = 0.14
    weft_stiffness: PositiveFloat = 2500
    warp_stiffness: PositiveFloat = 3500
    shear_stiffness: PositiveFloat = 60
    bending_rigidity: PositiveFloat = 8e-6
    damping: NonNegativeFloat = 0.002
    friction: NonNegativeFloat = 0.45
    drag: NonNegativeFloat = 1.1
    thickness: PositiveFloat


class Mesh(Record):
    name: str = Field(min_length=1)
    triangles: list[Triangle] = Field(min_length=1)
    samples: list[list[Point]] = Field(min_length=1)
    binding_sha256: Sha | None = None

    @model_validator(mode="after")
    def stable(self):
        n = len(self.samples[0])
        if not 3 <= n <= 4194304 or any(len(p) != n for p in self.samples):
            raise ValueError("variable or invalid vertex count")
        faces = {tuple(sorted(t)) for t in self.triangles}
        if len(faces) != len(self.triangles) or any(len(set(t)) != 3 or max(t) >= n for t in faces):
            raise ValueError("invalid or duplicate face")
        return self


class Layer(Mesh):
    pins: list[Index]
    fabric: Fabric
    rest: list[Point] | None = None
    targets: list[list[Point]] | None = None
    self_contact: bool = False

    @model_validator(mode="after")
    def stable_pins(self):
        n = len(self.samples[0])
        if len(set(self.pins)) != len(self.pins) or any(i >= n for i in self.pins):
            raise ValueError("invalid pin IDs")
        if self.rest is not None and len(self.rest) != n:
            raise ValueError("rest count differs")
        if self.targets is not None and (
            len(self.targets) != len(self.samples)
            or any(len(t) != len(self.pins) for t in self.targets)
        ):
            raise ValueError("pin target count differs")
        return self

    def goals(self, i):
        return (
            self.targets[i] if self.targets is not None else [self.samples[i][k] for k in self.pins]
        )


class Shot(Record):
    version: Literal["astrally.garment/1"]
    source_sha256: Sha | None = None
    first: int = Field(ge=0, le=1000000)
    fps: float = Field(gt=0, le=1000)
    samples_per_frame: Literal[1, 2, 4, 8, 16] = 1
    substeps: int = Field(default=8, ge=1, le=128)
    iterations: int = Field(default=12, ge=1, le=400)
    max_pin_m: float = Field(default=0.0001, ge=0, le=1)
    max_strain: float = Field(default=0.10, ge=0, le=1)
    layers: list[Layer] = Field(min_length=1, max_length=64)
    body: Mesh | None = None

    @property
    def meshes(self):
        return [*self.layers, self.body] if self.body else self.layers

    @property
    def count(self):
        return len(self.layers[0].samples)

    @model_validator(mode="after")
    def synchronized(self):
        if len(set(m.name for m in self.meshes)) != len(self.meshes):
            raise ValueError("duplicate object")
        if self.count > 1000 or any(len(m.samples) != self.count for m in self.meshes):
            raise ValueError("expected at most 1000 synchronized samples")
        if (self.count - 1) % self.samples_per_frame:
            raise ValueError("shot must end on an integer frame")
        return self

    def frame(self, i):
        return (
            self.first + i
            if self.samples_per_frame == 1
            else self.first + i / self.samples_per_frame
        )

    def columns(self):
        """Only a complete row-major rectangular rest lattice is a yarn grid."""
        layer = self.layers[0]
        if self.body or len(self.layers) != 1 or layer.self_contact:
            return 0
        points = layer.rest or layer.samples[0]
        n = len(points)
        faces = {tuple(sorted(t)) for t in layer.triangles}
        if len(faces) % 2:
            return 0
        for cols in range(2, n // 2 + 1):
            if n % cols or (cols - 1) * (n // cols - 1) * 2 != len(faces):
                continue
            dx, dy = math.dist(points[0], points[1]), math.dist(points[0], points[cols])

            def cell(i, cols=cols, dx=dx, dy=dy):
                a, b, c, d = i, i + 1, i + cols, i + cols + 1
                if not (
                    ((a, b, c) in faces and (b, c, d) in faces)
                    or ((a, b, d) in faces and (a, c, d) in faces)
                ):
                    return False
                return all(
                    math.isclose(math.dist(points[j], points[k]), size, rel_tol=1e-5)
                    for j, k, size in (
                        (a, b, dx),
                        (c, d, dx),
                        (a, c, dy),
                        (b, d, dy),
                        (a, d, math.hypot(dx, dy)),
                        (b, c, math.hypot(dx, dy)),
                    )
                )

            if all(cell(i) for i in range(n - cols) if (i + 1) % cols):
                return cols
        return 0


def packet(s, audit, cols):
    def numbers(values):
        return " ".join(map(str, values))

    def vectors(rows):
        return " ".join(numbers(row) for row in rows)

    yield numbers(
        [
            int(audit),
            s.count,
            s.fps * s.samples_per_frame,
            s.substeps,
            s.iterations,
            len(s.layers),
            int(bool(s.body)),
            cols,
            s.max_pin_m,
            s.max_strain,
        ]
    )
    for m in s.meshes:
        yield numbers([len(m.samples[0]), len(m.triangles)])
        yield vectors((m.rest if isinstance(m, Layer) else None) or m.samples[0])
        yield vectors(m.triangles)
        if isinstance(m, Layer):
            yield numbers([len(m.pins), *m.pins])
            yield numbers(m.fabric.model_dump().values())
    for m in s.meshes:
        yield vectors(m.samples[0])
    for i in range(s.count):
        for m in s.layers:
            yield vectors(m.goals(i))
        if s.body:
            yield vectors(s.body.samples[i])
        if audit:
            for m in s.layers:
                yield vectors(m.samples[i])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected regular file: {path}")
    return path.read_bytes()


def contact_counts(row):
    return row["hits"] + row["swept"] + row["thickness"] + row["thickness_swept"]


def contact_summary(rows):
    def minima(key):
        return [
            min((r[key][i] for r in rows if r[key][i] is not None), default=None) for i in range(3)
        ]

    return dict(
        order=["body", "layers", "self"],
        intervals=max(0, len(rows) - 1),
        minimum_m=minima("minimum_m"),
        gap_m=minima("gap_m"),
        thickness=[sum(r["thickness"][i] for r in rows) for i in range(3)],
        thickness_swept=[sum(r["thickness_swept"][i] for r in rows) for i in range(3)],
    )


def measure(raw, audit):
    s = Shot.model_validate_json(raw)
    if audit and any(m.pins and m.targets is None for m in s.layers):
        raise ValueError("audit requires independent pin targets")
    cols = s.columns()
    if not ENGINE.is_file():
        raise ValueError("run astrally symplect3d build first")
    result = _measure_native(raw, s, audit, cols)
    if not audit and cols and result[2]:
        # The yarn grid has no self-contact response. Restart from rest with
        # the layered solver on first contact, never splice partial caches.
        last = result[2][-1]
        if any(contact_counts(last)):
            layered = _measure_native(raw, s, audit, 0)
            for key, elapsed in result[3].items():
                layered[3][key] += elapsed
            return layered
    return result


def _measure_native(raw, s, audit, cols):
    proc = subprocess.run(
        [ENGINE],
        input="\n".join(packet(s, audit, cols)),
        capture_output=True,
        text=True,
        timeout=3600,
    )
    rows = []
    timings = dict(solve_us=0, inspect_us=0)
    for i, line in enumerate(proc.stdout.splitlines()):
        row = json.loads(line)
        if row.pop("index") != i or i >= s.count:
            raise ValueError("unordered native frames")
        for key in timings:
            timings[key] += row.pop(key)
        if "gap_m" not in row or "thickness_swept" not in row:
            raise ValueError("outdated garment engine, run astrally symplect3d build")
        row["frame"] = s.frame(i)
        row["mesh_sha256"] = digest(
            encode([s.frame(i), row["xyz"], s.body.samples[i] if s.body else None])
        )
        row["sample_ok"] = (
            not any(row["hits"] + row["thickness"])
            and all(g is None or g >= 0 for g in row["gap_m"])
            and row["pin"] <= s.max_pin_m
            and row["strain"] <= s.max_strain
        )
        row["interval_ok"] = not any(row["swept"] + row["thickness_swept"]) if i else None
        row["ok"] = row["sample_ok"] and row["interval_ok"] is not False
        rows.append(row)
    ok = proc.returncode == 0 and len(rows) == s.count and all(r["ok"] for r in rows)
    good_count = next((i for i, row in enumerate(rows) if not row["ok"]), len(rows))
    summary = dict(
        version="astrally.garment-result/1",
        input_sha256=digest(raw),
        engine_sha256=digest(read(ENGINE)),
        solver="audit" if audit else "Cloth" if cols else "LayeredClothWorld",
        expected=s.count,
        checked=len(rows),
        contact=contact_summary(rows),
        last_good=rows[good_count - 1]["frame"] if good_count else None,
        technical_pass=ok,
        art_review="pending",
        error=proc.stderr.strip()[:500] or None,
        failed_frame=None if ok else s.frame(good_count),
    )
    return s, summary, rows, timings


def bits(value):
    # IEEE-754 bit ordering is monotone for nonnegative finite numbers.
    if not math.isfinite(value) or value < 0:
        raise ValueError("invalid garment metric")
    return struct.unpack(">Q", struct.pack(">d", abs(value)))[0]


def proof_program(s, recorded, replay):
    # Compare complete measured caches (including frame IDs, inputs, solver and metrics).
    # 32-bit words keep every literal within Lispect's signed integer domain.
    a, b = [digest(encode(data)) for data in (recorded, replay)]
    tests = [f"(= {int(a[i : i + 8], 16)} {int(b[i : i + 8], 16)})" for i in range(0, 64, 8)]
    summary, rows = replay
    tests.extend([f"(= n {len(rows)})", f"(= {int(summary['technical_pass'])} 1)"])
    for i, r in enumerate(rows):
        tests.append(
            f"(= {int(r['frame'] * s.samples_per_frame)} {s.first * s.samples_per_frame + i})"
        )
        tests.extend(f"(= {x} 0)" for x in contact_counts(r))
        tests.extend(f"(<= 0 {bits(g)})" for g in r["gap_m"] if g is not None)
        for value, limit in ((r["pin"], s.max_pin_m), (r["strain"], s.max_strain)):
            tests.append(f"(<= {bits(value)} {bits(limit)})")
    return (
        f"(defthm garment-replay ((n i64))\n (requires (= n {s.count}))\n (and "
        + "\n ".join(tests)
        + "))\n"
    )


def verify(source, out, *, audit=False):
    enforce([source, out])
    recorded = json.loads(read(out / "cache.json"))
    s, summary, rows, _ = measure(read(source), audit)
    if not summary["technical_pass"]:
        raise ValueError("garment replay failed")
    proof = verify_program(proof_program(s, recorded, [summary, rows]), 1, subject="garment cache")
    if encode(recorded) != encode([summary, rows]):
        raise ValueError("garment replay mismatch")
    result = dict(**summary, lispect=proof, cache_sha256=digest(encode(recorded)))
    report_path = out / "report.json"
    if report_path.exists() or report_path.is_symlink():
        report = json.loads(read(report_path))
        if not isinstance(report, dict) or encode(
            {k: v for k, v in report.items() if k != "timings"}
        ) != encode(result):
            raise ValueError("garment report differs from replay")
    return result


def run(source, out, *, audit=False):
    enforce([source, out])
    if out.exists() or out.is_symlink():
        raise FileExistsError("expected a new garment output directory")
    start = time.perf_counter()
    s, summary, rows, timings = measure(read(source), audit)
    out.mkdir()

    def write(name, data):
        with (out / name).open("xb") as f:
            f.write(encode(data))

    write("cache.json", [summary, rows])
    if summary["last_good"] is not None:
        write("last-good.json", next(r for r in rows if r["frame"] == summary["last_good"]))
    timings["first_run_s"] = time.perf_counter() - start
    if summary["technical_pass"]:
        summary = verify(source, out, audit=audit)
    timings["total_s"] = time.perf_counter() - start
    result = dict(**summary, timings=timings)
    write("report.json", result)
    return result
