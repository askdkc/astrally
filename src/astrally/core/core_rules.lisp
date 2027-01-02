; Production decisions over typed facts. The host handles Unicode and buffers.

(defun edit-join ((primary bool) (start i64) (end i64) (fade-in i64) (fade-out i64)
                 (previous-start i64) (join i64) (older-end i64) (transition bool)) i64
  (requires (and (<= 0 start) (< start end) (<= 0 fade-in) (<= 0 fade-out)
                 (<= 0 join) (<= 0 older-end)))
  (if (and primary (< join start)) 1
    (if (or (<= end join) (> fade-out (- (- end start) fade-in))) 2
      (if (/= (> join start) transition) 3
        (if (and (> join start) (or (< (- join start) 3) (<= start previous-start))) 4
          (if (> older-end start) 5 0))))))

(defun diagnosis ((question-word bool) (question-mark bool) (starts-edit bool)
                  (polite-edit bool) (revision bool) (explanation bool)) bool
  (or question-word
      (if question-mark
          (not (or starts-edit polite-edit (and revision (not explanation))))
          (and explanation (not revision) (not starts-edit)))))

; Operation order is the public CLI roster. Decision codes select host messages.
; 0 ordinary edit, 1 line-art review, 2 evidence-only question, 3 mixed question,
; 4 read-only mode, 5 pending line approval, 6 conflicting scope, 7 pending followup,
; 8 defect report, 9 approval, 10 unresolved target, 11 unresolved rig, 12 visibility.
(defun director-action ((operation i64) (target bool) (question bool) (revision bool)
                        (followup bool) (line-first bool) (line-before bool)
                        (line-named bool) (mixed bool) (defect bool) (starts-edit bool)
                        (approval bool) (unresolved bool) (pointer bool) (visibility bool)) i64
  (let ((line-review (or line-first line-before)))
    (if question (if (and (<= operation 1) (not (and revision followup))) 2 3)
    (if (= operation 1) 4
    (if (and line-review (>= operation 3)) 5
    (if (and line-first (= operation 0) mixed) 6
    (if (and line-before (= operation 0) (not line-first) (not line-named)) 7
    (if (and defect (not revision) (not starts-edit)) 8
    (if approval 9
    (if (and (not target) (or unresolved (and pointer revision))) 10
    (if (and (not target) (or (= operation 5) (= operation 6)) revision) 11
    (if (and visibility revision) 12
    (if line-review 1 0)))))))))))))

; Bit locations follow the documented order of the costume work stages.
(defun costume-stages ((category-stage i64) (garment bool) (panel bool) (structure bool)) i64
  (requires (and (<= 0 category-stage) (< category-stage 13)))
  (logior (logior 7169 (shl 1 category-stage))
          (logior (if garment 6 (if panel 2 0)) (if structure 512 0))))

; A hidden registration layer can still veto the review. Pack exactness beside the PPM score.
(defun layer-score ((prior i64) (line i64) (pixels i64) (exact bool)) i64
  (let* ((score (shr prior 1)) (lesser (if (< line pixels) line pixels))
         (minimum (if (< score lesser) score lesser)))
    (+ (shl minimum 1) (if (and exact (= (logand prior 1) 1)) 1 0))))

(defun accept-score ((score i64) (threshold i64) (exact-required bool)) bool
  (and (>= (shr score 1) threshold) (or (not exact-required) (= (logand score 1) 1))))

(defun comparison-trials-left ((remaining i64) (redesign bool)) i64
  (if (> remaining 0) (- remaining 1) (if redesign 2 0)))

(defun promote-repair ((lost bool) (limit bool) (reviewed bool) (accepted bool)
                       (has-base bool) (improved bool) (preserved bool)) bool
  (and (not lost) (not limit) (or (not reviewed) accepted)
       (or (not has-base) (and improved preserved))))

(defthm primary-gaps-block ((start i64) (end i64) (join i64))
  (requires (and (<= 0 join) (< join start) (< start end)))
  (= (edit-join true start end 0 0 0 join 0 false) 1))

(defthm question-never-dispatches ((op i64) (target bool) (revision bool) (followup bool))
  (let ((action (director-action op target true revision followup false false false
                                 false false false false false false false)))
    (or (= action 2) (= action 3))))

(defthm pending-art-blocks-later-operations ((op i64) (pending bool))
  (requires (and (>= op 3) pending))
  (= (director-action op true false false false false pending false false false
                      true false false false false) 5))

(defthm costume-structure-keeps-required-stages ((category i64) (garment bool) (panel bool))
  (requires (and (<= 0 category) (< category 13)))
  (let ((stages (costume-stages category garment panel true)))
    (and (= (logand stages 7681) 7681) (/= (logand stages (shl 1 category)) 0))))

(defthm hidden-layer-cannot-pass-exact-review ((line i64) (pixels i64))
  (not (accept-score (layer-score 2000001 line pixels false) 0 true)))

(defthm a-regression-prevents-promotion ((limit bool) (review bool) (accepted bool))
  (not (promote-repair true limit review accepted false true true)))

(defthm completed-comparisons-before-promotion ()
  (and (= (comparison-trials-left 0 true) 2) (= (comparison-trials-left 2 true) 1)
       (= (comparison-trials-left 1 false) 0)))
