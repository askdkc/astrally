"""Encode only from retained EXR masters. Inspect the full decoded picture and clock."""

import hashlib
import json
import subprocess
import wave
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from astrally.movie.project import read_json, sha256

from .cel_guard import check_delivery
from .composite import display, read
from .profiles import PROFILES
from .storage import new_take, write


def checked(take):
    report = read_json(take / "report.json")
    if report["version"] != "astrally.finish/1" or report["proxy"] or report["unexpected"]:
        raise ValueError("Resolve flagged frames and use a full-resolution finish take")
    required = {"source.json", "frames.json", "mix.wav", "edit.otio"}
    required.update(f"master/frame-{i:06}.exr" for i in range(report["frames"]))
    required.update(f"{stem}.wav" for stem in report["audio"]["stems"])
    source = read_json(take / "source.json")
    if source.get("titles"):
        required.update({"subtitles.srt", "subtitles.ass", "subtitles.vtt"})
    if required - report["outputs"].keys():
        raise ValueError("Missing delivery assets")
    for name, record in report["outputs"].items():
        path = take / name
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(take.resolve())
            or sha256(path) != record["sha256"]
        ):
            raise ValueError(f"Changed master dependency {name}")
    check_delivery(take, source, report)
    if "subtitles.srt" in required:
        check_subtitles(take)
    report["black_frames"] = [
        x["frame"] for x in json.loads((take / "frames.json").read_bytes()) if x["black"]
    ]
    pcm = hashlib.sha256()
    with wave.open(str(take / "mix.wav"), "rb") as mix:
        while block := mix.readframes(48000):
            pcm.update(block)
    report["pcm_sha256"] = pcm.hexdigest()
    return report


def check_subtitles(take):
    titles = sorted(read_json(take / "source.json")["titles"], key=lambda t: t["start"])
    fps = Fraction(read_json(take / "source.json")["fps"])
    for ext, fmt, rate in [("srt", "srt", 1000), ("vtt", "webvtt", 1000), ("ass", "ass", 100)]:
        data = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-f",
                    fmt,
                    "-show_entries",
                    "packet=pts,duration,size:stream=time_base",
                    "-of",
                    "json",
                    str((take / f"subtitles.{ext}").resolve()),
                ]
            )
        )
        tick = Fraction(data["streams"][0]["time_base"])
        for packet, t in zip(data["packets"], titles, strict=True):
            a, b = (round(t[key] * rate / fps) for key in ("start", "end"))
            if (
                int(packet["size"]) <= 0
                or packet["pts"] * tick != Fraction(a, rate)
                or packet["duration"] * tick != Fraction(b - a, rate)
            ):
                raise ValueError(f"Wrong {ext} subtitle timing")


def encode(take, dest, job, p, hardware):
    w, h = job["size"]
    archive = p.codec == "ffv1"
    web = p.ext == "mp4"
    audio = ["-c:a", "aac", "-b:a", "320k"] if web else ["-c:a", "pcm_s24le"]
    codec = [p.encoder, *p.options.split()]
    if hardware:
        if p.codec not in ("h264", "hevc"):
            raise ValueError("VideoToolbox is available here for H.264 or HEVC")
        codec = [p.codec + "_videotoolbox", "-allow_sw", "0", "-q:v", "80"]
        if p.codec == "hevc":
            codec += ["-profile:v", "main10", "-tag:v", "hvc1"]
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-n",
        "-f",
        "rawvideo",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "iec61966-2-1",
        "-colorspace",
        "rgb",
        "-pixel_format",
        "rgba64le",
        "-video_size",
        f"{w}x{h}",
        "-framerate",
        job["fps"],
        "-i",
        "pipe:0",
        "-f",
        "wav",
        "-i",
        str((take / "mix.wav").resolve()),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        *codec,
        "-threads:v",
        "4",
        "-pix_fmt",
        p.pixel,
        "-color_primaries",
        "bt709",
        "-color_trc",
        "iec61966-2-1",
        "-colorspace",
        "rgb" if archive else "bt709",
        "-color_range",
        "pc" if archive else "tv",
    ]
    scale = (
        ""
        if archive
        else "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,"
    )
    args += ["-vf", scale + "setparams=color_primaries=bt709:color_trc=iec61966-2-1"]
    if web:
        args += ["-movflags", "+faststart"]
    args += [*audio, str(dest.resolve())]
    hashes = []
    with subprocess.Popen(args, stdin=subprocess.PIPE) as process:
        try:
            for i in range(job["frames"]):
                data = raw(take, i, w, h, p.alpha)
                hashes.append(hashlib.sha256(data).hexdigest())
                process.stdin.write(data)
        finally:
            process.stdin.close()
        if process.wait():
            raise ValueError(f"{p.encoder} failed")
    return hashes


