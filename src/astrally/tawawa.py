"""Bake and verify a fixed-step Tawawa reference clip on the upstream mesh."""

import hashlib
import json
import shutil
import statistics
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def verify(report, frames, cache):
    from astrally.scripts.cel_law import verify_program

    actual = cache.read_bytes()
    if hashlib.sha256(actual).hexdigest() != report["sha256"]:
        raise ValueError("Tawawa cache digest differs from the replayed clip")
    solves = report["solve_ns"]
    replays = report["warm_file_replay_ns"]
    solve_ns = int(statistics.median(solves))
    replay_ns = int(statistics.median(replays))
    if min(*solves, *replays) <= 0:
        raise ValueError("Invalid Tawawa benchmark timing")
    reached_target = solve_ns >= 500 * replay_ns
    relation = ">=" if reached_target else "<"
    vertex_count = len(report["vertices"])
    mesh = report["mesh_cache"]
    program = f"""(defthm tawawa-cache ((n i64))
  (requires (= n 0))
  (and (= {report["frames"]} {frames})
       (and (= {len(actual)} (* (* {frames} {vertex_count}) 24))
            (= {len(actual)} {report["bytes"]}))))
(defthm tawawa-clock ((n i64))
  (requires (= n 0))
  (= {report["solver_hz"]} (* {report["fps"]} 12)))
(defthm tawawa-replay ((n i64))
  (requires (= n 0))
  (and (= {report["exact_reopens"]} {len(replays)})
       (and (= {len(replays)} 21) (= {len(solves)} 3))))
(defthm tawawa-speed ((n i64))
  (requires (= n 0))
  ({relation} {solve_ns} (* 500 {replay_ns})))
(defthm tawawa-mesh-cache ((n i64))
  (requires (= n 0))
  (and (= {mesh["frames"]} {frames})
       (= {mesh["bytes"]} (+ 8 (* {frames} (+ 4 (* {mesh["points"]} 12)))))))
"""
    report.update(
        fresh_solve_median_ns=solve_ns,
        warm_file_replay_median_ns=replay_ns,
        warm_file_replay_speedup=solve_ns / replay_ns,
        warm_file_replay_reached_500x=reached_target,
        lispect=verify_program(program, 5, subject="Tawawa reference cache"),
    )
    return program


