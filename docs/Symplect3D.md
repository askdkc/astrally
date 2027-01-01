# Local symplect3d integration

Astrally vendors [symplect3d](https://github.com/tuzuminami/symplect3d) v0.5.0
and its locked Cargo dependency graph under `native/symplect3d`. Source,
examples, guides, dependency licenses, and the optional `wgpu` and
`adult-motion` feature code stay local. `Cargo.lock` and the crate's Cargo
configuration make builds offline and reproducible. `UPSTREAM.md` records the
release and source commit.

Build the CPU engine from the vendored source. The optional GPU feature also
builds from vendored crates and needs a supported GPU runtime.

An editable installation uses the checkout directly. For a wheel installation,
install the matching release's `native/symplect3d` and `native/symplect-garment`
directories under `<sys.prefix>/share/astrally/native/` in the same Python
environment, including `.cargo/config.toml` and `vendor/`. Exclude existing
`target/` directories. The build requires write access there.

```sh
astrally symplect3d status
astrally symplect3d build
astrally symplect3d build --wgpu
```

For one upstream `qa.json`, Astrally translates the measured dimensions,
geometry-parity count, Clay chroma counts, checksums, and pass bit into bounded
integer facts and proves them with Lispect:

```sh
astrally symplect3d check work/symplect3d-r01/qa.json --proof work/symplect3d-r01/proof.json
```

Astrally first runs the vendored engine's `verify` against the proof, checks
that the report is a listed artifact and agrees with the verified frame, then
passes the measured integer QA fields to Lispect. This proves the report facts
only; it does not certify artistic quality or replace Astrally's production
review.

## Blender garment caches

The CPU adapter in `native/symplect-garment` links the pinned crate and
compiles its continuous contact predicates from the same checkout. Run
`astrally symplect3d build` once. The command now builds both binaries offline.
Keep existing Blender, Fiber and ThreadFit paths available. Use a saved working
copy and a fresh directory for each take. Follow host supervision for protected
projects. These commands exercise an isolated technical fixture.

```sh
bridge=src/astrally/costume/symplect_blender.py
work=build_output/scarf-test
blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  -P examples/symplect3d/scarf.py -- "$work"
blender -b --factory-startup --disable-autoexec "$work/scarf.blend" --python-exit-code 1 \
  -P "$bridge" -- export "$work/scarf-config.json" "$work/scarf.json"
astrally symplect3d garment "$work/scarf.json" "$work/solver"
astrally symplect3d garment-check "$work/scarf.json" "$work/solver"
blender -b --factory-startup --disable-autoexec "$work/scarf.blend" --python-exit-code 1 \
  -P "$bridge" -- apply "$work/scarf.json" "$work/solver" "$work/review"
```

The scarf uses the isolated front view in [Mio's wardrobe](../examples/character-artwork/mio/costume.png)
and a cropped, capped collision copy from the [sample library](../examples/fab-assets/README.md).
The two tails are simulated. The knot and neck band are rigged and outside the
contact audit. Depth, scale, fabric and 60 Hz stress action are study choices.
Use a config like this for your own scene.

```json
{
  "first": 1, "last": 60, "body": "Body", "samples_per_frame": 4,
  "substeps": 8, "iterations": 12, "max_pin_m": 0.0001, "max_strain": 0.10,
  "clearance_m": 0.0002, "body_clearance_m": 0.0002,
  "layers": [
    {"name": "Skirt", "pins": [0,1,2,3],
     "fabric": {"thickness": 0.0005, "area_density": 0.14,
       "weft_stiffness": 2500, "warp_stiffness": 3500, "shear_stiffness": 60,
       "bending_rigidity": 0.000008, "damping": 0.002, "friction": 0.45, "drag": 1.1}}
  ]
}
```

- Export a fixed-topology deforming stack in Blender world coordinates, Z up.
  Use local mesh objects and zero-based vertex IDs. The adapter records the file
  digest, original polygon indices, per-loop UVs, material slots and assignments,
  group weights and armature binding via hashes. Triangles use the base mesh's
  fixed tessellation. Mesh order and polygon loops must survive every sample.
  Use a triangulated working mesh for nonplanar faces whose render diagonal
  could flip. Avoid dynamic topology, unreviewed seam welding and double solving.
- The JSON version is `astrally.garment/1`. Each mesh has a name, triangle
  indices and ordered `samples[time][vertex][xyz]` in metres. For a layer,
  `rest` optionally gives one unstressed position per vertex. Otherwise the first
  sample is rest. Evaluated positions drive pin IDs unless explicit
  `targets[time][pin][xyz]` are provided. In the Blender export config use
  `pin_object` to take those targets from a separate corresponding rigged
  object. For a recorded baseline use `--audit` on both garment commands.
  Pinned audits require explicit targets from the unmodified rig. Audit reads
  all samples even after a contact or threshold failure. Never apply an audit.
- Omit the body for free sheets. A single regular, rectangular row-major rest
  grid uses Cloth. If a grid encounters self-contact the adapter discards
  that attempt and restarts from the original input with LayeredClothWorld.
  Use `self_contact: true` for folding sheets from the start. An irregular
  mesh, multiple layers or a body always selects LayeredClothWorld. The body
  must be closed with consistent winding for inside tests. Keep positions within
  ±64 m and clear initial gaps. The layered solver requires at least 0.2 mm
  contact distance and 0.8 mm minimum rest triangle altitude for self-contact.
  Fabric uses upstream SI units with required thickness in metres and cotton
  defaults. Arbitrary mesh springs average warp and weft, ignoring shear
  stiffness.
- Following the distance offset in [Codimensional IPC](https://ipc-sim.github.io/C-IPC/),
  the local XPBD solver reserves `(thickness_a + thickness_b) / 2` between
  mid-surfaces. Use zero for the solid side of a body contact. Two 0.5 mm
  sheets require 0.5 mm. The 0.2 mm solver clearance raises the target to
  0.7 mm. Only this extra clearance can compress. Set `clearance_m` for
  cloth pairs and self-contact, and `body_clearance_m` for body contacts.
  Both default independently to 0.0002 m. A 0.5 mm sheet next to a solid
  has a 0.25 mm floor and a default target of 0.45 mm.
- The constructor rejects initial crossings and runs `separate_at_rest`
  before the first sample. It corrects insufficient physical separation
  using inverse masses without advancing time or introducing velocity.
  The body, pins and rest data stay fixed. An infeasible placement or a
  first pin target inconsistent with the initial placement fails the solve.
- Sample at 1, 2, 4, 8 or 16 times scene fps, up to 1000 samples including
  endpoints. Substeps are per sample. Iterations affect the layered solver.
  CCD tests linear world-space segments between saved samples using swept box
  trees, nonincident vertex/triangle and edge/edge tests. Inspection refits
  the same BVHs at each step. The query radius covers both contact
  thresholds and the current nearest-distance bound. A separating direction must
  prove the required separation at both ends of a linear interval for all
  projected corner pairs. Otherwise CCD subdivides and repeats. It rejects
  unresolved intervals conservatively at its depth or work limit.
  The norms of affine
  pin errors and edge vectors reach their maxima at endpoints. Strain is peak
  positive relative edge extension including tessellation edges. Nonlinear
  rig motion and animated object transforms between samples need their own
  playback checks. Increase the saved rate if a straight chord crosses a fold.
- `cache.json` holds the run header and per-sample results. `hits` and
  `swept` use body, inter-layer, self order. Body hits include inside vertices.
  The same order applies to `minimum_m` (sample distance), `gap_m` (sample
  distance minus the physical offset), `thickness` and `thickness_swept`.
  Minima are taken independently across eligible pairs, with null for no
  pair. A negative gap fails. Thickness and swept counts are feature events,
  so several can refer to the same region. The summary's `contact` block
  aggregates sample minima, event counts and interval coverage. A row's
  `sample_ok` describes its pose and `interval_ok` describes the preceding
  interval (null on the first row). Both contribute to `ok`.
- `sample_contact`, `interval_contact` and the overall `contact.status`
  distinguish `penetration`, `below_target` and `pass`. With 0.5 mm sheets
  and 0.2 mm clearance, these correspond to interior distances of 0.3,
  0.6 and 0.8 mm respectively, even when both endpoints meet the target.
  The first fails the physical check. The second is advisory and can
  coexist with `technical_pass: true`. The counts in `below_target` and
  `below_target_swept` include physical violations. The advisory target
  is rounded to cache precision after adding the allowance. Physical
  separation uses the solver's fabric values.
- Rebuild the engine and regenerate older caches before applying them in Blender.
  A rejected solve stops. `last-good.json` stores the final contiguous clean
  pose when one exists. Restart from the source to restore velocities.
  A fresh replay compares the canonical cache SHA-256 in eight words and checks
  frame order, coverage, limits and contacts in Lispect. The native geometry
  and hash functions are trusted measurements. This proves numerical facts
  only. A missing report, failing replay or missing `reopened.json` blocks use.
- Apply appends an overwrite Mesh Cache modifier in a separate review blend.
  Retain its adjacent PC2 files. Reload checks every sample against the source
  and simulation within 1 µm. Both verification and Blender reload also
  audit the actual playback coordinates with the same native engine and
  thresholds, including CCD. The independent measurements appear as
  `playback_contact` in `report.json` and `reopened.json`. A physical
  violation fails even within that 1 µm playback tolerance. Keep the
  adapter with its sibling `garment_protocol.py` and the matching binary.
  The source rig remains editable. Disable the
  cache for rig edits and export again. Check the registered artwork, hem,
  attachment and motion visually at speed, in slow motion and from the side.
  Keep art review and director approval separate.
- Standalone project MCP exposes `astrally_symplect3d_garment` with relative
  `source`, `out` and `action` of `simulate`, `audit`, `verify` or
  `verify-audit`. Supervised hosts retain the existing gateway policy.
  Run `python -m pytest tests/test_symplect_garment.py` for the native tests.
  The stored Mio strips reproduce the old 0.255 mm failure, the 0.700 mm
  valid pose at 1.25 and the interior contact from 2 to 2.25. With
  `RUN_BLENDER=1` the round trip covers the full scarf for 237 samples and
  236 intervals, including the original rig targets and reopened cache.

For the sample only, compare against Blender Cloth with the same camera, studio
light, 60 Hz rig, mass per area and anchor IDs. This baseline uses quality 12,
self-collision and Blender's own stiffness model. The two solvers do not share
a stiffness calibration. The unmodified rig supplies the independent targets.
Render time is excluded from the evaluation timer.

```sh
blender -b --factory-startup --disable-autoexec "$work/scarf.blend" --python-exit-code 1 \
  -P examples/symplect3d/classic.py -- "$work"
astrally symplect3d garment --audit "$work/classic/samples.json" "$work/classic-audit"
```

A failing baseline returns 2. Check the results even when the silhouettes
look plausible. The measured example had excessive pin drift and edge strain.

Render the first frame from the reopened copy for the sample's front mask.
The script uses a fixed registration at 1 mm per reference pixel. It measures
the scarf's outer shape and opening only. Inspect folds and motion separately.

```sh
blender -b --factory-startup --disable-autoexec "$work/review/review.blend" \
  -o "$PWD/$work/front-####" -F PNG -f 1
python examples/symplect3d/outline.py "$work/front-0001.png"
```
