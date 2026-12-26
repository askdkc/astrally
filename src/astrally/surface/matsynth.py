"""Generate local, relightable texture sets with the optional Matsynth executable."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

from astrally.movie.project import read_json, sha256

from .textures import load_maps

CATALOG = Path(__file__).with_name("data") / "matsynth.json"
SIZES = (256, 512, 1024, 2048)
CHANNELS = {
    "base_color": ("diff", "RGB"),
    "normal": ("nor_gl", "RGB"),
    "roughness": ("rough", "L"),
    "height": ("disp", "I;16"),
}


def _pin(path, size, mode):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"missing or unsafe output: {path.name}")
    with Image.open(path, formats=["PNG"]) as image:
        # Older Pillow decodes 16-bit grayscale PNGs into signed 32-bit storage.
        modes = ("I;16", "I") if mode == "I;16" else (mode,)
        if image.size != (size, size) or image.mode not in modes or image.n_frames != 1:
            raise ValueError(f"expected {size}x{size} {mode} PNG: {path.name}")
        image.load()
    return {"file": path.name, "sha256": sha256(path)}


def _write(path, data):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(data, indent=2) + "\n")


def executable():
    return shutil.which("matsynth", path=str(Path(sys.executable).parent)) or shutil.which(
        "matsynth"
    )


def generate(preset, out, *, size=1024, review=False, recipe_root=None):
    catalog = read_json(CATALOG)
    if preset not in catalog["repeat_m"]:
        raise ValueError("unknown Matsynth preset, see surface matsynth list")
    if size not in SIZES:
        raise ValueError(f"expected size in {SIZES}")
    out = out.absolute()
    root = recipe_root.resolve(strict=True) if recipe_root else out.parent.resolve()
    relative = out.resolve().relative_to(root)
    binary = executable()
    if not binary:
        raise ValueError("install xirtus/Matsynth on PATH (see docs/SurfaceProduction.md)")
    digest = sha256(Path(binary))
    out.mkdir(parents=True, exist_ok=False)

    def run(command):
        args = [binary, command, preset, "--size", str(size), "--out", str(out)]
        return subprocess.run(args, check=True, stdout=subprocess.PIPE, text=True, timeout=600)

    run("preset")
    suffix = str(size) if size < 1024 else f"{size // 1024}k"
    maps = {
        role: _pin(out / f"{preset}_{tag}_{suffix}.png", size, mode)
        for role, (tag, mode) in CHANNELS.items()
    }
    repeat = catalog["repeat_m"][preset]
    report = dict(
        preset=preset,
        size=size,
        repeat_m=repeat,
        catalog_source=catalog["source"],
        executable_sha256=digest,
        maps=str(out / "maps.json"),
    )
    if review:
        report["oracle"] = run("oracle").stdout.strip()
        report["review"] = [
            _pin(out / f"{tag}_{preset}.png", width, "RGB")
            for tag, width in (("grazing10", size), ("grazing20", size), ("wrap2x2", size * 2))
        ]
    if sha256(Path(binary)) != digest:
        raise ValueError("Matsynth executable changed during generation")
    # Normals already encode the slopes of this normalized height field.
    _write(
        out / "maps.json",
        dict(version="astrally.surface-maps/1", normal_y="opengl", height_mm=0, maps=maps),
    )
    load_maps(out / "maps.json")
    shop = {"repeat_m": repeat}
    for role in ("base_color", "roughness", "normal"):
        ref = maps[role]
        shop["normal_gl" if role == "normal" else role] = {
            **ref,
            "file": (relative / ref["file"]).as_posix(),
        }
    _write(out / "shopfront.json", shop)
    report["maps_sha256"] = sha256(out / "maps.json")
    report["shopfront_sha256"] = sha256(out / "shopfront.json")
    _write(out / "matsynth.json", report)
    return report


def _run(args):
    try:
        if args.action == "list":
            result = read_json(CATALOG)
        else:
            result = generate(
                args.preset,
                args.out,
                size=args.size,
                review=args.review,
                recipe_root=args.recipe_root,
            )
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"astrally surface matsynth: {exc}", file=sys.stderr)
        return 2


def register(ops):
    parser = ops.add_parser("matsynth", help="Grow tileable PBR maps for surfaces and buildings")
    parser.set_defaults(func=_run)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="List supported presets and physical repeats in metres")
    p = sub.add_parser("preset", help="Generate a new pinned map set with xirtus/Matsynth")
    p.add_argument("preset")
    p.add_argument("out", type=Path)
    p.add_argument("--size", type=int, choices=SIZES, default=1024)
    p.add_argument("--review", action="store_true", help="Also run grazing-light and tile checks")
    p.add_argument(
        "--recipe-root", type=Path, help="Shop recipe directory (default: output parent)"
    )
