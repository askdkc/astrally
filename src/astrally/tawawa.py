"""Bake and verify a fixed-step Tawawa reference clip on the upstream mesh."""

import hashlib
import json
import shutil
import statistics
import subprocess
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
"""
    report.update(
        fresh_solve_median_ns=solve_ns,
        warm_file_replay_median_ns=replay_ns,
        warm_file_replay_speedup=solve_ns / replay_ns,
        warm_file_replay_reached_500x=reached_target,
        lispect=verify_program(program, 4, subject="Tawawa reference cache"),
    )
    return program


def bake(args):
    try:
        node = shutil.which("node")
        if not node:
            raise ValueError("Node.js 22 or later is required for Tawawa")
        if not 1 <= args.frames <= 600:
            raise ValueError("Choose 1 to 600 frames")
        checkout = args.checkout.resolve(strict=True)
        out = args.output.absolute()
        if out.exists() or out.is_symlink():
            raise FileExistsError(f"Choose a new Tawawa output directory: {out}")
        script = Path(__file__).with_name("scripts") / "tawawa_bake.mjs"
        with TemporaryDirectory(dir=out.parent) as temp:
            stage = Path(temp) / "take"
            stage.mkdir()
            result = subprocess.run(
                [node, str(script), str(checkout), str(stage), args.preset, str(args.frames)],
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
            program = verify(report, args.frames, stage / "displacements.f64le")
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
        print(json.dumps(report, allow_nan=False) if args.json else out)
        return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        import sys

        message = json.dumps({"error": str(exc)}) if args.json else f"astrally tawawa-bake: {exc}"
        print(message, file=sys.stderr)
        return 2


def register(commands):
    parser = commands.add_parser("tawawa-bake", help="Bake a verified Tawawa motion reference")
    parser.add_argument("checkout", type=Path, help="Pinned local Tawawa Engine checkout")
    parser.add_argument("output", type=Path, help="New output directory")
    parser.add_argument(
        "--adult",
        action="store_true",
        required=True,
        help="Confirm the intended character is an adult",
    )
    parser.add_argument("--preset", choices=("standing", "walk"), default="walk")
    parser.add_argument("--frames", type=int, default=60, help="Number of samples at 60 fps")
    parser.set_defaults(func=bake)
