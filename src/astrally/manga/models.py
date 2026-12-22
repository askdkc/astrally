"""Data files only. Do not fetch upstream Python, plugins or custom operators."""

import hashlib
import os
import tempfile
from pathlib import Path

from astrally.movie.project import sha256

FILES = {
    "sketch": [
        [
            "https://huggingface.co/public-data/Anime2Sketch/resolve/164c146ec001dc30fa7ffd4d90d2cbdcfc1285b4/netG.pth",
            "ccabdcc3f5cf3c07cf65d58776acb21df7dfda825cdc70c9766a93fd62bfc488",
        ]
    ],
    "cugan": [
        [
            "https://huggingface.co/Hoshino-Yumetsuki/Real-CUGAN-ONNX/resolve/c582623ea970dffed0c0afaf971ab43bb3356604/weights_v3/up2x-latest-no-denoise.onnx",
            "c107edbafdeb493c39cfb3f0091822cba61476eb6cffdaa76c8d4caefec00279",
        ]
    ],
    "lama": [
        [
            "https://huggingface.co/Carve/LaMa-ONNX/resolve/c3c0c9e468934d62e79c329e35d82dd09ff8c444/lama_fp32.onnx",
            "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6",
        ]
    ],
    "ocr": [
        [
            "https://huggingface.co/kha-white/manga-ocr-base/resolve/aa6573bd10b0d446cbf622e29c3e084914df9741/config.json",
            "8c0e395de8fa699daaac21aee33a4ba9bd1309cfbff03147813d2a025f39f349",
        ],
        [
            "https://huggingface.co/kha-white/manga-ocr-base/resolve/aa6573bd10b0d446cbf622e29c3e084914df9741/preprocessor_config.json",
            "af4eb4d79cf61b47010fc0bc9352ee967579c417423b4917188d809b7e048948",
        ],
        [
            "https://huggingface.co/kha-white/manga-ocr-base/resolve/aa6573bd10b0d446cbf622e29c3e084914df9741/pytorch_model.bin",
            "c63e0bb5b3ff798c5991de18a8e0956c7ee6d1563aca6729029815eda6f5c2eb",
        ],
        [
            "https://huggingface.co/kha-white/manga-ocr-base/resolve/aa6573bd10b0d446cbf622e29c3e084914df9741/vocab.txt",
            "344fbb6b8bf18c57839e924e2c9365434697e0227fac00b88bb4899b78aa594d",
        ],
    ],
    "anime4k": [
        [
            "https://raw.githubusercontent.com/bloc97/Anime4K/7684e9586f8dcc738af08a1cdceb024cc184f426/glsl/Upscale/Anime4K_Upscale_CNN_x2_M.glsl",
            "716e02098a68f0d648761f2b96b4dd139e1cb09b174bb369fca3aa34328fff7e",
        ]
    ],
}


def home():
    return Path(os.getenv("ASTRALLY_MANGA_HOME", Path.home() / ".cache/astrally/manga"))


def pinned(kind):
    for url, digest in FILES[kind]:
        yield home() / url.rsplit("/", 1)[-1], digest, url


def setup(kinds):
    from urllib.request import urlopen

    home().mkdir(parents=True, exist_ok=True, mode=0o700)
    results = {}
    for kind in kinds:
        for dest, digest, url in pinned(kind):
            if not dest.exists():
                with tempfile.NamedTemporaryFile(dir=home()) as tmp:
                    with urlopen(url, timeout=120) as stream:
                        while chunk := stream.read(1024**2):
                            tmp.write(chunk)
                            if tmp.tell() > 512 * 1024**2:
                                raise ValueError("Model exceeds download limit")
                    tmp.flush()
                    verify(Path(tmp.name), digest)
                    os.link(tmp.name, dest)
            verify(dest, digest)
            results[dest.name] = digest
    return results


def verify(path, digest):
    if path.is_symlink() or not path.is_file() or sha256(path) != digest:
        raise ValueError(f"Missing or changed model file {path}. Check astrally manga setup")


def read_weights(kind):
    # Check the same bytes the runtime will parse.
    path, digest, _ = next(pinned(kind))
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Changed weights: {path}")
    return data
