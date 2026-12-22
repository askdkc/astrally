"""Lazy optional-dependency boundary for production finishing."""

import json
import subprocess
import sys
import wave
from pathlib import Path


def register(sub):
    group = sub.add_parser("finish", help="Paint, composite, conform and master editable shots")
    ops = group.add_subparsers(dest="operation", required=True)
    for name, help_text in [
        ("crop", "Extract a subpixel cel and remove the old contour before compositing"),
        ("voice-preview", "Make local Japanese scratch dialogue with chibi-tts"),
        ("standrig", "Import a StandRig PSD draft as rigid painted cels"),
        ("revise", "Apply frame edits to a fresh JSON recipe"),
        ("paint", "Bind ink regions to a scene palette"),
        ("render", "Render an edit to EXR, OTIO, subtitles and PCM stems"),
        ("encode", "Encode and decode-check a review candidate"),
        ("deliver", "Publish the reviewed files from a signed production"),
        ("verify", "Decode an existing delivery against its master"),
        ("cinema", "Build and verify a local SMPTE DCP"),
    ]:
        parser = ops.add_parser(name, help=help_text)
        parser.set_defaults(func=main)
        parser.add_argument("source", type=Path)
        parser.add_argument(
            "out",
            type=Path,
            help="New JSON file"
            if name == "revise"
            else ("Existing delivery" if name == "verify" else "New take directory"),
        )
        if name == "crop":
            from .crop import options

            options(parser)
        if name == "voice-preview":
            parser.add_argument("--engine", default="chibi-tts")
            for flag in ("model", "yomi", "yomi-words"):
                parser.add_argument("--" + flag, required=True, type=Path)
        if name == "standrig":
            parser.add_argument("--exposures", required=True, type=Path)
        if name == "revise":
            parser.add_argument("--changes", required=True, type=Path)
        if name in ("paint", "render"):
            parser.add_argument("--reuse", type=Path)
        if name in ("render", "verify"):
            parser.add_argument(
                "--color-quality",
                choices=("cpu", "metal"),
                help="Count RGB8 endpoints on source PNGs (render) or decoded video (verify)",
            )
        if name == "verify":
            parser.add_argument(
                "--quality",
                action="store_true",
                help="Measure decoded RGB and adjacent-frame errors against every master (Lispect)",
            )
        if name == "paint":
            parser.add_argument(
                "--cache-owners",
                action="store_true",
                help="Cache ink ownership for palette variants",
            )
            parser.add_argument("--points", type=Path, help="Pinned reference-to-cel point pairs")
        if name == "render":
            parser.add_argument("--proxy", action="store_true")
            parser.add_argument(
                "--estimate", action="store_true", help="Report raw space budgets without rendering"
            )
            parser.add_argument(
                "--checkpoint",
                type=Path,
                help="Recover and retain verified shot EXRs across interruptions",
            )
            parser.add_argument("--device", choices=["cpu", "metal"], default="cpu")
        if name in ("encode", "deliver"):
            from .profiles import PROFILES

            parser.add_argument("--profile", action="append", choices=list(PROFILES), required=True)
            parser.add_argument("--videotoolbox", action="store_true")
        if name == "encode":
            parser.add_argument(
                "--device",
                choices=("cpu", "metal"),
                default="cpu",
                help="Display conversion before compression (independent of VideoToolbox)",
            )
        if name == "cinema":
            parser.add_argument("--name", required=True)
            parser.add_argument("--ratio", required=True, choices=["185", "239"])


def main(args):
    try:
        if args.operation in ("render", "encode", "verify", "deliver", "cinema") and not getattr(
            args, "estimate", False
        ):
            # OpenEXR shares a process-wide pool. Only initialize it at CLI
            # startup, leaving embedded callers and preconfigured pools alone.
            import os

            import OpenEXR

            if hasattr(OpenEXR, "set_global_thread_count") and not OpenEXR.global_thread_count():
                OpenEXR.set_global_thread_count(min(12, os.cpu_count() or 1))
        if args.operation == "crop":
            from .crop import run

            result = run(args)
        elif args.operation == "voice-preview":
            from .voice_preview import run

            result = run(args.source, args.out, args.engine, args.model, args.yomi, args.yomi_words)
        elif args.operation == "standrig":
            from .standrig import run

            result = run(args.source, args.out, args.exposures)
        elif args.operation == "revise":
            from .revise import run

            result = run(args.source, args.out, args.changes)
        elif args.operation == "paint":
            from .paint import run

            result = run(
                args.source,
                args.out,
                args.reuse,
                cache_owners=args.cache_owners,
                points=args.points,
            )
        elif args.operation == "render":
            from .render import estimate, run

            if args.estimate:
                result = estimate(args.source, args.out, args.proxy, args.checkpoint)
            else:
                result = run(
                    args.source,
                    args.out,
                    args.reuse,
                    args.proxy,
                    args.device,
                    args.checkpoint,
                    color_device=args.color_quality,
                )
        elif args.operation == "verify":
            from .delivery import verify

            result = verify(
                args.source, args.out, quality=args.quality, color_device=args.color_quality
            )
        elif args.operation in ("deliver", "encode"):
            from .delivery import candidate, run

            if args.operation == "deliver":
                result = run(args.source, args.out, args.profile, args.videotoolbox)
            else:
                result = candidate(
                    args.source,
                    args.out,
                    args.profile,
                    args.videotoolbox,
                    metal=args.device == "metal",
                )
        else:
            from .cinema import run

            result = run(args.source, args.out, args.name, args.ratio)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ArithmeticError,
        RuntimeError,
        ImportError,
        OSError,
        subprocess.SubprocessError,
        wave.Error,
        EOFError,
    ) as exc:
        message = f"Install astrally[finish]: {exc}" if isinstance(exc, ImportError) else str(exc)
        print(
            json.dumps(dict(success=False, error=message), ensure_ascii=False)
            if args.json
            else message,
            file=sys.stderr,
        )
        return 2
    if args.json or not args.quiet:
        print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    if args.operation == "voice-preview" and result["status"] == "overrun":
        return 3
    return 1 if result.get("unexpected") else 0