def write_mesh_cache(stage, report, binding):
    """Write big-endian MDD samples in the destination mesh's vertex order."""
    import numpy as np

    geometry_path = stage / "rest.json"
    geometry = json.loads(geometry_path.read_bytes())
    geometry_path.unlink()
    positions = np.asarray(geometry["rest"], dtype=np.float64).reshape(-1, 3)
    indices = np.asarray(report["vertices"], dtype=np.intp)
    frames = report["frames"]
    samples = np.fromfile(stage / "displacements.f64le", dtype="<f8").reshape(frames, -1, 3)

    if binding is None:
        mapped = np.broadcast_to(positions, (frames, *positions.shape)).copy()
        mapped[:, indices] += samples
        points = ("v " + " ".join(map(str, point)) for point in positions)
        triangles = np.asarray(geometry["triangles"], dtype=np.intp).reshape(-1, 3) + 1
        faces = ("f " + " ".join(map(str, face)) for face in triangles)
        mesh = stage / "torso.obj"
        with mesh.open("w", encoding="utf-8") as output:
            output.write("# Tawawa torso. See mesh_attribution in reference.json.\n")
            for lines in (points, faces):
                output.writelines(line + "\n" for line in lines)
    else:
        raw = binding.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("schema") != "astrally.tawawa-bind/1":
            raise ValueError("Expected an astrally.tawawa-bind/1 binding")
        positions = np.asarray(data["positions"], dtype=np.float64)
        axes = np.asarray(data["source_to_target"], dtype=np.float64)
        if positions.ndim != 2 or positions.shape[1] != 3 or not len(positions):
            raise ValueError("Expected an ordered array of target XYZ positions")
        if not np.isfinite(positions).all() or axes.shape != (3, 3) or not np.isfinite(axes).all():
            raise ValueError("Invalid target positions or source-to-target transform")
        if np.linalg.matrix_rank(axes) != 3:
            raise ValueError("Source-to-target transform must preserve three axes")
        if frames * len(positions) > 10_000_000:
            raise ValueError("Choose a shorter clip or a smaller target mesh")
        mapped = np.broadcast_to(positions, (frames, *positions.shape)).copy()
        source_slots = {idx: slot for slot, idx in enumerate(report["vertices"])}
        targets = set()
        for entry in data["weights"]:
            vertex = entry["target"]
            sources = entry["sources"]
            if type(vertex) is not int or not 0 <= vertex < len(positions) or vertex in targets:
                raise ValueError(f"Invalid or duplicate target vertex: {vertex}")
            if not sources or any(
                type(idx) is not int or idx not in source_slots for idx, _ in sources
            ):
                raise ValueError(f"Unknown Tawawa source vertex for target {vertex}")
            weights = np.asarray([weight for _, weight in sources], dtype=np.float64)
            if not np.isfinite(weights).all() or np.any(weights < 0) or weights.sum() > 1.000000001:
                raise ValueError(f"Invalid source weights for target {vertex}")
            slots = [source_slots[idx] for idx, _ in sources]
            mapped[:, vertex] += np.einsum("fvc,v->fc", samples[:, slots], weights) @ axes.T
            targets.add(vertex)
        if not targets:
            raise ValueError("The binding needs at least one mapped target vertex")
        report["binding_sha256"] = hashlib.sha256(raw).hexdigest()
        report["mapped_vertices"] = len(targets)

    with np.errstate(over="ignore"):
        points_f32 = mapped.astype(">f4")
    if not np.isfinite(points_f32).all():
        raise ValueError("Invalid mesh cache point data")
    path = stage / "motion.mdd"
    with path.open("wb") as output:
        output.write(struct.pack(">ii", frames, len(positions)))
        times = (np.arange(1, frames + 1) / report["fps"]).astype(">f4").tobytes()
        output.write(times)
        output.write(points_f32.tobytes())
    raw = path.read_bytes()
    read_frames, read_points = struct.unpack_from(">ii", raw)
    sample_offset = 8 + len(times)
    if (
        (read_frames, read_points) != (frames, len(positions))
        or raw[8:sample_offset] != times
        or not np.array_equal(
            np.frombuffer(raw, dtype=">f4", offset=sample_offset), points_f32.reshape(-1)
        )
    ):
        raise ValueError("Tawawa mesh cache differs after reopening")
    report["mesh_cache"] = {
        "file": path.name,
        "frames": read_frames,
        "points": read_points,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def bake_reference(output, *, preset="walk", frames=60, checkout=None, binding=None):
    """Bake the pinned reference into a fresh directory and return its receipt."""
    node = shutil.which("node")
    if not node:
        raise ValueError("Node.js 22 or later is required for Tawawa")
    if not 1 <= frames <= 600:
        raise ValueError("Choose 1 to 600 frames")
    out = output.absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"Choose a new Tawawa output directory: {out}")
    script = Path(__file__).with_name("scripts") / "tawawa_bake.mjs"
    with TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "take"
        stage.mkdir()
        command = [node, str(script), str(stage), preset, str(frames)]
        if checkout:
            command.append(str(checkout.resolve(strict=True)))
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=390,
            check=False,
        )
        if result.returncode:
            detail = next(
                (line for line in result.stderr.splitlines() if "Error:" in line),
                result.stderr.strip() or str(result.returncode),
            )
            raise ValueError(f"Tawawa solver failed: {detail}")
        report = json.loads(result.stdout)
        write_mesh_cache(stage, report, binding)
        program = verify(report, frames, stage / "displacements.f64le")
        (stage / "checks.lisp").write_text(program, encoding="utf-8")
        (stage / "reference.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        # Reserve the destination before replacing it with the complete take.
        out.mkdir()
        try:
            stage.rename(out)
        except OSError:
            out.rmdir()
            raise
    return report


def bake(args):
    try:
        report = bake_reference(
            args.output,
            preset=args.preset,
            frames=args.frames,
            checkout=args.checkout,
            binding=args.bind,
        )
        print(json.dumps(report, allow_nan=False) if args.json else args.output.absolute())
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        message = json.dumps({"error": str(exc)}) if args.json else f"astrally tawawa-bake: {exc}"
        print(message, file=sys.stderr)
        return 2


def register(commands):
    parser = commands.add_parser("tawawa-bake", help="Bake a verified Tawawa motion reference")
    parser.add_argument("output", type=Path, help="New output directory")
    parser.add_argument("--checkout", type=Path, help="Override with an identical pinned checkout")
    parser.add_argument("--bind", type=Path, help="Map reference displacements to a target mesh")
    parser.add_argument(
        "--adult",
        action="store_true",
        required=True,
        help="Confirm the intended character is an adult",
    )
    parser.add_argument("--preset", choices=("standing", "walk"), default="walk")
    parser.add_argument("--frames", type=int, default=60, help="Number of samples at 60 fps")
    parser.set_defaults(func=bake)
