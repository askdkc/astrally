; MiniMax H3 preflight. The host supplies observed facts, not prompt text.
; A row starts with disposition B (block), R (review) or A (applied/advice).

(defun proxy-fps ((limited bool) (critical bool)) i64
  (if (and limited (not critical)) 8 0))

(defthm precise-motion-keeps-source-clock ((limited bool))
  (= (proxy-fps limited true) 0))

(defun blocking-fact ((fact str)) bool
  (or (= fact "unsupported-input") (= fact "prompt-length")
      (= fact "reference-order") (= fact "reference-unreviewed")
      (= fact "reference-contaminated") (= fact "conflicting-motion")
      (= fact "multi-change-retry") (= fact "changed-runtime-retry")))

(defthm reference-and-runtime-guards ()
  (and (blocking-fact "reference-order") (blocking-fact "reference-unreviewed")
       (blocking-fact "reference-contaminated") (blocking-fact "changed-runtime-retry")))

(defun rule ((fact str)) str
  (cond
    ((= fact "multi-change-retry") "Change one input group for a controlled retry and keep the successful inputs.")
    ((= fact "changed-runtime-retry") "Restore the baseline inputs before testing a backend restart.")
    ((= fact "unsupported-input") "Use a workflow that accepts these references, negative prompts, audio outputs or external settings.")
    ((= fact "prompt-length") "Shorten the compiled LiteCa prompt to at most 2000 characters.")
    ((= fact "reference-order") "Place the first frame in image slot 1 and each face before its costume. Keep the connected slot order identical.")
    ((= fact "reference-unreviewed") "Inspect every reference at full size, including edges, and pin the reviewed file digest.")
    ((= fact "reference-contaminated") "Crop or clean the unwanted detail in every source that shows it. Review and pin the corrected files.")
    ((= fact "conflicting-motion") "A subject assigned stillness throughout the shot also has an active movement. Resolve the subject direction.")
    ((= fact "still") "A Express stillness as a visible state. Remove declared motion negatives and review any free-form negatives.")
    ((= fact "mixed-still") "R Bind stillness to the named subject and review global motion negatives against the moving subjects.")
    ((= fact "rigid") "A Describe the named part as one rigid unit carried by the subject's overall motion.")
    ((= fact "direction") "A Use heading and pace. Reserve a destination for a shot with an intentional arrival.")
    ((= fact "motion-proxy") "A Try a 480p, 8 fps motion-only reference. Preserve display aspect and compare the timing with the source.")
    ((= fact "critical-motion") "R Keep the source motion clock and detail for fine gestures, contact or exact timing.")
    ((= fact "audio-only") "R Stage the audible events in order, extract the usable sound and listen without the picture.")
    ((= fact "identity-drift") "R Check the face and costume slots and bind both to the named subject in the action. Remove redundant face descriptions.")
    ((= fact "temporal-overload") "R Keep one essential continuous action, or use a hold, single change and hold where the beat calls for it.")
    ((= fact "background-redesign") "R Keep the scene description lean. Explicitly bind only the visible features that must persist.")
    ((= fact "unexpected-object") "R Remove off-screen or obsolete concepts from both prompt channels. Inspect all reference edges.")
    ((= fact "wrong-light") "R Test a correctly lit scene plate with the same composition, camera and seed.")
    ((= fact "camera-drift") "R Check the actual backend prompt for the chosen camera term and timing. Isolate enhancer and LoRA effects.")
    ((= fact "unstable-visual-fact") "R Put the failing path, prop, shape or end state in a reviewed plate or keyframe supported by the workflow.")
    ((= fact "stale-prompt") "R Remove obsolete actions, props and conflicting instructions. Preserve wording already validated.")
    ((= fact "mirrored-detail") "R Bind the feature to the character's own side and check each reference for a contradiction.")
    ((= fact "unexpected-speed") "R Check for an implicit arrival. Compare the same shot with heading and pace only when no arrival is intended.")
    ((= fact "simultaneous-dynamics") "R Isolate the failed movement with the same references and settings. Reintegrate it and review all movements again.")
    ((= fact "artificial-character") "R Compare a scene plate with corrected material cues, lighting and depth while preserving the character inputs.")
    ((= fact "conflicting-scene-cues") "R Check paths, wave fronts and layout in the scene plate. Correct the source cue and compare without rewriting the prompt.")
    ((= fact "runtime-anomaly") "R Save the graph, actual prompt, references, seed and settings. Restart the ComfyUI backend and retry once with those inputs.")
    ((= fact "subtle-motion") "R Bind motion footage to the performance and retain the character references for appearance.")
    ((= fact "vertical-framing") "R Pin the intended frame top, crown and shoulders in a sketch or keyframe. Check orientation independently of gaze.")
    ((= fact "tiny-subject") "R Composite the subject into the plate at its intended scale before I2V. Inspect contact and scale at delivery size across the shot.")
    (else "B Unknown preflight fact.")))

(defun text-arg ((index i64)) str
  (if (and (>= index 0) (< index (argc))) (arg index) ""))

(fold (i 0 (argc)) (written 0)
  (let ((fact (text-arg i)))
    (let ((prefix (if (blocking-fact fact) " B " " ")))
      (print (cat fact (cat prefix (rule fact)))))
    (+ written 1)))
(print (proxy-fps false false))
(print (proxy-fps true false))
(print (proxy-fps true true))
