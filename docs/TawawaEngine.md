# Tawawa Engine for anime 3D CG

Use this optional motion reference when direction calls for soft-tissue
secondary motion on a confirmed adult character with an approved design and
rig. Tawawa is a browser simulator built around its own coarse torso mesh.
The reference bake samples its standing or walk driver at a fixed 720 Hz and
stores the two patches' displacements at 60 fps.

[Upstream architecture and limits](https://github.com/Cartelet0423/Tawawa_Engine/blob/f0e52b96778b6b9a628893f040261b98a58e9bd0/docs/ARCHITECTURE.md)

## Bake a reference

MCP clients can pass the underlying motion brief to `astrally_plan`, such as
“add torso follow-through during an adult character's walk”. The plan surfaces
Tawawa without requiring its name in the brief. Read the guide with
`astrally_guide(name="tawawa")` and call
`astrally_tawawa_bake(out="review/tawawa-walk", adult=true, preset="walk", frames=60)`
when the character is confirmed adult. Use a fresh output directory whose
parent exists. The tool returns project-relative paths to the mesh cache and
Lispect receipt.

Astrally packages the pinned solver and reference mesh. A bake runs offline
with Node.js 22 or later, Lispect and Z3.

```sh
astrally --json tawawa-bake tawawa-walk --adult --preset walk --frames 60
```

The command checks the exact source and model hashes before running the solver.
It writes a new take containing:

- `displacements.f64le` with float64 XYZ offsets in meters, laid out by frame
  and then by coarse-mesh vertex ID in the order recorded in the report.
- `reference.json` with the preset, source and cache hashes, vertex IDs,
  timing, patch-volume and displacement measurements, and Lispect receipt.
  The first sample is at 1/60 second. Axes follow the upstream mesh, with Y up.
- `torso.obj` and `motion.mdd` with matching vertex order. The MDD contains
  absolute float32 positions and a 60 fps time table.
- `checks.lisp` with frame coverage, both cache sizes, fixed timestep,
  replay count and the measured 500× threshold verdict.

The MDD is reopened and compared with its encoded positions and timestamps.
Three fresh solves must produce identical displacement bytes. The benchmark
compares the median solve time, including VM initialization and serialization,
with the median of 21 warm file reads that verify the entire cache. This
measures reuse of an unchanged clip. Fresh solves for a different preset or
duration require a new bake. The receipt covers the observed timing arithmetic
and cache coverage. Byte equality measures replay fidelity. Motion quality
depends on the approved character, shot and direction.

## Compare on the approved rig

On a standalone installation, pass an explicit target binding to bake
`motion.mdd` for an approved mesh copy. In a gateway-managed production use the
registered workflow for character changes.

```sh
astrally tawawa-bake mapped-walk --adult --preset walk --bind torso-bind.json
```

The binding uses ordered target-local rest positions in the destination mesh's
vertex order. The 3×3 matrix converts upstream displacement vectors into target
local axes and units. Each source pair contains a Tawawa coarse-mesh vertex ID
from the reference report and a weight. Per-target weights sum to at most one.
Unmapped vertices retain their rest positions. This synthetic binding shows
the schema. Use actual rest positions, axis conversion and reviewed weights
from the approved target.

```json
{
  "schema": "astrally.tawawa-bind/1",
  "positions": [[0.0, 0.0, 0.0], [0.0, 0.1, 0.0]],
  "source_to_target": [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
  "weights": [{"target": 1, "sources": [[100, 0.5]]}]
}
```

Load the MDD on a copy with the matching vertex order and calibrate the
frame offset against the first 1/60-second sample. Check the deformation
before stacking other rig effects. Compare timing, magnitude, profile
silhouettes, settling, clothing clearance and intersections across all frames.
Review the reopened Blender action, including the adjacent cuts. Garment
support and moving shoulder collisions are outside this bake. Keep any
production fit, playback and independent review gates.

Tawawa's software is MIT licensed. The upstream torso and mesh-derived data
are based on HyeonE's *basemash_female_facetypeC* and retain CC BY 4.0. Keep
attribution with any shared derivative data. Astrally includes the pinned mesh with its attribution.

[Upstream licensing and attribution](https://github.com/Cartelet0423/Tawawa_Engine/blob/f0e52b96778b6b9a628893f040261b98a58e9bd0/docs/LICENSING.md)
