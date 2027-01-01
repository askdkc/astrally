# Google GNM Shape in Astrally

Astrally evaluates the public Google GNM v4 Head and Body Preview models from
local NPZ archives. Astrally owns the archive loader, evaluator, dense comparison
path and mesh export. The evaluator retains the source mesh's vertex and face order,
UDIM coordinates, Head pose correctives and Body swing-twist helper joints.
It skips only zero coefficients and zero weights. The prepared API reuses the
bind geometry and joint centers when identity stays fixed across frames.

The CLI selects Metal by default on macOS. Lispect compiles the model's
parent, deformation-route and UDIM rules for every device choice. The
native GNM source in `gnm_cpu.lisp` evaluates shape and corrective bases,
axis-angle rotations, forward kinematics, twist helpers and CPU skinning.
Astrally's Lispect emitter lowers that source to C for Clang. The CPU
library accumulates basis and skinning terms in FP64 and returns FP32
vertices. Python reads archives and passes arrays to that library.
The Metal path uses the same Lispect pose library and the skinning shader
generated and checked by Lispect. The shader supports up to eight nonzero skinning
weights per vertex. The released Head and Body use at most two and six,
respectively.

## Installation

Use Astrally's standard NumPy environment with Lispect, Z3 and Clang.
The Shape commands load the model archives directly and have no
`google-gnm`, TensorFlow or notebook runtime dependency.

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

The four inputs can also come from
[GNM Head Prediction](https://github.com/google/GNM/blob/main/gnm/prediction/README.md)
or another fitter that exports compatible v4 Head parameters. These commands
evaluate the parameters and mesh data in the supplied archives.

## Benchmark

```sh
astrally --json gnm benchmark gnm_head.npz --device cpu
astrally --json gnm benchmark gnm_body.npz --device metal
lispect --json verify src/astrally/direct/gnm_skin.lisp
lispect --json verify src/astrally/direct/gnm_model.lisp
```

The benchmark times Astrally's independent dense NumPy evaluator and native backend on
the same parameters, weight archive and machine. It uses a fixed identity, a
changing eight-frame pose sequence by default, and unposed, pose-only, sparse
and dense expression workloads. It reports median warmed frame time and
the largest and RMS Euclidean differences across all vertices. The parity
limit is 10 µm per vertex. The 500× speed target is tracked separately.
The FP64 dense pass provides a separate numerical reference for both FP32 paths.
One-time model setup is reported outside the frame timings. The benchmark
does not measure perception, visual identity, rendering or artistic quality.
Lispect verifies the Metal kernel index and dispatch bounds, parent order
and helper joint routing. The matched geometry tests measure CPU and GPU
floating-point agreement. The explicit NumPy device keeps the diagnostic
skinning implementation available for comparisons.
The independent parity check uses the
[pinned upstream source](https://github.com/google/GNM/tree/aa3c1150a8b0ab75304cd8784a840accb5a47f0c)
in a separate test environment and compares all vertices and per-corner UVs.
On Apple silicon, four frames per v4 archive, including a twist past π,
matched the upstream FP64 output within 0.11 µm for Head and 0.78 µm
for Body across CPU and Metal. Triangle and quad indices and per-corner
UDIM coordinates matched exactly.
