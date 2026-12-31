"""Lossless film assembly and full decoded frame and clock verification."""

import hashlib
import json
import subprocess
import wave
from fractions import Fraction

from PIL import Image

from . import studio_job


def audio_info(spec):
    if not spec.audio:
        return None
    with wave.open(str(spec.audio.check()), "rb") as stream:
        rate, count = stream.getframerate(), stream.getnframes()
        if (
            stream.getsampwidth() != 2
            or stream.getnchannels() not in (1, 2)
            or count * spec.fps != spec.frames * rate
        ):
            raise ValueError("Provide a full-length mono/stereo 16-bit PCM WAV")
        return dict(
            rate=rate,
            channels=stream.getnchannels(),
            frames=count,
            sha256=hashlib.sha256(stream.readframes(count)).hexdigest(),
        )


def encode(spec, frames, path):
    args = [
        studio_job.binary("ffmpeg"),
        "-nostdin",
        "-v",
        "error",
        "-n",
        "-framerate",
        str(spec.fps),
        "-start_number",
        "1",
        "-i",
        frames / "f%07d.png",
    ]
    if audio_info(spec):
        args.extend(["-i", spec.audio.check(), "-c:a", "pcm_s16le"])
    subprocess.run(
        [*args, "-c:v", "libx264rgb", "-crf", "0", "-pix_fmt", "rgb24", path],
        check=True,
        timeout=3600,
        capture_output=True,
    )


def verify(spec, frames, path, size):
    probe = subprocess.run(
        [
            studio_job.binary("ffprobe"),
            "-v",
            "error",
            "-show_streams",
            "-show_entries",
            "frame=best_effort_timestamp,media_type",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        check=True,
        timeout=300,
    )
    data = json.loads(probe.stdout)
    (video,) = [s for s in data["streams"] if s["codec_type"] == "video"]
    clock = Fraction(video["time_base"])
    pts = [int(f["best_effort_timestamp"]) for f in data["frames"] if f["media_type"] == "video"]
    if (
        len(pts) != spec.frames
        or any(t * clock * spec.fps != i for i, t in enumerate(pts))
        or (video["width"], video["height"]) != tuple(size)
        or Fraction(video["avg_frame_rate"]) != spec.fps
        or int(video["duration_ts"]) * clock * spec.fps != spec.frames
    ):
        raise ValueError("Decoded timing, dimensions or frame coverage differs from the plan")
    audio = audio_info(spec)
    if len(data["streams"]) != (2 if audio else 1):
        raise ValueError("Incorrect stream coverage")
    cmd = [studio_job.binary("ffmpeg"), "-nostdin", "-v", "error", "-xerror", "-i", path]
    if audio:
        (stream,) = [s for s in data["streams"] if s["codec_type"] == "audio"]
        raw = subprocess.run(
            [*cmd, "-map", "0:a:0", "-f", "s16le", "-"],
            capture_output=True,
            check=True,
            timeout=300,
        ).stdout
        if (
            int(stream["sample_rate"]) != audio["rate"]
            or stream["channels"] != audio["channels"]
            or int(stream["start_pts"]) != 0
            or hashlib.sha256(raw).hexdigest() != audio["sha256"]
        ):
            raise ValueError("Decoded audio differs from the locked soundtrack")
    previous = None
    changes = 0
    hashes = []
    with subprocess.Popen(
        [
            *cmd,
            "-map",
            "0:v:0",
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    ) as process:
        try:
            for i in range(1, spec.frames + 1):
                with Image.open(frames / f"f{i:07}.png") as image:
                    expected = image.convert("RGB").tobytes()
                pixels = process.stdout.read(len(expected))
                if pixels != expected:
                    raise ValueError(f"Decoded frame {i} differs from the reopened scene")
                hashes.append(hashlib.sha256(pixels).hexdigest())
                changes += int(previous is not None and previous != pixels)
                previous = pixels
            if process.stdout.read(1) or process.wait(timeout=60):
                raise ValueError("Unexpected decoded video data")
        finally:
            if process.poll() is None:
                process.kill()
    return dict(
        frames=len(hashes),
        fps=spec.fps,
        size=list(size),
        audio=audio,
        changes=changes,
        sha256=hashes,
        lispect=studio_job.prove(spec.frames, len(hashes), 0),
    )


def originals(spec, names):
    """Use the original edit clock at native scale. Never slide a difficult frame."""
    from astrally.reference_video.media import local_input, probe, stream_rgb

    source = local_input(spec.original.check())
    metadata, clock = probe(source)
    if len(clock.pts) != spec.frames + 1 or any(
        (pts - clock.pts[0]) * clock.tick * spec.fps != n for n, pts in enumerate(clock.pts)
    ):
        raise ValueError("Original footage must match the entire pinned edit clock")
    ids = sorted(names, key=names.get)
    images = stream_rgb(source, metadata["video"]["index"], [names[k] - 1 for k in ids])
    yield from zip(ids, images, strict=True)


def compare_original(spec, frames, full, out):
    from PIL import ImageChops

    from astrally.harness.comparison import similarity

    names = {f"f{i:07}": i for i in range(1, spec.frames + 1)} if full else spec.timeline
    scores = {}
    worst = None
    for name, image in originals(spec, names):
        with Image.open(frames / (name + ".png")) as current:
            rgb = current.convert("RGB")
        if rgb.size != image.size:
            raise ValueError("Original video resolution changed")
        scores[name] = max(0, int(similarity(image, rgb, device="cpu") * 1000000))
        if worst is None or scores[name] < scores[worst]:
            worst = name
            pair = (image, rgb)
    if out:
        out.mkdir()
        pair[0].save(out / "original.png")
        pair[1].save(out / "capture.png")
        ImageChops.difference(*pair).save(out / "difference.png")
    return dict(
        scores=scores,
        minimum=scores[worst],
        worst=names[worst],
        original=spec.original.sha256,
        coverage=studio_job.prove(len(names), len(scores), 0),
    )
