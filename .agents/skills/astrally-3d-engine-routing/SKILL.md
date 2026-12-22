---
name: astrally-3d-engine-routing
description: Choose Sculta or Blender per component for Astrally 3D creation, stage repeated solids with an approved Blender master and verify a saved handoff. Use for new assets, mixed assemblies and revisions.
---

# 3D creation workflow

Follow [CG production](../astrally-cg-production/SKILL.md) for artwork, source pins,
fit and independent review. Preserve the [Blender setup choice](../../../docs/WorldHarness.md#blender-mcp-setup).
After artwork approval, split each asset at the boundary between rigid geometry
and deformation. Record the owner, protected features, size, pivot and closest
camera for each part. Run `astrally --json create-3d parts.json --plan` before
building. See the [recipe and checks](../../../docs/3D-CREATION-WORKFLOW.md).

For real-time shorts, use the optional [shorts plan](../../../examples/shorts.parts.json)
to bind each sound or motion cue to a part and a detail to protect. Run the
same `--plan` command with Lispect and Z3. Follow `shorts_workflow.steps` on
the reopened world. Compare wire, clay and final at the same camera and time.
Keep held cel poses separate from the camera clock. The proof covers the
schedule and resolution pair only. Review full playback independently.

| Component | Geometry | Check before detailing |
| --- | --- | --- |
| Measured housings, pipes, stage modules, tableware | Sculta | Sections, holes, thickness, joins and clearance |
| Buckle, jewelry or rigid prop attached to a character | Sculta blank, Blender attachment and finish | Contact and silhouette through a turn and deep bend |
| Hero vehicle body, face, body, hair, garments, foliage, terrain | Blender | Approved shapes from opposing views, deformation and silhouette |
| Optional Humanoit character, face, groom, clothing or rig | [Pinned source and GLB → Blender](../../../docs/HumanoitCharacterWorkflow.md) | Preserved export channels, rig, materials and held-out views; no auto-approval |
| Hands authored in Humanoit | [Humanoit GLB → editable Blender](../../../docs/HumanoitHands.md) | Reopened finger deformation, opposite-hand isolation, art and grip review |
| Optional motion on an approved character or rig | [UniMate → Blender action](../../../docs/UniMateMotion.md) via `"performance": "unimate"` | Check rights (released weights are CC BY-NC 4.0), canonical pose, joint order, timing and contacts on a copy |
| Rig, fluids, volumes, FX, camera, lights and motion | Blender | Playback, occlusion, contacts and temporal stability |

For each part in `surface_plan`, [assign detail at the closest framing](../../../docs/3D-CREATION-WORKFLOW.md#形状と質感を分けて設計する).
Keep the editable base mesh simple while preserving silhouette, contact and
deformation. Use subdivision selectively for curvature, geometry or true
displacement for visible relief, and normal or bump maps for fine shading.
Keep pigment, roughness and scattering separate. On the reopened revision,
compare neutral geometry, relit materials and shot lighting at the same
camera, time and exposure. Check indirect light and playback at delivery scale.

1. Reuse character masters only while they pass the current [art review](../astrally-image-board/SKILL.md#character-art-quality-gate). Change only the needed layers. Keep an existing
   finished object in Blender even if it started as a solid. Never feed a finished
   asset back through Sculta. Preserve the editable master and the script separately.
2. Check the installed `sculta spec`. Test one representative module before placing
   a bank of identical copies. Author internal features in the script, share
   whole repeated modules with `positions_m`. Inspect warnings and verify intended
   cuts and clearances. Keep explicit UVs and maps for textured surfaces.
3. Run `astrally --json create-3d parts.json -o stage-01.blend`. Check the reopened
   extents, placements and master objects. Use [Blender specialists](../blender-core/SKILL.md)
   for topology, UVs, materials, grooming, rigging and animation. Bind attachments
   explicitly. Test a reverse view, a representative edit and the extreme pose.
   For residual directional contact between two consistently ordered 3D cloth
   panels after the Blender motion pass, use [ThreadFit contact finishing](../../../docs/ThreadFitContact.md).
   Keep the source model and inspect the separate candidate on all shot frames.
4. Review a cheap timed preview at delivery cadence. Choose Eevee for a suitable
   cel look or Cycles for physically based light. Verify Metal when required.
   Preserve established world and native render contracts. Inspect relighting,
   shadows, focus and motion at the target resolution before the approved render.
5. A staging success leaves visual review open. Recheck all affected instances
   and the whole model after a defect. Repeat artwork fit, original-video comparison
   when applicable, and independent review on the saved revision. Measure time
   through acceptance, keeping geometry, appearance and playback results separate.
