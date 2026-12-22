# Intent and rig preflight

Keep the director's words unchanged through handoff. A defect question such
as “how do those four fingers connect?” requests an explanation of the
existing image. It does not authorize four visible tips, a redraw or a rig edit.

- **astrally agent run --task '…' -- PROGRAM** checks before reading the
  creative bundle or spawning PROGRAM. Clear requests still reach PROGRAM
  verbatim, with a separate intent_guard.
- **astrally agent preflight --task '…'** and **astrally_intent_preflight**
  (MCP) check without launching anything. inspect_only requires a read-only
  answer. clarification_required includes a concrete question for the
  director and no executable prompt. Both exit 3 on CLI.
- Provide --target only for a cut, frame or rig version already verified.
  Pass the earlier verbatim restriction as --prior-task while a line
  drawing awaits review. It prevents a follow-up from advancing to color,
  animation, movement, rig changes or replacement. The caller must carry
  that restriction across invocations. Bare approval is not an editing
  instruction; record actual approval in the existing revision-bound review.
- For **direct motion** and **direct reference-motion**, use --director-task,
  --director-target and, if pending, --prior-task. For rig or movement text
  over MCP, select operation rig or movement. Do not translate a question
  into executable structured inputs before preflight. Low-level jobs that
  already receive vetted data remain compatible. Providers invoked outside
  Astrally's guarded entry points are not sandboxed by this check.

This is a bounded deterministic Japanese/English guard, not a general
guarantee of intent recognition. If the calling agent is still unsure
after a ready result, stop rather than guess. Inspect actual camera
visibility and bone ownership rather than forcing a visible finger count.

## Locomotion acceptance

For motion recreation, see [the second study](https://x.com/nabe_ai_dev_pt/status/2135025955135721672)
and [the 29-joint walk and run references](GaitReferences.md). Use the BVH and
estimated mechanics to plan timing. Collect new evidence on the saved target.
The reference sheet cannot establish target contacts or forces.

See [the original article](https://x.com/nabe_ai_dev_pt/status/2134499594671366246)
and [the author's gait-motion samples](https://github.com/na-bey/gait-motion).
Use the anatomical joint center, not the outside bony landmark or costume
silhouette. Measure pelvis travel and rotation separately from the chest.
At target rig scale, keep thigh and shin lengths fixed. Declare the heel,
ball or toe per foot per frame; allow pivot transfer and actual flight.

Run **astrally direct gait-audit evidence.json --source saved-motion.bvh**.
The JSON evidence contract is astrally.gait-evidence/1:

- source_sha256 of the sampled revision, fps, floor_z,
  coordinates: world-m-z-up, kind: walk/run/transition,
  and travel: in_place/world.
- positions: aligned arrays of world XYZ metres. pelvis is the midpoint
  between hip rotation centers. Additional tracks hip, knee, ankle,
  shoulder, heel, ball and toe each end in _left or _right. Foot witnesses
  come from evaluated geometry or explicit rig markers, not ankle height.
- bind_lengths: fixed target-rig lengths in metres with keys left_upper,
  left_lower, right_upper, right_lower.
- contacts: left and right arrays, each value heel, ball, toe or null.
  Use the authored contact schedule; do not derive it from candidate
  errors when judging a shot.

The audit separates same-pivot slide, floor penetration, foot height,
real flight, double support, bind-length drift and pelvic/chest motion.
In-place samples are diagnostic_only (exit 3) even if other checks pass.
**direct motion --gait-evidence …** blocks mismatched, rejected and
diagnostic-only evidence for rendering. A technical pass is not artistic
approval. Evidence is for a sampled artifact, not authenticated capture;
recompute it after source changes. The thresholds are engineering defaults,
not human norms, and the audit does not infer forces or plantar pressure.
