"""Build a single-view diagnostic face rig. No training or network access."""

from __future__ import annotations

import base64
import csv
import io
import json
import subprocess
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from PIL import Image, ImageDraw, ImageFilter, ImageOps
from pydantic import Field, FiniteFloat

from astrally.direct.dialogue import Interval
from astrally.movie.project import Record, read_json, sha256

HERE = Path(__file__).parent
BILINEAR = getattr(Image, "Resampling", Image).BILINEAR
EXTENT = getattr(Image, "Transform", Image).EXTENT
Fraction = Annotated[FiniteFloat, Field(gt=0, lt=1)]
Eye = Annotated[list[Fraction], Field(min_length=4, max_length=4)]
CHANNELS = (
    "EyeBlinkLeft",
    "EyeBlinkRight",
    "MouthSmileLeft",
    "MouthSmileRight",
    "JawOpen",
    "MouthPucker",
    "MouthFunnel",
)


class Landmarks(Record):
    image_left: Eye
    image_right: Eye
    mouth: Annotated[list[Fraction], Field(min_length=3, max_length=3)]

    def rig(self, width, height):
        """Rig space uses one interocular distance as its unit. Y points down."""
        left, right = self.image_left, self.image_right
        scale = (right[0] - left[0]) * width
        if scale < 24 or abs(right[1] - left[1]) * height > 0.18 * scale:
            raise ValueError("Use a level frontal face with eyes at least 24 pixels apart")
        cx = (left[0] + right[0]) * width / 2
        cy = (left[1] + right[1]) * height / 2

        def local(box):
            x, y, w, *h = box
            if not w / 2 <= x <= 1 - w / 2 or (h and not h[0] / 2 <= y <= 1 - h[0] / 2):
                raise ValueError("Facial feature outside image")
            return [
                (x * width - cx) / scale,
                (y * height - cy) / scale,
                w * width / scale,
                *((h[0] * height / scale,) if h else ()),
            ]

        eyes = [local(left), local(right)]
        mouth = local(self.mouth)
        if any(not (0.17 <= w <= 0.85 and 0 < h <= w) for _, _, w, h in eyes):
            raise ValueError("Check eye widths and heights")
        if abs(mouth[0]) > 0.3 or not 0.35 <= mouth[1] <= 1.6 or not 0.2 <= mouth[2] <= 1.4:
            raise ValueError("Check mouth position and width for a frontal portrait")
        return (cx, cy, scale), dict(eyes=eyes, mouth=mouth)


class Speech(Record):
    fps: int = Field(gt=0, le=240)
    intervals: list[Interval] = Field(min_length=1, max_length=10000)


def motion(speech=None, capture=None, fps=60):
    if speech and capture:
        raise ValueError("Choose either speech or capture")
    if speech:
        sheet = Speech.model_validate(read_json(speech))
        end = 0
        for row in sheet.intervals:
            if not end <= row.start < row.end <= 1_000_000:
                raise ValueError("Expected ordered, non-overlapping vowel intervals")
            end = row.end
        return dict(kind="vowels", frames=end, **sheet.model_dump(by_alias=True))
    if not capture:
        return dict(kind="study", frames=240, fps=30)
    rows = []
    with capture.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = [key.strip().lower() for key in next(reader, [])]
        if not header or len(header) != len(set(header)):
            raise ValueError("Expected unique CSV column names")
        indices = [header.index(c.lower()) if c.lower() in header else None for c in CHANNELS]
        if not any(i is not None for i in indices):
            raise ValueError("Missing Live Link Face columns such as JawOpen or EyeBlinkLeft")
        for row in reader:
            if len(row) != len(header) or len(rows) >= 36000:
                raise ValueError("Expected rectangular capture up to 36000 frames")
            weights = [float(row[i]) if i is not None else 0 for i in indices]
            if not all(0 <= v <= 1 for v in weights):
                raise ValueError("Capture weights must be in [0, 1]")
            rows.append(weights)
    if not rows or not 1 <= fps <= 240:
        raise ValueError("Expected capture samples and a rate from 1 to 240 fps")
    return dict(kind="capture", frames=len(rows), fps=fps, channels=CHANNELS, rows=rows)


