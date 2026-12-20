; A fan triangle can have either winding. Shared edges belong to both
; triangles. The volume solver keeps the last triangle at equal depth.
(defun covered ((pos-u bool) (pos-v bool) (pos-t bool)
                (neg-u bool) (neg-v bool) (neg-t bool) (valid bool)) bool
  (and valid (not (and (or pos-u pos-v pos-t) (or neg-u neg-v neg-t)))))

(defthm both-windings ((u i64) (v i64) (t0 i64) (valid bool))
  (= (covered (> u 0) (> v 0) (> t0 0) (< u 0) (< v 0) (< t0 0) valid)
     (and valid (or (and (<= u 0) (<= v 0) (<= t0 0))
                    (and (>= u 0) (>= v 0) (>= t0 0))))))

; For hand guides record the union of the five projected digits even
; behind props. Apply the strictly-closer test only to visible ownership.
(defun hand-hit ((label i64) (inside bool) (in-front bool) (closer bool)) i64
  (if (and inside in-front)
      (+ (if (and (>= label 2) (<= label 6)) (shl 1 (- label 2)) 0)
         (if closer 32 0))
      0))

(defthm digit-visibility ((label i64) (inside bool) (in-front bool) (closer bool))
  (let ((bits (hand-hit label inside in-front closer)))
    (and (= (/= (logand bits 32) 0) (and inside in-front closer))
         (= (/= (logand bits 31) 0) (and inside in-front (<= 2 label) (<= label 6))))))

; Preserve every silhouette. Interior depth jumps require at least three
; samples in the original 5x5 mask, counting the centre once.
(defun stroke-radius ((outline bool) (jump bool) (nearby i64) (outer i64) (inner i64)) i64
  (if outline outer (if (and jump (>= nearby 3)) inner -1)))

(defthm stroke-kept ((outline bool) (jump bool) (nearby i64) (outer i64) (inner i64))
  (requires (and (>= outer inner) (>= inner 0)))
  (let ((r (stroke-radius outline jump nearby outer inner)))
    (and (= (>= r 0) (or outline (and jump (>= nearby 3))))
         (<= r outer) (or (not outline) (= r outer)))))

; Clamp the two sample taps to the last pixel centre on a cropped mask.
(defun tap ((index i64) (extent i64)) i64
  (if (< index 0) 0 (if (>= index extent) (- extent 1) index)))

(defthm bounded-tap ((index i64) (extent i64))
  (requires (> extent 0))
  (let ((i (tap index extent)))
    (and (<= 0 i) (< i extent)
         (or (< index 0) (>= index extent) (= i index)))))
