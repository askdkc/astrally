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

; An atlas texel receives pigment only from the visible face in the
; registered foreground. Return -1 for a hidden or unregistered sample.
(defun observed ((face i64) (owner i64) (foreground bool) (pixel i64)) i64
  (if (and foreground (= face owner)) pixel -1))

(defthm no-hidden-colour ((face i64) (owner i64) (foreground bool) (pixel i64))
  (requires (>= pixel 0))
  (= (>= (observed face owner foreground pixel) 0) (and foreground (= face owner))))

; Zero-based lower and upper median ranks after skipping missing votes.
(defun middle ((count i64) (upper bool)) i64
  (shr (if upper count (- count 1)) 1))

(defthm centre-pair ((count i64))
  (requires (and (>= count 1) (<= count 32)))
  (let ((a (middle count false)) (b (middle count true)))
    (and (>= a 0) (<= a b) (< b count) (= (+ a b) (- count 1))
         (<= (- b a) 1))))

; Each 2x2 sample contributes independently, including a shared triangle.
(defun coverage-count ((a i64) (b i64) (c i64) (d i64)) i64
  (+ (if (>= a 0) 1 0) (if (>= b 0) 1 0)
     (if (>= c 0) 1 0) (if (>= d 0) 1 0)))

(defthm coverage-range ((a i64) (b i64) (c i64) (d i64))
  (let ((n (coverage-count a b c d)))
    (and (<= 0 n) (<= n 4)
         (= (= n 0) (and (< a 0) (< b 0) (< c 0) (< d 0)))
         (= (= n 4) (and (>= a 0) (>= b 0) (>= c 0) (>= d 0))))))
