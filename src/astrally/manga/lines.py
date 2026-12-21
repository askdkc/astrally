"""Anime2Sketch default U-Net and Anime4K x2 M on PyTorch CPU or Metal."""

import io
import pickletools
import re
import struct

import numpy as np
from PIL import Image, ImageOps

from astrally.direct.manga import ink_mask

from .models import read_weights


def _unet_arrays():
    # netG predates torch's zip format. Inspect the pinned storage directory as
    # data only. Never unpickle a model or import any of the names it contains.
    stream = io.BytesIO(read_weights("sketch"))
    for _ in range(3):
        list(pickletools.genops(stream))

    def keys():
        return [
            s
            for op, s, _ in pickletools.genops(stream)
            if op.name == "BINUNICODE" and s.isdecimal()
        ]

    order = keys()
    storage = {}
    for key in keys():
        n = struct.unpack("<Q", stream.read(8))[0]
        storage[key] = np.frombuffer(stream.read(n * 4), dtype="<f4", count=n).copy()
    if len(storage) != 32 or len(order) != 32 or stream.read(1):
        raise ValueError("Unexpected Anime2Sketch storage layout")
    return [storage[k] for k in order]


def sketch(image, device):
    import torch
    from torch.nn import functional as fn

    alpha = image.convert("RGBA").getchannel("A")
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image.convert("RGB"), mask=alpha)
    fitted = ImageOps.contain(rgb, (512, 512), Image.Resampling.BICUBIC)
    left, top = (512 - fitted.width) // 2, (512 - fitted.height) // 2
    canvas = Image.new("RGB", (512, 512), "white")
    canvas.paste(fitted, (left, top))
    params = iter(_unet_arrays())

    def layer(x, up=False):
        weights, bias = next(params), next(params)
        shape = (x.shape[1], len(bias)) if up else (len(bias), x.shape[1])
        filt = torch.from_numpy(weights.reshape(*shape, 4, 4)).to(device)
        op = fn.conv_transpose2d if up else fn.conv2d
        return op(x, filt, torch.from_numpy(bias).to(device), stride=2, padding=1)

    with torch.inference_mode():
        x = (
            torch.from_numpy(np.array(canvas, dtype=np.float32)).permute(2, 0, 1)[None].to(device)
            / 127.5
            - 1
        )
        skips = []
        for i in range(8):
            if i:
                x = fn.leaky_relu(x, 0.2)
                skips.append(x)
            x = layer(x)
            if 0 < i < 7:
                x = fn.instance_norm(x)
        for i in range(8):
            x = layer(fn.relu(x), up=True)
            if i < 7:
                x = torch.cat((skips.pop(), fn.instance_norm(x)), dim=1)
        gray = ((x.tanh() + 1) * 127.5).round().byte()[0, 0].cpu().numpy()
    guide = Image.fromarray(gray).crop((left, top, left + fitted.width, top + fitted.height))
    guide = guide.resize(image.size, Image.Resampling.BICUBIC)
    return Image.fromarray(ink_mask(np.asarray(guide), np.asarray(alpha)))


def _convolutions():
    # The GLSL program is never executed. Read column-major matrices as
    # (in_channel, out_channel) and assemble cross-correlation weights.
    source = read_weights("anime4k").decode("ascii")
    passes = source.split("//!DESC")[1:-1]
    if len(passes) != 8:
        raise ValueError("Expected eight Anime4K convolutions")
    for i, part in enumerate(passes):
        bias = np.fromstring(
            re.search(r"result \+= vec4\(([^)]+)\)", part)[1], sep=",", dtype=np.float32
        )
        if i == 7:
            kernel = np.zeros((4, 56, 1, 1), np.float32)
        else:
            kernel = np.zeros((4, 4 if i == 0 else 8, 3, 3), np.float32)
        entries = re.findall(r"mat4\(([^)]+)\) \* (.*?);", part)
        for numbers, operand in entries:
            mat = np.fromstring(numbers, sep=",", dtype=np.float32).reshape(4, 4).T
            if i == 7:
                group = int(operand[2:])
                x = y = 0
            else:
                group = int(operand[3])
                x, y = [1 + int(float(t)) for t in operand[5:-1].split(",")]
            kernel[:, 4 * group : 4 * group + 4, y, x] = mat
        yield kernel[:, :3] if i == 0 else kernel, bias


def anime4k(image, device):
    import torch
    from torch.nn import functional as fn

    if image.width * image.height > 2048**2:
        raise ValueError("Anime4K preview limited to 4 megapixels")
    with torch.inference_mode():
        rgb = (
            torch.from_numpy(np.array(image, dtype=np.float32)).permute(2, 0, 1)[None].to(device)
            / 255
        )
        x = rgb
        # Accumulate the final 1x1 projection without allocating 56 full planes.
        *layers, (mix, bias) = _convolutions()
        mix = torch.from_numpy(mix).to(device)
        residual = torch.from_numpy(bias).to(device)[None, :, None, None]
        for i, (weights, offset) in enumerate(layers):
            x = fn.conv2d(
                fn.pad(x, (1, 1, 1, 1), mode="replicate"),
                torch.from_numpy(weights).to(device),
                torch.from_numpy(offset).to(device),
            )
            x = torch.cat((fn.relu(x), fn.relu(-x)), dim=1)
            residual = residual + fn.conv2d(x, mix[:, 8 * i : 8 * i + 8])
        out = fn.interpolate(rgb, scale_factor=2, mode="bilinear", align_corners=False)
        out = out + fn.pixel_shuffle(residual, 2)
        pixels = (out[0].permute(1, 2, 0) * 255).round().clamp(0, 255).byte().cpu().numpy()
    return Image.fromarray(pixels)
