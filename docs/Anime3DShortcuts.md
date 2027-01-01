# Anime 3D CG · reusable production notes

At the start of each anime 3D job, identify the most expensive uncertain step.
Pick the applicable trial below and state what it could save, what must stay
fixed and which view could disprove it. Keep the approved character design,
artwork, rig, reference and review requirements. Never apply a previous
character's dimensions, style or approvals to a new brief by default.

Compare the best saved baseline and one reversible candidate at the same
resolution, lighting, pose, expression and cameras. Reserve a nearby angle
before fitting. Compare the weakest view and protect every previous pass.
Record the source, revision, edit time, compute time, rework, matched images,
regressions and decision in the character pack. Only claim a speedup after
measuring both paths to the same quality. Recheck hidden surfaces, the
opposite side and the reopened export. These are trials, never automatic
approval. Keep this briefing out of blind review.

## Mandatory face-to-face check

Run `astrally face-to-face face-edges.json` or `astrally_face_edges` for every
anime character revision. Check all eight views on the reopened model with the
same locked reference cameras. Every visible part including each eye, iris,
brow and ear independently needs boundary F1 ≥ 95% at two native pixels.
Compare the previous and new outlines and inspect regressions. Missing artwork
requires new independent reference proposals. Drafts cannot grant approval.
See [the evidence format](FaceEdges.md). Retain the stricter production checks.

## Separate head trial · 頭部と全身の比較

