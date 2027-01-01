# Google GNM Shape in Astrally

Astrally evaluates the public Google GNM v4 Head and Body Preview models from
local NPZ archives. The evaluator retains the source mesh's vertex and face order,
UDIM coordinates, Head pose correctives and Body swing-twist helper joints.
It skips only zero coefficients and zero weights. The prepared API reuses the
bind geometry and joint centers when identity stays fixed across frames.

The CLI selects Metal by default on macOS. The NumPy CPU option works without
a compiler. The native CPU path uses a C++
toolchain and accumulates the affine skinning terms in FP64 before returning FP32
vertices. The Metal path requires macOS and Lispect. It uses the Metal shader
generated and checked by Lispect and supports up to eight nonzero skinning
weights per vertex. The released Head and Body use at most two and six,
respectively.

## Installation

Install the upstream package in the Python 3.12+ environment that runs
Astrally. This is the upstream revision used for the parity check.

```sh
python -m pip install 'google-gnm @ git+https://github.com/google/GNM.git@aa3c1150a8b0ab75304cd8784a840accb5a47f0c'
```

Download the archives you need from [Google's v4 model repository](https://huggingface.co/google/gnm-v4/tree/main/v4_0).
Astrally reads an explicit local file and performs no network transfer during
evaluation. Google distributes GNM under the [Apache 2.0 license](https://github.com/google/GNM/blob/main/LICENSE).

## Evaluate

```sh
astrally gnm evaluate gnm_head.npz --params pose.npz --device metal -o head.obj
astrally gnm evaluate gnm_body.npz --params performance.npz --device cpu -o body-frames.npz
```

The optional parameter archive accepts the four GNM inputs below. Omitted
inputs are zero. Leading frame axes broadcast, so one identity can drive a
sequence of expressions and poses. The trailing dimensions come from the model
archive.

| Input | Trailing shape | Coordinates |
| --- | --- | --- |
| `identity` | `(identity_dim,)` | Model identity basis |
| `expression` | `(expression_dim,)` | Model expression basis |
| `rotations` | `(num_control_joints, 3)` | Axis-angle radians in the archive's rotation frame |
| `translation` | `(3,)` | Root translation in metres |

The OBJ contains one mesh with quad topology and per-corner UDIM UVs. The NPZ
contains evaluated vertices, triangle and quad topology, and UDIM UVs. Both
outputs are evaluated geometry. Use the original GNM archive and parameters to
edit the pose or expression later. Astrally's existing production controls
apply when exporting from supervised projects.

For repeated evaluation in Python, load and prepare once.

```python
from pathlib import Path
from astrally.gnm import Shape

shape = Shape.load(Path("gnm_head.npz"), device="cpu")
actor = shape.prepare(identity)
vertices = actor.evaluate(expression, rotations, translation)
```

Google's [GNM Head Prediction](https://github.com/google/GNM/blob/main/gnm/prediction/README.md)
can supply these same four fields. Run the image or video predictor upstream
and pass its v4 Head parameters to the evaluator.

## Benchmark

```sh
astrally --json gnm benchmark gnm_head.npz --device cpu
astrally --json gnm benchmark gnm_body.npz --device metal
lispect --json verify src/astrally/direct/gnm_skin.lisp
```

The benchmark times the official GNM NumPy forward pass and Astrally on the
same parameters, weight archive and machine. It uses a fixed identity, a
changing eight-frame pose sequence by default, and unposed, pose-only, sparse
and dense expression workloads. It reports median warmed frame time and
the largest and RMS Euclidean differences across all vertices. The parity
limit is 10 µm per vertex. The 500× speed target is tracked separately.
The FP64 run of the upstream evaluator provides a separate numerical reference
for the RMS positional error of both FP32 paths.
One-time model setup is reported outside the frame timings. The benchmark
does not measure perception, visual identity, rendering or artistic quality.
Lispect verifies kernel index and dispatch bounds. The matched geometry tests
measure floating-point agreement.
