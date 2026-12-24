"""Camera-independent sagittal measurements for upright MHR studies."""

import numpy as np


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def posture(j):
    """Batched sagittal measurements. The heading is independent of camera yaw."""
    eyes, ears, shoulders, hips, knees, ankles = (j[:, i : i + 2] for i in (1, 3, 5, 9, 11, 13))
    across = shoulders[:, 0] - shoulders[:, 1] + hips[:, 0] - hips[:, 1]
    front = unit(np.cross(across, [0.0, 1.0, 0.0]))
    side = np.cross([0.0, 1.0, 0.0], front)
    torso = shoulders.mean(1) - hips.mean(1)
    neck = ears.mean(1) - shoulders.mean(1)
    upper = unit(knees - hips)
    lower = unit(ankles - knees)
    bend = np.linalg.norm(upper - lower, axis=2)
    return dict(
        ear_cm=(neck * front).sum(1),
        eye_height_cm=(eyes - ears).mean(1)[:, 1],
        trunk_cm=(torso * front).sum(1),
        ankle_cm=((ankles - hips) * front[:, None]).sum(2),
        knee_deg=np.degrees(2 * np.arcsin(np.minimum(1, bend / 2))),
        forward_bend=((upper - lower) * front[:, None]).sum(2),
        ankle_width=((ankles[:, 0] - ankles[:, 1]) * side).sum(1),
        yaw_deg=np.degrees(np.arctan2(front[:, 0], front[:, 2])),
    )