def inspect(path, job, p, hashes):
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_entries",
                "frame=media_type,best_effort_timestamp,nb_samples",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    video, audio = info["streams"]
    fps = Fraction(job["fps"])
    expected = "aac" if p.ext == "mp4" else "pcm_s24le"
    accepted = {p.pixel}
    if p.codec == "prores":
        accepted.add(p.pixel.replace("10", "12"))
    if (
        video["codec_name"] != p.codec
        or (p.profile and video.get("profile") != p.profile)
        or video.get("color_range") != ("pc" if p.codec == "ffv1" else "tv")
        or [video["width"], video["height"]] != job["size"]
        or video["pix_fmt"] not in accepted
        or Fraction(video["avg_frame_rate"]) != fps
        or video.get("color_primaries") != "bt709"
        or video.get("color_transfer") != "iec61966-2-1"
        or video.get("color_space") != ("gbr" if p.codec == "ffv1" else "bt709")
        or audio["codec_name"] != expected
        or audio["sample_rate"] != "48000"
        or audio["channels"] != 2
    ):
        raise ValueError(f"Bad output format {video} {audio}")
    frames = samples = 0
    for f in info["frames"]:
        pic = f["media_type"] == "video"
        tick = Fraction((video if pic else audio)["time_base"])
        time = f["best_effort_timestamp"] * tick
        if abs(time - (frames / fps if pic else Fraction(samples, 48000))) > tick / 2:
            raise ValueError(f"Discontinuous output clock at {time}")
        if pic:
            frames += 1
        else:
            samples += f["nb_samples"]
    padding = samples - job["audio"]["samples"]
    if frames != job["frames"] or not 0 <= padding <= (1023 if expected == "aac" else 0):
        raise ValueError(f"Decoded length mismatch {frames} frames, {padding} extra samples")
    # A second strict decode catches packets that ffprobe can skip or conceal.
    with TemporaryDirectory() as folder:
        audio_hash = Path(folder) / "audio.sha256"
        strict_decode(path, job, p, hashes, audio_hash)
        if (
            expected == "pcm_s24le"
            and audio_hash.read_text().strip() != "SHA256=" + job["pcm_sha256"]
        ):
            raise ValueError("Decoded PCM does not match the original mix")
    return dict(
        codec=p.codec,
        frames=frames,
        fps=str(fps),
        pixel=video["pix_fmt"],
        profile=video.get("profile"),
        audio=expected,
        samples=samples,
        padding=padding,
        sha256=sha256(path),
    )


def strict_decode(path, job, p, hashes, audio_hash):
    w, h = job["size"]
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-i",
        str(path),
        "-map",
        "0:a",
        "-f",
        "hash",
        "-c:a",
        "pcm_s24le",
        "-hash",
        "sha256",
        str(audio_hash),
        "-map",
        "0:v",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgba64le",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        previous = None
        try:
            for i, digest in enumerate(hashes):
                data = proc.stdout.read(w * h * 8)
                if len(data) != w * h * 8:
                    raise ValueError(f"Incomplete frame {i}")
                actual = hashlib.sha256(data).hexdigest()
                if p.codec == "ffv1" and actual != digest:
                    raise ValueError(f"Lossless mismatch {i}")
                if previous == actual and hashes[i - 1] != digest:
                    raise ValueError(f"Unexpected decoded hold {i}")
                if (
                    i not in job["black_frames"]
                    and not np.frombuffer(data, "<u2").reshape(-1, 4)[:, :3].any()
                ):
                    raise ValueError(f"Unexpected decoded black {i}")
                previous = actual
            if proc.stdout.read(1) or proc.wait():
                raise ValueError("Strict decode failed")
        finally:
            if proc.poll() is None:
                proc.kill()


def candidate(take, out, profiles, hardware=False):
    from astrally.production.gates import guard_work

    approval = guard_work(take, out, stage=11)
    if approval:
        approved_master(take, approval["files"][10])
    start = perf_counter()
    job = checked(take)
    with new_take(out) as work:
        checks = {}
        for key in dict.fromkeys(profiles):
            p = PROFILES[key]
            dest = work / f"{key}.{p.ext}"
            hashes = encode(take, dest, job, p, hardware)
            checks[key] = inspect(dest, job, p, hashes)
        if checked(take)["outputs"] != job["outputs"]:
            raise ValueError("Master changed during encode")
        result = dict(
            master=sha256(take / "report.json"),
            profiles=checks,
            hardware=hardware,
            seconds=perf_counter() - start,
            review="pending",
            certified=False,
        )
        write(work / "report.json", result)
    return result


