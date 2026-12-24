"""Evaluate upright pose changes through the original MHR rig in the SAM environment."""

import sys
from pathlib import Path

import numpy as np
import torch

# The worker runs under -I in a separate Python environment.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from posture_metrics import posture  # noqa: E402

# Internal coordinates are MHR centimetres (X right, Y up, Z toward camera).
AXES = np.array([1, -1, -1], dtype=np.float32)


def solve(rig, mapping, a, b):
    initial = a["mhr_model_params"].astype(float)
    shape = torch.tensor(a["shape_params"], dtype=torch.float32)
    names = rig.character_torch.parameter_transform.parameter_names
    active = [
        "root_rx",
        "root_rz",
        "spine_bend0",
        "spine_bend1",
        "spine3_rz_flexible",
        "neck_bend",
        "head_bend",
    ]
    for side in ["l", "r"]:
        active.extend(
            side + "_" + name
            for name in (
                "upleg_ry",
                "upleg_rz",
                "knee_bend",
                "foot_bend",
                "foot_lean0",
                "foot_lean1",
            )
        )
    ids = [names.index(n) for n in active]
    knees = [active.index(side + "_knee_bend") for side in ("l", "r")]

    def evaluate(p):
        count = len(p)
        verts, skel = rig(
            shape.expand(count, -1), torch.tensor(p, dtype=torch.float32), torch.zeros(count, 72)
        )
        points = mapping @ torch.cat((verts, skel[:, :, :3]), 1)
        return verts.numpy(), points.numpy().astype(float)

    v0, j0 = evaluate(initial[None])
    if not np.allclose(v0[0] * AXES / 100, a["pred_vertices"], atol=1e-5):
        raise ValueError("Could not reproduce source mesh with MHR")
    j1 = b["pred_keypoints_3d"][None] * AXES * 100
    ref = posture(np.concatenate([j0, j1]))
    turn = ref["yaw_deg"][1] - ref["yaw_deg"][0]
    if abs(ref["yaw_deg"][0]) > 15 or not 15 <= abs(turn) <= 70:
        raise ValueError("Expected front and distinct oblique estimates of one standing pose")
    # Oblique carries more information about pitch. Blend in a standing prior
    # to avoid simply copying the same forward-head bias from both images.
    target = {k: 0.3 * x[0] + 0.7 * x[1] for k, x in ref.items()}
    ear = np.clip(target["ear_cm"] * 0.35, 1.5, 3.0)
    eye = np.clip(target["eye_height_cm"] + 0.35, 0.15, 1.1)
    bend = np.clip(target["knee_deg"] * 0.55, 3.0, 5.5)
    width = 0.75 * ref["ankle_width"][0] + 0.25 * ref["ankle_width"][1]
    # Use the same contact regions on the moving mesh at every solve step.
    feet = []
    for sign in (1, -1):
        region = (v0[0, :, 0] * sign > 0) & (v0[0, :, 1] < j0[0, 13:15, 1].mean() + 2)
        rows = np.flatnonzero(region)
        if len(rows) < 12:
            raise ValueError("Expected separated feet in the standing front view")
        heel, toe = np.quantile(v0[0, rows, 2], [0.23, 0.75])
        feet.extend([rows[v0[0, rows, 2] <= heel], rows[v0[0, rows, 2] >= toe]])

    def residual(delta):
        p = np.tile(initial, (len(delta), 1))
        p[:, ids] += delta
        v, j = evaluate(p)
        m = posture(j)
        sole = np.stack([v[:, r, 1].min(1) for r in feet], 1)
        # Relative heights keep the floor free to move as the legs unbend.
        arms = [5, 6, 7, 8, 41, 62]
        terms = [
            (m["ear_cm"] - ear) / 0.35,
            (m["eye_height_cm"] - eye) / 0.28,
            (m["trunk_cm"] - 0.1 * target["trunk_cm"]) / 0.7,
            (m["ankle_cm"] - 1.0) / 1.1,
            (m["ankle_width"] - width) / 0.7,
            (m["knee_deg"] - bend) / 0.45,
            np.minimum(m["forward_bend"] - 0.02, 0) * 160,
            (sole - sole.mean(1, keepdims=True)) / 0.09,
            (j[:, arms, :] - j0[:, arms, :]) / [1.5, 3.0, 5.0],
            (j[:, 13:15, 0] - j0[:, 13:15, 0]) / 1.2,
            delta / 0.22,
        ]
        return np.concatenate([x.reshape(len(delta), -1) for x in terms], axis=1)

    x = np.zeros(len(ids))
    # Damped least squares, batched finite differences in the rig angle space.
    for _ in range(12):
        step = 0.002
        r = residual(np.vstack([x, x + np.eye(len(x)) * step]))
        jac = (r[1:] - r[0]).T / step
        diff = np.linalg.solve(jac.T @ jac + np.eye(len(x)) * 4, -jac.T @ r[0])
        options = x + np.array([1.0, 0.5, 0.25, 0.1])[:, None] * diff
        options = np.clip(options, -0.65, 0.65)
        options[:, knees] = np.maximum(options[:, knees], 0.005 - initial[np.array(ids)[knees]])
        losses = np.sum(residual(options) ** 2, axis=1)
        if losses.min() >= r[0] @ r[0] - 1e-5:
            break
        x = options[losses.argmin()]
    params = initial.copy()
    params[ids] += x
    v, j = evaluate(params[None])
    return dict(
        pred_vertices=v[0] / 100 * AXES,
        pred_keypoints_3d=j[0] / 100 * AXES,
        shape_params=a["shape_params"],
        mhr_model_params=params.astype("f4"),
        faces=a["faces"],
        pred_cam_t=a["pred_cam_t"],
        focal_length=a["focal_length"],
        changed=np.array(active),
        delta_rad=x,
        heading_delta_deg=turn,
        soles_cm=np.array([v[0, r, 1].min() for r in feet]),
        **{k: val for k, val in posture(np.concatenate((j0, j1, j))).items()},
    )


@torch.no_grad()
def main():
    weights, front, oblique, out = map(Path, sys.argv[1:])
    rig = torch.jit.load(str(weights / "assets/mhr_model.pt"), map_location="cpu").eval()
    state = torch.load(
        str(weights / "model.ckpt"), map_location="cpu", weights_only=False, mmap=True
    )
    mapping = state.get("state_dict", state)["head_pose.keypoint_mapping"][:70].float()
    with np.load(front, allow_pickle=False) as a, np.load(oblique, allow_pickle=False) as b:
        np.savez(out, **solve(rig, mapping, a, b))


if __name__ == "__main__":
    main()
