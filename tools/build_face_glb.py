"""Build the standalone host and embed its compiled Metal library, without any scene data."""

import argparse
import os
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def build(out):
    source = Path(__file__).resolve().parents[1] / "src/astrally/direct"
    env = dict(os.environ)
    developer = "/Applications/Xcode.app/Contents/Developer"
    if Path(developer).is_dir():
        env.setdefault("DEVELOPER_DIR", developer)
    start = time.perf_counter()
    png = subprocess.check_output(["pkg-config", "--cflags", "--libs", "libpng"], text=True).split()
    out = out.absolute()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise FileExistsError(out)
    with TemporaryDirectory(dir=out.parent) as name:
        temp = Path(name)
        # Compile the very same Metal boundary and reduction kernels as face_native.
        code = (source / "face_kernel.mm").read_text()
        shared = code.split('R"msl(', 1)[1].split(')msl"', 1)[0]
        (temp / "face.metal").write_text(shared + (source / "face_glb.metal").read_text())
        command = ["xcrun", "--sdk", "macosx", "--toolchain", "Metal"]

        def run(args):
            subprocess.run(args, cwd=temp, env=env, check=True)

        run(
            [
                *command,
                "metal",
                "-std=metal3.1",
                "-fno-fast-math",
                "-c",
                "face.metal",
                "-o",
                "face.air",
            ]
        )
        run([*command, "metallib", "face.air", "-o", "face.metallib"])
        run(
            [
                "/usr/bin/clang++",
                "-std=c++20",
                "-fobjc-arc",
                "-O3",
                "-ffp-contract=off",
                "-framework",
                "Foundation",
                "-framework",
                "Metal",
                *png,
                str(source / "face_glb.mm"),
                "-Wl,-sectcreate,__TEXT,__glbmetal,face.metallib",
                "-o",
                "face-glb",
            ]
        )
        shutil.move(temp / "face-glb", out)
    print(f"Built {out} in {time.perf_counter() - start:.3f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    build(parser.parse_args().out)
