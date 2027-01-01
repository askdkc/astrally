"""Export evaluated GNM Shape geometry and benchmark against the dense CPU reference."""

import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from . import DEVICES, PARAMETERS, Shape


def _parameters(path):
    if path is None:
        return {}
    if path.suffix.lower() != ".npz":
        raise ValueError("GNM parameters must be an NPZ archive")
    with np.load(path, allow_pickle=False) as archive:
        unknown = set(archive.files).difference(PARAMETERS)
        if unknown:
            raise ValueError(f"Unknown GNM parameters: {', '.join(sorted(unknown))}")
        return {name: archive[name] for name in archive.files}


def _export(path, vertices, model):
    suffix = path.suffix.lower()
    if suffix not in {".npz", ".obj"}:
        raise ValueError("GNM output must be .npz or .obj")
    if suffix == ".obj" and vertices.ndim != 2:
        raise ValueError("OBJ requires a single evaluated mesh. Use NPZ for batches.")
    # Publish only after writing succeeds and reserve the destination without overwriting it.
    with NamedTemporaryFile(dir=path.parent, prefix=".gnm-") as output:
        if suffix == ".npz":
            np.savez(
                output, vertices=vertices, triangles=model.triangles,
                triangle_uvs_udim=model.triangle_uvs_udim, quads=model.quads,
                quad_uvs_udim=model.quad_uvs_udim, joint_names=np.asarray(model.joint_names, str),
                version=str(model.version.value), variant=str(model.variant.value),
                unit="m", rotation_frame=model.rotation_frame.value,
            )
        else:
            np.savetxt(output, vertices, fmt="v %.9g %.9g %.9g")
            np.savetxt(output, model.quad_uvs_udim.reshape(-1, 2), fmt="vt %.9g %.9g")
            for face, quad in enumerate(model.quads):
                corners = " ".join(
                    f"{int(vertex) + 1}/{face * 4 + corner + 1}"
                    for corner, vertex in enumerate(quad)
                )
                output.write(f"f {corners}\n".encode("ascii"))
        output.flush()
        os.link(output.name, path)


def command(args):
    try:
        if args.action == "benchmark":
            from .benchmark import compare

            report = compare(args.model, args.device, args.frames, args.repeats)
        else:
            if os.path.lexists(args.output):
                raise FileExistsError(f"GNM output already exists: {args.output}")
            params = _parameters(args.params)
            shape = Shape.load(args.model, device=args.device)
            vertices = shape.evaluate(**params)
            _export(args.output, vertices, shape.model)
            report = dict(
                output=str(args.output), device=shape.device, shape=list(vertices.shape),
                variant=shape.model.variant.value, model_version=shape.model.version.value,
            )
        print(json.dumps(report, indent=2, allow_nan=False))
        return int(args.action == "benchmark" and not report["parity_pass"])
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print(f"astrally gnm: {exc}", file=sys.stderr)
        return 2


def register(subparsers):
    parser = subparsers.add_parser("gnm", help="Evaluate and benchmark Google GNM Shape")
    actions = parser.add_subparsers(dest="action", required=True)
    evaluate = actions.add_parser("evaluate", help="Write an evaluated mesh as OBJ or NPZ")
    evaluate.add_argument("--params", type=Path, help="NPZ of GNM coefficients and joint poses")
    evaluate.add_argument("-o", "--output", type=Path, required=True, help="New OBJ or NPZ path")
    benchmark = actions.add_parser(
        "benchmark", help="Compare against Astrally's dense NumPy reference",
    )
    benchmark.add_argument("--frames", type=int, default=8)
    benchmark.add_argument("--repeats", type=int, default=7)
    for action in (evaluate, benchmark):
        action.add_argument("model", type=Path, help="Local Google GNM model NPZ")
        action.add_argument(
            "--device", choices=DEVICES, default="metal" if sys.platform == "darwin" else "cpu"
        )
        action.set_defaults(func=command)
