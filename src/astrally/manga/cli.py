"""Local model commands. No implicit model installation or remote inference."""

import json
import sys
from pathlib import Path
from time import perf_counter

from .models import FILES, pinned, setup


def register(commands):
    group = commands.add_parser("manga", help="Prepare local drawing guides and review candidates")
    group.set_defaults(func=dispatch)
    sub = group.add_subparsers(dest="task", required=True)
    install = sub.add_parser("setup", help="Fetch selected checksum-pinned weights")
    install.add_argument("models", nargs="+", choices=sorted(FILES))
    for name, help_text in (
        ("sketch", "Extract a registered Anime2Sketch ink guide"),
        ("anime4k", "2x Anime4K CNN M preview"),
        ("cugan", "2x Real-CUGAN no-denoise still"),
        ("lama", "Estimate missing background inside a binary mask"),
        ("ocr", "Check a Japanese title or bubble"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("out", type=Path, help="New output directory")
        if name in ("sketch", "anime4k", "ocr"):
            cmd.add_argument("--device", choices=("cpu", "mps"), default="cpu")
        if name == "lama":
            cmd.add_argument("--mask", type=Path, required=True)
        if name in ("lama", "anime4k", "cugan"):
            cmd.add_argument("--protect", type=Path, help="Binary source-resolution keep mask")
        if name in ("anime4k", "cugan"):
            cmd.add_argument("--protect-resize", choices=("lanczos", "sr-lut"))
        if name == "ocr":
            cmd.add_argument("--box", type=int, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
            cmd.add_argument("--expected")


def _read(path, modes):
    from PIL import Image

    with Image.open(path) as im:
        if (
            im.mode not in modes
            or im.width * im.height > 4096**2
            or getattr(im, "is_animated", False)
            or im.getexif().get(274, 1) != 1
            or "transparency" in im.info
        ):
            raise ValueError(f"Expected oriented single 8-bit {modes} still up to 16 MP")
        return im.copy()


def _matte(path, size):
    import numpy as np

    plane = _read(path, ("L",))
    data = np.asarray(plane)
    if plane.size != size or np.any((data != 0) & (data != 255)):
        raise ValueError("Use aligned binary 0/255 masks")
    return data


def _protect(image, result, protect, mode, report):
    import numpy as np
    from PIL import Image

    from astrally.direct.manga import repair

    guard = np.asarray(Image.fromarray(protect).resize(result.size, Image.Resampling.NEAREST))
    if mode == "sr-lut":
        from astrally.direct.manga import half_rgb
        from astrally.production.upscale import DIGEST, Upscaler

        engine = Upscaler("cpu")
        raw = engine.infer(np.asarray(image))
        baseline = half_rgb(raw)
        if baseline is None:
            baseline = np.asarray(
                Image.fromarray(raw).resize(result.size, Image.Resampling.LANCZOS)
            )
        report["models"]["sr-lut"] = DIGEST
    else:
        baseline = np.asarray(image.resize(result.size, Image.Resampling.LANCZOS))
    pixels = repair(baseline, np.asarray(result), 255 - guard, guard)
    report["protected_resize"] = mode or "lanczos"
    return Image.fromarray(pixels)


def _candidate(args, image, report):
    import numpy as np

    from . import inference, lines

    kind, device = args.task, report["device"]
    if kind == "sketch":
        result = lines.sketch(image, device)
    elif kind == "lama":
        mask = _matte(args.mask, image.size)
        guard = _matte(args.protect, image.size) if args.protect else np.zeros_like(mask)
        result = inference.lama(image, mask, guard)
        report["estimated_background"] = True
    else:
        if args.protect_resize and not args.protect:
            raise ValueError("--protect-resize needs --protect")
        protect = _matte(args.protect, image.size) if args.protect else None
        result = lines.anime4k(image, device) if kind == "anime4k" else inference.cugan(image)
        if result.size != (2 * image.width, 2 * image.height):
            raise ValueError("Unexpected enlargement dimensions")
        if protect is not None:
            result = _protect(image, result, protect, args.protect_resize, report)
        report["native_detail"] = False
    return result


def run(args):
    from PIL import Image

    from astrally.finish.storage import new_take, write
    from astrally.movie.project import sha256

    from . import inference

    start = perf_counter()
    kind = args.task
    device = getattr(args, "device", "cpu")
    with new_take(args.out) as work:
        paths = {
            k: getattr(args, k) for k in ("source", "mask", "protect") if getattr(args, k, None)
        }
        inputs = {k: sha256(p) for k, p in paths.items()}

        image = _read(args.source, ("RGB", "RGBA", "L") if kind == "sketch" else ("RGB", "L"))
        if kind != "sketch":
            image = image.convert("RGB")
        report = dict(
            version="astrally.manga/1",
            task=kind,
            review="pending",
            device=device,
            models={p.name: d for p, d, _ in pinned(kind)},
            inputs=inputs,
            size=list(image.size),
        )
        if device == "mps":
            import torch

            if not torch.backends.mps.is_available():
                raise ValueError("Metal unavailable for PyTorch")
        if kind == "ocr":
            x, y, r, b = args.box or (0, 0, *image.size)
            if not (0 <= x < r <= image.width and 0 <= y < b <= image.height):
                raise ValueError("Invalid text box")
            text = inference.ocr(image.crop((x, y, r, b)), device)
            report.update(text=text, box=[x, y, r, b], normalized=inference.normalize(text))
            if args.expected is not None:
                report.update(
                    expected=args.expected,
                    match=report["normalized"] == inference.normalize(args.expected),
                )
        else:
            result = _candidate(args, image, report)
            dest = work / ("ink.png" if kind == "sketch" else "candidate.png")
            opts = {} if kind == "sketch" else dict(icc_profile=image.info.get("icc_profile"))
            result.save(dest, compress_level=1, **opts)
            with Image.open(dest) as check:
                if (
                    check.mode != result.mode
                    or check.size != result.size
                    or check.tobytes() != result.tobytes()
                ):
                    raise ValueError("Changed PNG on reopen")
            report.update(output=dest.name, sha256=sha256(dest), output_size=list(result.size))
        if any(sha256(p) != inputs[k] for k, p in paths.items()):
            raise ValueError("Input changed during inference")
        report["total_ms"] = round((perf_counter() - start) * 1000, 3)
        write(work / "report.json", report)
    return report


def dispatch(args):
    try:
        report = setup(args.models) if args.task == "setup" else run(args)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        msg = "Install astrally[manga]: " + str(exc) if isinstance(exc, ImportError) else str(exc)
        print(json.dumps(dict(success=False, error=msg)) if args.json else msg, file=sys.stderr)
        return 2
    if args.json or not args.quiet:
        print(json.dumps(report, ensure_ascii=False))
    return 1 if report.get("match") is False else 0
