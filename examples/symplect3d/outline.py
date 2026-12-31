"""Compare the reopened sample's fixed front camera with the original scarf detail."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

art = Path(__file__).resolve().parents[1] / "character-artwork/mio/costume.png"
if hashlib.sha256(art.read_bytes()).hexdigest() != (
    "4b8d2f8aca7b5a7857ec85a3785c9322f625750b8b2c6eb98f3138e71e79950a"
):
    raise ValueError("changed scarf reference")


def mask(image):
    rgb = np.asarray(image, dtype=int)
    visible = (rgb[:, :, 0] - rgb[:, :, 2] > 25) | (rgb.mean(2) < 145)
    visible[:10] = False  # Adjacent sailor collar above y=204 in the reference.
    return visible


frame = Path(sys.argv[1])
with Image.open(art) as original, Image.open(frame) as render:
    if render.size != (940, 720):
        raise ValueError("use the original sample camera at 940x720")
    reference = mask(original.convert("RGB").crop((995, 194, 1315, 514)))
    candidate = mask(render.convert("RGB").crop((150, 40, 790, 680)).resize((320, 320)))
    iou = int((reference & candidate).sum()) / int((reference | candidate).sum())
print(json.dumps(dict(front_iou=iou, frame_sha256=hashlib.sha256(frame.read_bytes()).hexdigest())))
sys.exit(0 if iou >= 0.95 else 2)
