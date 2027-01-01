# Tawawa Engine for anime 3D CG

Use this optional motion reference when direction calls for soft-tissue
secondary motion on a confirmed adult character with an approved design and
rig. Tawawa is a browser simulator built around its own coarse torso mesh.
The reference bake samples its standing or walk driver at a fixed 720 Hz and
stores the two patches' displacements at 60 fps.

[Upstream architecture and limits](https://github.com/Cartelet0423/Tawawa_Engine/blob/f0e52b96778b6b9a628893f040261b98a58e9bd0/docs/ARCHITECTURE.md)

## Bake a reference

Use a standalone Astrally installation, Node.js 22 or later, Lispect and Z3.
Run outside any protected production project. A gateway-managed project
continues through its registered production workflow.

```sh
git clone https://github.com/Cartelet0423/Tawawa_Engine.git Tawawa_Engine
git -C Tawawa_Engine checkout --detach f0e52b96778b6b9a628893f040261b98a58e9bd0
astrally --json tawawa-bake Tawawa_Engine tawawa-walk --adult --preset walk --frames 60
```

The command checks the exact source and model hashes before running the solver.
It writes a new take containing:

- `displacements.f64le` with float64 XYZ offsets in meters, laid out by frame
  and then by coarse-mesh vertex ID in the order recorded in the report.
- `reference.json` with the preset, source and cache hashes, vertex IDs,
  timing, patch-volume and displacement measurements, and Lispect receipt.
  The first sample is at 1/60 second. Axes follow the upstream mesh, with Y up.
- `checks.lisp` with the frame coverage, cache size, fixed timestep, replay
  count and measured 500× threshold verdict.

Three fresh solves must produce identical displacement bytes. The benchmark
compares the median solve time, including VM initialization and serialization,
with the median of 21 warm file reads that verify the entire cache. This
measures reuse of an unchanged clip. Fresh solves for a different preset or
duration require a new bake. The receipt covers the observed timing arithmetic
and cache coverage. Byte equality measures replay fidelity. Motion quality
depends on the approved character, shot and direction.

## Compare on the approved rig

Use the reference timing and magnitude to author a candidate action or
corrective deformation on a copy of the approved rig. Tawawa's vertex IDs are
local to its topology. A geometry transfer requires an explicit
correspondence and axis mapping for the target rig. Start with a brief
movement and recovery. Compare the existing animation and the candidate at
matched camera, pose, lighting and cadence. Inspect both sides, profile
silhouettes, settling, clothing clearance and intersections across all frames.
Review the reopened Blender action, including the adjacent cuts. Garment
support and moving shoulder collisions are outside this bake. Keep any
production fit, playback and independent review gates.

Tawawa's software is MIT licensed. The upstream torso and mesh-derived data
are based on HyeonE's *basemash_female_facetypeC* and retain CC BY 4.0. Keep
attribution with any shared derivative data. The upstream mesh stays in the
local checkout.

[Upstream licensing and attribution](https://github.com/Cartelet0423/Tawawa_Engine/blob/f0e52b96778b6b9a628893f040261b98a58e9bd0/docs/LICENSING.md)
