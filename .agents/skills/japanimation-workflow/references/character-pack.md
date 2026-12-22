# JAPANIMATION character reference pack · キャラ資料パック

Use one pack per character and revision. Start with the director's actual request,
the intended use, the cast and the approved originals. Record three identifying
features or fewer. Ask another artist to locate the evidence for the profile,
back and smile. Mark any detail they would have to invent.

## Choose the next action

| Situation | Action and stopping point |
| --- | --- |
| Question, critique or ambiguous revision | Run `astrally_intent_preflight` with the original words and any pending restriction. Respect inspect-only and clarification results. |
| New character or standalone settei | Use `astrally_japanimation` with `{"plan":["model-sheet"]}`. Compare two distinct front and three-quarter designs. Separate maker, art director and visual QA. Stop a sheet-only task at its requested scope. |
| Only head studies, a collage, video or partial views | Map visible details to the worksheet. Label observed, inferred, missing and rejected views separately. Preserve asymmetry. Get master approval before building one editable design model and capturing the missing angles. |
| Mixed revisions, inconsistent scale or conflicting views | Separate revisions. Check registration, pose, lens and scale. Use Sheet 01 for body proportions, then 02 for the head. Preserve approved art and refer unresolved design conflicts to the director. |
| Rejected master or faulty projection | Archive a rejected design and restart the candidates from the protected brief. For projection errors repair the shared source, reopen and recapture all angles. Never promote a legacy face preset to fill a gap. |
| Approved character, costume change or new shot | Reuse the exact approved identity. Isolate changes on a new revision. Trace effects through hair, attachments, contacts, palette and existing shots. Repeat affected reviews. |
| Different anatomy, medium or missing capability | Describe what the feature does and how to test it. Propose equivalent evidence for a nonhuman joint, silent performance or other exception. Record limits, keep unmet checks open and obtain direction for changes to the brief. |
| Unfamiliar defect | Save a reproducible example and protect the best revision. Compare alternatives on the same frames. After three verified misses use the independent redesign procedure in AGENTS.md. Carry the verified fix, scope, counterexample and regression check back into the relevant guide. |

## Production handoff

1. For a requested build use `{"plan":["character-modeling"]}`. Pass the full
   `character_prompt`, pack, worksheet, character ID, project root and approval
   state to the maker. Use `{"plan":["face-library"]}` for head diagnostics.
   The CLI equivalents use `astrally docs japanimation --plan ID`.
2. Before production modeling resolve Sheets 01–06. Keep the v3 board's eight
   full-body projections and five studies intact. The separate eight head
   projections, tilts, construction, 12 expressions, mouth shapes and material
   tests have their own evidence. Record planned tests as pending until run.
3. Use `astrally_check` on the actual master and sheet JSON at their respective
   stages. For shots lock the complete board, obtain director GO and run
   reference preflight before reconstruction. Use `astrally_fit` for comparisons.
   Those checks do not validate this entire pack or grant artistic approval.
4. After model and fit approval agree Sheet 07 limits, rig and test deformation.
   After rig approval review every Sheet 08 clip at delivery speed. Record
   technical results, independent reviews and director decisions separately.
   Hand off the exact revision, source files, observations, open issues and next check.

## Examples and short-context access

Use `astrally_guide` with name `character-sheet-01` through `character-sheet-08`
for a single worksheet section. Read `character-modeling` for the complete form
and modeling notes. Clients with resources can open the supplied originals below.

- `astrally://japanimation/character-production-reference-pack.pdf` · [Specification](../../../../docs/assets/japanimation/character-production-reference-pack.pdf)
- `astrally://japanimation/shino-turnaround.webp` · [Body and head](../../../../docs/assets/japanimation/shino-turnaround.webp)
- `astrally://japanimation/shino-expression.webp` · [Expression, rig and color](../../../../docs/assets/japanimation/shino-expression.webp)

Shino illustrates layout. Four body angles, four level head angles, two tilts
and eight expressions leave gaps. The height label and ruler disagree. Confirm
dimensions independently. Keep her palette, proportions and costume specific to her.
