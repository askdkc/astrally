"""Stage gait-motion-lab references with continuous root travel and an aligned cue sheet."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

DATA = Path(__file__).with_name("data")
SHA256 = "6a862fee2d518982f3d6c33046ebed1c3567acbff8534edbd914d9abcad217e9"
CLIPS = tuple(
    f"{profile}_{mode}"
    for profile in ("F01", "P10", "G02", "P05", "P06")
    for mode in ("walk", "run")
)


def _world_sample(sample: dict, advance: float) -> dict:
    """Convert left/up/forward to right/forward/up. Only positions accumulate travel."""
    result = {}
    for key, value in sample.items():
        if isinstance(value, dict):
            value = _world_sample(value, advance)
        elif value is not None and key.endswith(("_m", "_n")):
            x, y, z = value
            value = [-x, z + advance if key.endswith("_m") else z, y]
        result[key] = value
    return result


def stage(out: Path, clip: str, cycles: int = 1) -> dict:
    """Write a new reference only. No target rig, shot or approval is changed."""
    if clip not in CLIPS:
        raise ValueError(f"Choose a gait clip from {', '.join(CLIPS)}")
    if type(cycles) is not int or not 1 <= cycles <= 32:
        raise ValueError("Expected 1..32 complete strides")
    raw = gzip.decompress((DATA / "gait.json.gz").read_bytes())
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Gait data does not match the bundled revision")
    bundle = json.loads(raw)
    source = bundle["clips"][clip]
    fps = source["fps"]
    stride = len(source["rows"])
    count = cycles * stride
    lines = [source["hierarchy"], "MOTION", f"Frames: {count}", f"Frame Time: {1 / fps}"]
    frames = []
    for i in range(count):
        phase = i % stride
        time = i / fps
        advance = time * source["speed_m_s"]
        # Preserve the entire local pose and fore/aft variation in the BVH's native basis.
        x, y, z, angles = source["rows"][phase].split(" ", 3)
        lines.append(f"{x} {y} {float(z) + 100 * advance:.10f} {angles}")
        cues = _world_sample(source["samples"][phase], advance)
        frames.append(dict(frame=i, time_s=time, stride_frame=phase, **cues))

    bvh = ("\n".join(lines) + "\n").encode("ascii")
    summary = dict(
        version="astrally.gait-reference/1",
        source=bundle["source"],
        clip=clip,
        status="synthetic_reference",
        artistic_approval=False,
        mechanics="estimated on detailed source skeleton",
        fps=fps,
        frame_count=count,
        stride_frames=stride,
        cycles=cycles,
        speed_m_s=source["speed_m_s"],
        step_cm=source["step_cm"],
        mass_kg=source["mass_kg"],
        gravity_m_s2=[0, 0, -9.80665],
        coordinates="world-m-z-up",
        bvh="motion.bvh",
        bvh_coordinates="cm, +X left, +Y up, +Z forward, world travel",
        heel_cm=source["heel_cm"],
        bvh_sha256=hashlib.sha256(bvh).hexdigest(),
    )
    sheet = json.dumps(dict(**summary, frames=frames), allow_nan=False, indent=2)
    license_text = (DATA / "gait-LICENSE").read_bytes()
    out.mkdir(parents=True, exist_ok=False)
    (out / "gait-LICENSE").write_bytes(license_text)
    (out / "motion.bvh").write_bytes(bvh)
    (out / "reference.json").write_text(sheet + "\n", encoding="utf-8")
    return dict(**summary, out=str(out))
