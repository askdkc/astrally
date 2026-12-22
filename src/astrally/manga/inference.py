"""Local CPU ONNX inference and Japanese title comparison."""

import re
import unicodedata

import numpy as np
from PIL import Image, ImageOps

from astrally.direct.manga import repair

from .models import home, pinned, read_weights, verify


def _session(kind):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    return ort.InferenceSession(read_weights(kind), opts, providers=["CPUExecutionProvider"])


def _tensor(image):
    return np.asarray(image, dtype=np.float32).transpose(2, 0, 1)[None] / 255


def cugan(image):
    """Run the no-denoise v3 model on the full image, including odd edges."""
    w, h = image.size
    if min(w, h) < 32 or w * h > 2048**2:
        raise ValueError("Real-CUGAN needs sides >=32 and at most 4 megapixels")
    out = _session("cugan").run(None, {"image": _tensor(image), "alpha": np.array(1, np.float32)})[
        0
    ]
    if out.dtype != np.uint8 or out.shape != (1, 3, h * 2, w * 2):
        raise ValueError("Unexpected Real-CUGAN output")
    return Image.fromarray(out[0].transpose(1, 2, 0))


def lama(image, mask, guard):
    """Fit a context window around the permitted hole, merge at native resolution."""
    src = np.asarray(image)
    permitted = (mask == 255) & (guard == 0)
    if not permitted.any() or permitted.all():
        raise ValueError("Need both a repair region and visible context")
    x, y, right, bottom = Image.fromarray(permitted).getbbox()
    side = max(512, right - x + 128, bottom - y + 128)
    cx, cy = (x + right) // 2, (y + bottom) // 2
    x0 = max(0, min(cx - side // 2, image.width - side))
    y0 = max(0, min(cy - side // 2, image.height - side))
    box = (x0, y0, min(x0 + side, image.width), min(y0 + side, image.height))
    crop = image.crop(box)
    hole = Image.fromarray(permitted.astype("uint8") * 255).crop(box)

    # Pad without stretching the crop. Map the candidate back before compositing.
    def fit(im, method):
        return ImageOps.pad(im, (512, 512), method=method, centering=(0, 0))

    small = fit(crop, Image.Resampling.BICUBIC)
    small_mask = np.asarray(fit(hole, Image.Resampling.NEAREST), dtype=np.float32) / 255
    if not small_mask.any() or small_mask.all():
        raise ValueError("Repair mask or context lost at model resolution")
    result = _session("lama").run(None, {"image": _tensor(small), "mask": small_mask[None, None]})[
        0
    ]
    if result.shape != (1, 3, 512, 512) or not np.isfinite(result).all():
        raise ValueError("Invalid LaMa output")
    generated = Image.fromarray(np.rint(result[0].transpose(1, 2, 0)).clip(0, 255).astype("uint8"))
    w, h = ImageOps.contain(crop, (512, 512)).size
    tile = generated.crop((0, 0, w, h)).resize(crop.size, Image.Resampling.BICUBIC)
    roi = np.s_[box[1] : box[3], box[0] : box[2]]
    out = src.copy()
    out[roi] = repair(src[roi], np.asarray(tile), mask[roi], guard[roi])
    if not np.array_equal(out[~permitted], src[~permitted]):
        raise ValueError("Modified protected background")
    return Image.fromarray(out)


def normalize(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def ocr(image, device):
    """Decode the character vocabulary directly. Retain punctuation before comparison."""
    import torch
    from transformers import VisionEncoderDecoderModel, ViTImageProcessor

    for path, digest, _ in pinned("ocr"):
        verify(path, digest)
    processor = ViTImageProcessor.from_pretrained(str(home()), local_files_only=True)
    model = (
        VisionEncoderDecoderModel.from_pretrained(
            str(home()),
            local_files_only=True,
            weights_only=True,
            use_safetensors=False,
        )
        .eval()
        .to(device)
    )
    pixels = processor(image.convert("L").convert("RGB"), return_tensors="pt").pixel_values
    with torch.inference_mode():
        ids = model.generate(pixels.to(device), max_length=300)[0].tolist()
    vocab = (home() / "vocab.txt").read_text().splitlines()
    return "".join(vocab[i] for i in ids if i not in (0, 2, 3))