def raw(take, i, w, h, alpha):
    frame = read(take / f"master/frame-{i:06}.exr")
    if frame.shape != (h, w, 4) or not np.isfinite(frame).all():
        raise ValueError(f"Invalid master frame {i}")
    if not alpha and np.any(frame[..., 3] != 1):
        raise ValueError("Composite over an opaque background before encoding")
    if frame.min() < 0 or frame.max() > 1:
        raise ValueError(f"Grade frame {i} into SDR range before encoding")
    frame[..., :3] = display(frame[..., :3])
    data = np.rint(frame * 65535).astype("<u2").tobytes()
    return data


def verify(take, package):
    receipt = read_json(package / "report.json")
    if receipt.get("certified") is True or receipt.get("review") == "approved":
        _, approved = _approved_package(take)
        if receipt != approved:
            raise ValueError("Delivery differs from the approved production package")
        result = _verify_bytes(take, package, receipt)
        result.update(
            certified=True, review="approved", production_receipt=approved["production_receipt"]
        )
        return result
    return verify_candidate(take, package)


def verify_candidate(take, package):
    receipt = read_json(package / "report.json")
    if receipt.get("certified", False) is not False or receipt.get("review") != "pending":
        raise ValueError("Use an original review candidate for stage 12")
    return _verify_bytes(take, package, receipt)


def _verify_bytes(take, package, receipt):
    job = checked(take)
    if receipt["master"] != sha256(take / "report.json") or not receipt["profiles"]:
        raise ValueError("Missing profiles or wrong master")
    hashes = [
        hashlib.sha256(raw(take, i, *job["size"], True)).hexdigest() for i in range(job["frames"])
    ]
    results = {}
    for name, record in receipt["profiles"].items():
        p = PROFILES[name]
        path = (package / f"{name}.{p.ext}").resolve()
        if not path.is_relative_to(package.resolve()) or sha256(path) != record["sha256"]:
            raise ValueError(f"Changed delivery {name}")
        results[name] = inspect(path, job, p, hashes)
        if results[name]["sha256"] != record["sha256"]:
            raise ValueError(f"Changed during inspection: {name}")
    return dict(profiles=results, review="pending")


def approved_inputs(inputs, approved):
    """Allow pinned inputs and newly rendered frames of the pre-approved shot."""
    from astrally.direct import shot

    known = set(approved.values())
    checked_takes = {}
    for name, digest in inputs.items():
        path = Path(name)
        if sha256(path) != digest:
            raise ValueError("Changed master dependency")
        if digest in known:
            continue
        if "render_recipe" not in approved or path.parent.name != "blender":
            raise ValueError("Unapproved master dependency")
        folder = path.parent.parent
        if folder not in checked_takes:
            recipe, report = shot.verify(folder)
            if (
                not isinstance(recipe.source, shot.Blend)
                or recipe.source.scene.sha256 != approved["source"]
                or read_json(folder / "job.json")["sha256"] != approved["render_recipe"]
            ):
                raise ValueError("Unapproved shot in finish")
            checked_takes[folder] = report["files"]
        if path.suffix != ".png" or checked_takes[folder].get(f"blender/{path.name}") != digest:
            raise ValueError("Unverified frame in finish")


def approved_master(take, approved):
    job = checked(take)
    if sha256(take / "source.json") != approved["recipe"]:
        # source.json can have different formatting from the original authored edit.
        recipes = [Path(p) for p, pin in job["inputs"].items() if pin == approved["recipe"]]
        if not recipes or read_json(recipes[0]) != read_json(take / "source.json"):
            raise ValueError("Wrong production master recipe")
    approved_inputs(job["inputs"], approved)


def _approved_package(take):
    from astrally.production.gates import local, project_root, require

    root = project_root(take)
    cert = require(take, 13, bindings={(12, "master"): sha256(take / "report.json")})
    pin = cert["files"][12]["package"]
    report = local(root, read_json(root / "gates/12.json")["files"]["package"])
    if sha256(report) != pin:
        raise ValueError("Candidate report changed")
    package = read_json(report)
    if sha256(report) != pin:
        raise ValueError("Candidate report changed during publication")
    return report, dict(
        package, certified=True, review="approved", production_receipt=cert["receipt_sha256"]
    )


def run(take, out, profiles, hardware=False):
    """Publish only the exact candidate encodes inspected by the reviewers."""
    import shutil

    report, package = _approved_package(take)
    if set(profiles) != package["profiles"].keys() or hardware != package["hardware"]:
        raise ValueError("Deliver the approved candidate profiles and encoding configuration")
    with new_take(out) as work:
        for name, row in package["profiles"].items():
            filename = f"{name}.{PROFILES[name].ext}"
            shutil.copyfile(report.parent / filename, work / filename)
            if sha256(work / filename) != row["sha256"]:
                raise ValueError("Changed candidate during publication")
        write(work / "report.json", package)
        _verify_bytes(take, work, package)
    return package
