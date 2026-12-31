"""Measure whether fresh Codex reviewers locate a hidden temporal defect on real footage."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from astrally.movie.project import sha256
from astrally.production import ai_team, live_sessions, retired, studio_adapter, studio_job
from astrally.reference_video.media import local_input, probe


def review(folder, role):
    images = studio_adapter.motion_images(folder)
    result = ai_team.ask(
        role,
        "Blind temporal audit of a single dialogue shot. Inspect the entire sequence in order. "
        "The head turns continuously with independently animated eyes, mouth and hair. "
        "Check identity across profiles, abrupt jumps, occlusion and frozen stretches. "
        "Distinguish natural easing and short intentional holds from a sustained freeze followed "
        "by a discontinuity. Do not assume a defect exists. Give visible reasons. If a clear "
        "freeze exists give its longest inclusive 1-based range. Use 0,0 if absent.",
        dict(fps=60, frames=240),
        images,
        ai_team._object(
            dict(
                first={"type": "integer"},
                last={"type": "integer"},
                observation=ai_team.TEXT,
                decision=ai_team.VERDICT,
            )
        ),
    )
    return result


def run(source):
    retired.check(sha256(source))
    data, clock = probe(local_input(source))
    if data["decoded_frames"] != 240 or clock.seconds(-1) != 4:
        raise ValueError("Use the supplied 4-second, 60 fps reference")
    report = {"source_sha256": sha256(source), "calls": [], "cases": {}}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        frames = root / "work/frames"
        frames.mkdir(parents=True)
        shutil.copyfile(source, root / "work/cut.mov")
        subprocess.run(
            [
                studio_job.binary("ffmpeg"),
                "-v",
                "error",
                "-nostdin",
                "-i",
                source,
                "-fps_mode",
                "passthrough",
                frames / "f%07d.png",
            ],
            check=True,
        )
        for case, role in [("original", "inspector"), ("interrupted", "reviewer")]:
            if case == "interrupted":
                for i in range(108, 131):
                    shutil.copyfile(frames / "f0000107.png", frames / f"f{i:07}.png")
            with live_sessions.collect() as calls:
                answer = review(root, role)
            report["calls"].extend(calls)
            report["cases"][case] = answer
    live_sessions.check(report["calls"], ["inspector", "reviewer"])
    bad = report["cases"]["interrupted"]
    report["localized"] = (
        bad["decision"] == "revise" and abs(bad["first"] - 107) <= 3 and abs(bad["last"] - 130) <= 3
    )
    report["control_clear"] = report["cases"]["original"]["first"] == 0
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.source.resolve(strict=True)), ensure_ascii=False, indent=2))
