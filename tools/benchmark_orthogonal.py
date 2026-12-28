"""Compare a stepped through-hole bracket on the same registered engineering views."""

import argparse
import json
from math import cos, radians, sin
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import numpy as np
from PIL import Image

from astrally.movie.project import read_json, sha256
from astrally.production import board, reconstruct, volume

COLOR = [255, 150, 50]


def fixture(root):
    n = 112
    y, x = np.mgrid[:n, :n]
    front = (x >= 12) & (x < 100) & (y >= 16) & (y < 96)
    front &= ~((x >= 36) & (x < 76) & (y >= 36) & (y < 76))
    front &= ~((x >= 72) & (y < 30))
    side = (x >= 32) & (x < 80) & (y >= 16) & (y < 96)
    top = (x >= 12) & (x < 100) & (y >= 32) & (y < 80)
    views = dict(front=dict(azimuth=0), side=dict(azimuth=90), top=dict(azimuth=0, elevation=90))
    panels = []
    for key, mask in zip(views, (front, side, top), strict=True):
        image = Image.new("RGBA", (n, n), tuple(COLOR))
        image.putalpha(Image.fromarray(mask.astype("B") * 255))
        path = root / f"{key}.png"
        image.save(path)
        panels.append(
            dict(
                id=key,
                role="detail",
                image=dict(file=path.name, sha256=sha256(path)),
                direction=key,
                preserve=["Step and opening"],
            )
        )
    spec = root / "board.json"
    board.write_once(
        spec,
        dict(
            version="astrally.image-board/2",
            author="Astra",
            cast={},
            request="Bracket benchmark",
            panels=[*panels, dict(panels[0], id="shot", role="shot")],
        ),
    )
    lock = board.freeze(spec)
    for mode in ("volume", "orthogonal"):
        part = dict(views=views)
        if mode == "orthogonal":
            part["orthogonal"] = True
        board.write_once(
            root / f"{mode}.json", dict(version="astrally.reconstruct/1", subjects=dict(part=part))
        )
    return lock, reconstruct.Subject(views=views, orthogonal=True)


def reference(yaw, pitch):
    # Five rectangular solids in drawing coordinates, through-hole left open.
    boxes = [
        (12, 16, 72, 30),
        (12, 30, 100, 36),
        (12, 36, 36, 76),
        (76, 36, 100, 76),
        (12, 76, 100, 96),
    ]
    a, b = radians(yaw), radians(pitch)
    y, x = (np.mgrid[:448, :448] + 0.5) / 4 - 56
    point = np.stack(
        [x * cos(a) + y * sin(a) * sin(b), x * sin(a) - y * cos(a) * sin(b), -y * cos(b)], axis=-1
    )
    direction = np.array([sin(a) * cos(b), -cos(a) * cos(b), sin(b)])
    hit = np.zeros(x.shape, dtype=bool)
    for left, top, right, bottom in boxes:
        near = (np.array([left - 56, -24, 56 - bottom]) - point) / direction
        far = (np.array([right - 56, 24, 56 - top]) - point) / direction
        hit |= np.minimum(near, far).max(axis=-1) <= np.maximum(near, far).min(axis=-1)
    return hit.reshape(224, 2, 224, 2).mean(axis=(1, 3))


def held_out(root):
    out = root / "heldout"
    out.mkdir(exist_ok=True)
    errors = {}
    for i in range(8):
        yaw = 15 + i * 45
        pitch = 21 if i % 2 else -17
        ref = reference(yaw, pitch)
        key = f"{yaw}_{pitch}"
        errors[key] = {}
        Image.fromarray(np.rint(ref * 255).astype("B")).save(out / f"{key}-ref.png")
        for mode in ["volume", "orthogonal"]:
            folder = root / f"{mode}-pipeline-0" / "part"
            mesh = read_json(folder / read_json(folder / "state.json")["best"] / "mesh.json")
            image, mask = volume.render(
                mesh, volume.View(azimuth=yaw, elevation=pitch), (224, 224), [255, 150, 50]
            )
            image.getchannel("A").save(out / f"{key}-{mode}.png")
            errors[key][mode] = int(np.count_nonzero(mask != ref))
    return errors


def benchmark(root, rounds):
    root.mkdir(parents=True, exist_ok=False)
    lock, subject = fixture(root)
    views = subject.views
    art = {k: np.array(Image.open(root / f"{k}.png")) for k in views}
    masks = {k: a[:, :, 3] / 255 for k, a in art.items()}

    def measure(mode, task, i):
        folder = root / f"{mode}-{task}-{i}"
        start = perf_counter_ns()
        if task == "pipeline":
            result = reconstruct.reconstruct(
                lock, root / f"{mode}.json", folder, contour_device="cpu"
            )
            elapsed = perf_counter_ns() - start
            part = result["subjects"]["part"]
            path = Path(part["mesh"])
            errors = read_json(path.parent / "report.json")["panel_scores"]
            return elapsed, dict(
                revisions=part["revisions"],
                mesh=sha256(path),
                different_pixels={k: v["different_pixels"] for k, v in errors.items()},
            )
        if mode == "orthogonal":
            mesh = reconstruct._orthogonal(subject, masks)
        elif task == "initial":
            mesh = volume.fuse(views, masks, subject.center, subject.span, 20, {}, device="cpu")
        else:
            mesh = volume.fuse(views, masks, subject.center, subject.span, 112, {}, device="cpu")
        elapsed = perf_counter_ns() - start
        path = folder.with_suffix(".mesh.json")
        path.write_text(json.dumps(mesh, separators=(",", ":")))
        mesh = read_json(path)
        errors = {}
        for k, view in views.items():
            img, _ = volume.render(mesh, view, (112, 112), COLOR)
            errors[k] = int(np.any(np.asarray(img) != art[k], axis=2).sum())
        return elapsed, dict(
            vertices=len(mesh["vertices"]), mesh=sha256(path), different_pixels=errors
        )

    report = dict(board=sha256(lock), rounds=rounds)
    # Time one mandatory input verification separately from the two full runs.
    validation = []
    for _ in range(rounds):
        start = perf_counter_ns()
        board.checked(lock)
        validation.append(perf_counter_ns() - start)
    report["one_board_check_ns"] = validation
    for task in ("initial", "dense", "pipeline"):
        trials = {"volume": [], "orthogonal": []}
        checks = {}
        for i in range(-1, rounds):
            for mode in trials if i % 2 == 0 else reversed(trials):
                ns, check = measure(mode, task, i)
                if checks.setdefault(mode, check) != check:
                    raise RuntimeError("Non-reproducible output")
                if i >= 0:
                    trials[mode].append(ns)
        base, new = [median(v) for v in trials.values()]
        before, after = (checks[k]["different_pixels"] for k in ("volume", "orthogonal"))
        report[task] = dict(
            trials_ns=trials,
            checks=checks,
            speedup=base / new,
            speed_500x=base >= 500 * new,
            residual_500x=any(before.values()) and all(before[k] >= 500 * after[k] for k in views),
        )
        print(task, report[task], flush=True)
        (root / "report.json").write_text(json.dumps(report, indent=2))
    report["held_out_coverage_errors"] = held_out(root)
    (root / "report.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("Need at least one pair")
    benchmark(args.folder.resolve(), args.rounds)