When clothing reads well but hair loses its shape, try the
[0xCheshire](https://x.com/0xcheshire/status/2137553177897746551) comparison
in [Character 3D](../.agents/skills/japanimation-workflow/references/character-3d.md#compare-a-full-body-and-a-separate-head).
Compare one lock from a separately fitted head against the untouched body
assembly. Reserve a rear diagonal that exposes the ear and nape. Check the
original palette and count preparation, alignment and rework in both timings.

## VHBM · 髪型を変える

For braids and restyling, try the [straight hair trial](../.agents/skills/japanimation-workflow/references/character-3d.md#style-straight-hair-with-vhbm).
Move one tie and compare the time and fit with editing the existing locks.
Check the underside of each crossing and preserve the hairline.

## Turntable references and hair texture · 回転資料と髪の質感

For img2threejs, 8方向から3D化 or an interactive textured character GLB,
offer the [hybrid workflow](Img2ThreeJS.md). Start with `astrally_img2threejs({})`
or `astrally_plan(ids=["hybrid-turntable"])`. Keep the part-based seed separate
from the finish. Check for a second face by looking up at the nape, with and
without pigment. A clean horizontal turn can hide a duplicated mouth.

Before modeling from a turn, inspect the ideal 360° sample. Use
[`board turntable`](ImageBoard.md#turntable-diagnostics) or
`astrally_turntable` for a registered clip. Pin the original panel alone.
A repeated close-up adds detail to inspect but no new camera angles. Check
for pauses and blinks, measure yaw from landmarks and reserve intermediate
angles before fitting. Keep a separate head region in full-body tests.

[Zarame](https://x.com/zaramentic/status/2135735519447597542) traced rough
rear hair to the reference. [Momotomo](https://x.com/momotomo1/status/2135916523273552311)
reports fitting a coarse model to a generated turntable and repainting the
unwrapped hair as one image. The reported 95.6% is a whole-body silhouette
average over 120 views. That average cannot show whether a particular lock
or eyelid matches in profile.

* **Check the reference first.** Compare matching poses at the start and end
  of the turn. Track the parting, lock tips and ear coverage through both
  rear diagonals. Record the frame IDs, measured angles and native head size.
  If a lock changes sides or disappears without occlusion, resolve the
  conflicting drawings before fitting. Seek a dedicated head turn when the
  full-body frames lack detail. Keep generated views as drafts until reviewed.
* **Fit in clay.** Use the approved views to fit one editable assembly.
  Reserve an intermediate rear angle for comparison. If a gap closes or a
  tip crosses the ear at the wrong angle, correct the modeled locks before
  painting. Inspect the face and hair separately from the body silhouette.
* **Try one shared hair map.** On a copy, pair matched renders with the
  source close-ups. Mark roots, tips and paired seam edges on a UV guide.
  Repaint strand color across the flattened layout in one pass. Keep
  shadows and highlights out of the pigment. Label inferred detail and
  apply the revised map to the same mesh. Reopen and compare the full turn,
  including the reserved angle, under left, right and rear light. Look for
  broken strokes at seams and highlights that stay painted in place.

In a 240-frame technical trial the same mesh averaged 95.46% silhouette
overlap yet missed 95% in 70 frames. The sharper UV repaint changed the
eye shape and headset rings. Keep the scan, repaint and clay side by side.
When a ring deforms in profile, inspect the underlying surface and UVs
before repainting. Recheck all frames for lost passes with `--previous`.

## Face · 顔と目

[ineongo process](https://x.com/ineongo/status/2135627969645494296) and
[turntable](https://x.com/ineongo/status/2135615055479914738) show a bare
head. For the A/B studies the director chose this base shape. Compare the
front at frame 61 of the process clip and near profile at frame 141 of the
turntable. Check a separate oblique before grooming. Register ear line,
crown, cheeks, eye opening and chin. Establish the whole skull in clay.
Fit eyelids, sclera, iris and tapered lashes on a shared section that continues
into the temple. Check pupil width in both profiles, far-eye occlusion, rear
lash leaks and hair overlap with the groom on and off. Capture eight separate
head views from one revision in addition to the full body.

[ineongo depth and normal proposal](https://x.com/ineongo/status/2135007776183316592)
suggests a quick relief from the front drawing. If depth and normals are
available, register to the same crop, mask, units and axis convention.
Check depth gradients against the normals. Use plausible regions to seed
editable volume and compare with the oblique and profile. Treat hidden
geometry as unknown. Maps rendered from the candidate diagnose its slopes
and depth and cannot independently validate it.

## Hair · 髪

[Deri's plugin report](https://x.com/Deri144153457/status/2135348456118010079)
describes retaining shading during subdivision. Test a coarse guide cage
first. Lock parting, roots, major tapered clumps, gaps and asymmetric tips.
Duplicate a representative lock, subdivide, compensate shrinkage and transfer
interpolated normals while respecting sharp edges and creases. Compare the
outline, tip positions, highlight flow and seams in side light from both
directions and rear light before spending on the full groom. Keep the cage
editable. Plugin implementation and speed are unverified.

## Body · 姿勢と関節

[HinokaAni's topology notes](https://x.com/HinokaAni/status/2135282388603224334)
place loops around the glutes, knees, ankles and individual toes. Check
pelvis support, ear over shoulder, knee bend direction and heel/toe contact
in the intended pose from front, oblique and side before fitting clothes.
Use the approved pose as the target. On a rigged copy test deep flexion,
heel lift and toe roll for collapse, sliding, penetration and volume loss
before increasing mesh density.

## Adult secondary motion · 成人キャラクターの二次動作

For a confirmed adult character with an approved rig, use the optional
[Tawawa reference bake](TawawaEngine.md) to compare the timing and amplitude
of torso secondary motion. Compare the reopened Blender action against the
existing animation at the same cadence. Inspect profile silhouette, settling
and clothing clearance throughout the clip.

## Local corrections · 部分修正

[YKO's tool report](https://x.com/YKO_japan/status/2135562470181970179)
covers silhouette edits, partial remeshing, edge flow and density. Mark the
residual on matched views, isolate the smallest connected patch, pin its
boundary and try moving existing vertices first. Remesh only where flow is
insufficient. Check joins, normals, UV seams, weights, shape keys and
deformation on a copy. Reject topology changes if correspondence cannot
be restored. Audit the same defect across the entire assembly.

## Texture and movement · 質感と表情

The supplied StudioYebisu clip (2135221016347770880, 6.4 s, silent,
SHA-256 5afaf5bbf684b61e8d9be03db1af70408ff9a5f876b646b0fca6a4f246ea1cc2)
shows front at 0 s, closed lids near 0.77 s, opposite turns around 1.54
and 3.08 s and a return near 6.15 s. Use those moments as visual checks
for lid closure, iris highlights, fringe overlap, layered hair highlights,
ear jewelry and consistency on return. The footage does not establish
the modeling method, rig, software settings or labor time.

Compare clay, flat palette, UV pigment and lit material on the same mesh.
Orient hair UVs root to tip and garment UVs along panels. Separate pigment
from light and label inferred back detail. Reopen the GLB, check embedded
textures against the saved maps, inspect seams and relight. When motion is
in scope inspect continuous playback of a blink and both head turns. A
camera orbit alone cannot check eyelids, weights or secondary motion.

## Lessons from the A/B standing studies

* Compare the material IDs between both visible zipper tapes at several
  intermediate angles. The regular 45° interval missed a shoulder leak at
  300°. For two intersecting garment lofts, sample the outer surface of both
  along the same shoulder sections. Fit a single continuous yoke and model
  the inward zipper fold. Verify each yoke has one connected component.
* Check the top contour near the part at small yaw changes. A fitted cap
  envelope reduced a 30-pixel jump to 2 pixels in A's 1024-pixel view at 30°.
  Check the root with the hair on, then inspect the skin and the backing
  separately. Do not infer a closed seam from that contour test.
* For a hand seen edge-on, maximize agreement with the drawing's wrist
  rotation. Counting separated finger silhouettes can reward excess splay.
* For a creation-time claim, first reproduce the reference GLB from its
  source and verify its hash. Warm each version, alternate fresh processes
  and retain individual wall times. Include the revised geometry in the
  measured export. A faster build on one outfit need not repeat on another.
