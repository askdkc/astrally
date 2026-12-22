"""Shared camera and part order, also loaded by Blender."""

LABELS = ("head", "hair", "ear_r", "ear_l", "neck", "clothing")
# Fixed diagnostic rotations. No implied ground truth for other angles.
ORBIT = [(i * 22.5, 0) for i in range(16)] + [
    (yaw, pitch) for pitch in (-30, 30) for yaw in (0, 90, 180, 270)
]