def attach_audio(track, path):
    if track["kind"] == "study":
        raise ValueError("--audio requires --speech or --capture")
    if path.stat().st_size > 32_000_000:
        raise ValueError("Use a WAV file up to 32 MB")
    # Repackage samples only, excluding unrelated metadata from the viewer.
    output = io.BytesIO()
    try:
        with wave.open(str(path), "rb") as source:
            channels, width, rate, frames, *_ = source.getparams()
            if channels not in (1, 2) or width != 2 or not frames or not 8000 <= rate <= 192000:
                raise ValueError("Use 16-bit mono or stereo PCM WAV")
            samples = source.readframes(frames)
            if len(samples) != frames * width * channels:
                raise ValueError("Truncated WAV")
            if frames * track["fps"] <= (track["frames"] - 1) * rate:
                raise ValueError("Audio ends before the last cue or capture frame")
            with wave.open(output, "wb") as dest:
                dest.setparams(source.getparams())
                dest.writeframes(samples)
    except (EOFError, wave.Error) as exc:
        raise ValueError("Unreadable PCM WAV") from exc
    track["frames"] = (frames * track["fps"] + rate - 1) // rate
    track["audio"] = base64.b64encode(output.getvalue()).decode("ascii")


def detect(image, segment):
    if sys.platform != "darwin":
        raise ValueError("Automatic landmarks require macOS. Supply --landmarks FILE")
    with TemporaryDirectory() as directory:
        exe = Path(directory) / "detect"
        source = Path(directory) / "portrait.png"
        mask = Path(directory) / "mask"
        image.save(source)
        try:
            subprocess.run(
                [
                    "/usr/bin/clang",
                    "-fobjc-arc",
                    "-framework",
                    "Foundation",
                    "-framework",
                    "Vision",
                    "-framework",
                    "CoreVideo",
                    HERE / "landmarks.m",
                    "-o",
                    exe,
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            args = [exe, source, mask] if segment else [exe, source]
            result = subprocess.run(args, check=True, capture_output=True, timeout=30)
        except (subprocess.SubprocessError, OSError) as exc:
            detail = (
                exc.stderr.decode(errors="replace") if getattr(exc, "stderr", None) else str(exc)
            )
            raise ValueError(f"Vision failed. Supply --landmarks FILE. {detail.strip()}") from exc
        data = json.loads(result.stdout)
        size = data.pop("matte", None)
        marks = Landmarks.model_validate(data)
        if size:
            matte = Image.frombytes("L", tuple(size), mask.read_bytes())
            features = [marks.image_left, marks.image_right, marks.mouth]
            if all(
                matte.getpixel((int(x * size[0]), int(y * size[1]))) > 128 for x, y, *_ in features
            ):
                image.putalpha(matte.resize(image.size, BILINEAR))
        return marks


def remove_backdrop(image):
    """Remove only border-connected pixels near the top left corner color."""
    import numpy as np

    small = image.copy()
    small.thumbnail((1024, 1024))
    rgb = np.asarray(small)[:, :, :3].astype(np.int16)
    similar = np.max(abs(rgb - rgb[0, 0]), axis=2) <= 32
    field = ImageOps.expand(Image.fromarray(similar.astype(np.uint8)), border=1, fill=1)
    ImageDraw.floodfill(field, (0, 0), 2)
    keep = np.asarray(field)[1:-1, 1:-1] != 2
    # Contract the edge by one sample to avoid lifting JPEG halos into 3D.
    solid = Image.fromarray(keep.astype(np.uint8) * 255).filter(ImageFilter.MinFilter(3))
    mask = solid.resize(image.size, BILINEAR)
    image.putalpha(mask)


def cloud(image, marks, resolution):
    """Sample a curved surface and generate separate oral cavity and lid geometry."""
    import numpy as np

    (cx, cy, unit), rig = marks.rig(*image.size)
    mx, my, mw = rig["mouth"]
    span = max(4.0, 2 * (my + 0.95))
    mid = my * 0.21
    step = span / resolution
    half = unit * span / 2
    box = (cx - half, cy + mid * unit - half, cx + half, cy + mid * unit + half)
    pixels = np.asarray(image.transform((resolution, resolution), EXTENT, box, BILINEAR))
    axis = (np.arange(resolution) + 0.5) * step - span / 2
    x, y = np.meshgrid(axis, axis + mid)

    # A shallow cranium, nose bridge and tip. All depths are inferred.
    def surface(x, y):
        radius = (x / 1.48) ** 2 + ((y - 0.1) / 1.98) ** 2
        skull = 0.91 * np.sqrt(np.maximum(0.04, 1 - 0.92 * radius))
        bridge = np.exp(-(((x - mx) / 0.19) ** 2) - ((y - 0.36 * my) / 0.41) ** 2)
        tip = np.exp(-(((x - mx) / 0.23) ** 2) - ((y - 0.64 * my) / 0.18) ** 2)
        return skull + 0.13 * bridge + 0.17 * tip

    chunks = []
    counts = {}

    def add(name, x, y, z, rgba):
        # Signed little-endian XYZ in 1/8192 eye units, then straight RGBA8.
        xyz = np.stack(np.broadcast_arrays(x, y, z), axis=-1).reshape(-1, 3)
        record = np.empty((len(xyz), 10), dtype=np.uint8)
        record[:, :6] = np.rint(xyz * 8192).astype("<i2").view(np.uint8)
        record[:, 6:] = rgba.reshape(-1, 4)
        counts[name] = len(record)
        chunks.append(record.tobytes())

    # The interior stays behind the split lip seam. Teeth and tongue are inferred.
    inside = (abs(x - mx) < mw * 0.59) & (abs(y - my) < mw * 0.43)
    if np.any(pixels[inside, 3] < 192):
        raise ValueError("Mouth area must be visible and opaque. Check landmarks or alpha")
    u, v = x[inside], y[inside]
    oral = np.full((len(u), 4), [50, 17, 26, 255], dtype=np.uint8)
    across = (u - mx) / mw
    line = my + mw * (0.04 - 0.27 * across**2)
    oral[(v > my - mw * 0.12) & (v < line), :3] = [221, 201, 184]
    oral[v > my + mw * (0.18 + 0.34 * across**2), :3] = [144, 59, 72]
    shade = np.clip(1 - 2.6 * across**2 - 3 * ((v - my) / mw) ** 2, 0.36, 1)
    oral[:, :3] = oral[:, :3] * shade[:, None]
    add("interior", u, v, surface(u, v) - 0.055, oral)

    valid = pixels[:, :, 3] > 0
    if not valid.any():
        raise ValueError("Empty face crop")
    add("surface", x[valid], y[valid], surface(x[valid], y[valid]), pixels[valid])
    for index, (ex, ey, ew, eh) in enumerate(rig["eyes"]):
        if eh < 0.15 * ew:
            counts[f"lid{index}"] = 0
            continue
        # Construct closed lids with their own skin and lash samples. The eye
        # underneath remains stationary as the lids cover it.
        rx, ry = 0.59 * ew, 0.68 * eh
        area = ((x - ex) / rx) ** 2 + ((y - ey) / ry) ** 2 < 1
        if np.any(pixels[area, 3] < 192):
            raise ValueError("Eye area must be visible and opaque. Check landmarks or alpha")
        u, v = x[area], y[area]
        strip = (abs(x - ex) < ew * 0.38) & valid
        above = strip & (abs(y - ey + ry * 1.05) < 0.035)
        below = strip & (abs(y - ey - ry * 1.05) < 0.035)
        if not above.any() or not below.any() or not area.any():
            raise ValueError("Missing skin around eye. Check landmarks or alpha")
        upper = np.median(pixels[above], axis=0)
        lower = np.median(pixels[below], axis=0)
        blend = ((v - ey) / ry * 0.5 + 0.5)[:, None] ** 2
        lid = upper * (1 - blend) + lower * blend
        edge = ((u - ex) / rx) ** 2 + ((v - ey) / ry) ** 2
        lid[:, 3] *= np.clip((1 - edge) * 4, 0, 1)
        arc = ey + ry * (0.22 - 0.39 * ((u - ex) / rx) ** 2)
        lash = abs(v - arc) <= max(step * 0.68, 0.014)
        lid[lash, :3] *= [0.29, 0.18, 0.23]
        add(f"lid{index}", u, v, surface(u, v) + 0.023, lid)
    return dict(
        **rig,
        counts=counts,
        span=span,
        mid=mid,
        step=step,
        splats=base64.b64encode(b"".join(chunks)).decode("ascii"),
    )


def build(
    source, output, *, landmarks=None, resolution=400, plain_background=False, audio=None, **options
):
    if output.suffix.lower() != ".html" or not 128 <= resolution <= 512:
        raise ValueError("Use a new .html output and resolution 128–512")
    if output.exists():
        raise ValueError(f"Output already exists: {output}")
    track = motion(**options)
    if audio:
        attach_audio(track, audio)
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGBA")
    has_alpha = image.getextrema()[3][0] < 255
    if plain_background and not has_alpha:
        remove_backdrop(image)
    if landmarks:
        marks = Landmarks.model_validate(read_json(landmarks))
    else:
        marks = detect(image, not (plain_background or has_alpha))
    model = cloud(image, marks, resolution)
    info = dict(
        version="astrally.face-avatar/1",
        diagnostic_only=True,
        source_sha256=sha256(source),
        landmarks=marks.model_dump(),
        detection="manual" if landmarks else "vision",
        foreground=image.getextrema()[3][0] < 255,
        depth="inferred",
        points=sum(model["counts"].values()),
        motion=track["kind"],
        audio=bool(audio),
    )
    # No paths or arbitrary text from the input enter the viewer.
    data = json.dumps(
        dict(info=info, model=model, track=track), separators=(",", ":"), allow_nan=False
    ).replace("<", r"\u003c")
    html = (HERE / "avatar.html").read_text(encoding="utf-8").replace("__AVATAR__", data)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(html)
    return dict(**info, output=str(output), bytes=output.stat().st_size)


def command(args):
    try:
        report = build(
            args.image,
            args.output,
            landmarks=args.landmarks,
            resolution=args.resolution,
            plain_background=args.plain_background,
            speech=args.speech,
            audio=args.audio,
            capture=args.capture,
            fps=args.fps,
        )
    except (ValueError, OSError, csv.Error, Image.DecompressionBombError) as exc:
        print(json.dumps({"error": str(exc)}) if args.json else str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report))
    elif not args.quiet:
        print(f"Diagnostic viewer: {args.output} ({report['points']} splats, inferred depth)")
    return 0


def register(commands):
    parser = commands.add_parser(
        "face-avatar", help="Build a local single-portrait splat rig study"
    )
    parser.add_argument("image", type=Path, help="Level frontal portrait, open eyes, closed lips")
    parser.add_argument(
        "-o", "--output", required=True, type=Path, help="New standalone .html file"
    )
    parser.add_argument(
        "--landmarks", type=Path, help="Normalized eye and lip JSON instead of Vision"
    )
    parser.add_argument("--resolution", type=int, default=400, help="Grid width, 128–512")
    parser.add_argument(
        "--plain-background",
        action="store_true",
        help="Remove a uniform backdrop matching the top left corner",
    )
    clip = parser.add_mutually_exclusive_group()
    clip.add_argument("--speech", type=Path, help="Timed vowel intervals JSON")
    clip.add_argument("--capture", type=Path, help="Live Link Face coefficient CSV")
    parser.add_argument("--audio", type=Path, help="16-bit PCM WAV for timed speech or capture")
    parser.add_argument("--fps", type=int, default=60, help="CSV sample rate (default 60)")
    parser.set_defaults(func=command)
