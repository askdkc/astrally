; Coordinates are raw binary64 words. Compare absolute bits to infinity.
(defun valid-particle ((x i64) (y i64) (z i64) (pinned bool) (moved bool)) bool
  (and (< (logand x 9223372036854775807) 9218868437227405312)
       (< (logand y 9223372036854775807) 9218868437227405312)
       (< (logand z 9223372036854775807) 9218868437227405312)
       (not (and pinned moved))))

(defthm fixed-means-still ((x i64) (y i64) (z i64))
  (not (valid-particle x y z true true)))

(defthm finite-components ((x i64) (y i64) (z i64) (pinned bool) (moved bool))
  (= (valid-particle x y z pinned moved)
     (and (/= (logand x 9218868437227405312) 9218868437227405312)
          (/= (logand y 9218868437227405312) 9218868437227405312)
          (/= (logand z 9218868437227405312) 9218868437227405312)
          (or (not pinned) (not moved)))))

; The M6 crossover is empirical. Keep eligibility separate from the timing
; model, including both emitted Metal kernels' maximum grid extents.
(defun use-metal ((actors i64) (particles i64) (ticks i64) (pairs i64)
                  (iterations i64) (available bool)) bool
  (requires (and (>= actors 1) (<= actors 64)
                 (>= particles 1) (<= particles 1024)
                 (>= ticks 1) (<= ticks 472)
                 (>= pairs 1) (<= pairs 921600)
                 (>= iterations 2) (<= iterations 16)))
  (and available
       (<= (* (* actors particles) ticks) 4194304)
       (>= actors 24) (>= pairs 200000)
       (>= (* ticks iterations) 48)
       (or (<= iterations 4) (>= pairs 600000))))

(defthm bounded-dispatch ((actors i64) (particles i64) (ticks i64) (pairs i64)
                          (iterations i64) (available bool))
  (requires (and (>= actors 1) (<= actors 64)
                 (>= particles 1) (<= particles 1024)
                 (>= ticks 1) (<= ticks 472)
                 (>= pairs 1) (<= pairs 921600)
                 (>= iterations 2) (<= iterations 16)))
  (or (not (use-metal actors particles ticks pairs iterations available))
      (and available (<= (* actors particles) 65536)
           (<= (* (* actors particles) ticks) 4194304))))

; The caller supplies the ceiling of the measured peak error in nanometres
; and the floor of the allowed error. A missing measurement is negative.
(defun accept-metal ((peak i64) (budget i64)) bool
  (and (>= peak 0) (<= peak budget)))

(defthm reject-missing-or-outside ((peak i64) (budget i64))
  (requires (or (< peak 0) (> peak budget)))
  (not (accept-metal peak budget)))

; Split the two inequalities to check them independently over signed words.
; y is in the anchor interval and inside the expanded face bounds.
; Use the absence of wrap directly rather than assuming a scale.
(defthm keep-right ((a i64) (hi i64) (y i64) (d i64))
  (requires (and (>= d 0) (<= (- a d) a) (>= (+ hi d) hi)
                 (<= a y) (<= y (+ hi d))))
  (<= (- a d) hi))

(defthm keep-left ((b i64) (lo i64) (y i64) (d i64))
  (requires (and (>= d 0) (>= (+ b d) b) (<= (- lo d) lo)
                 (<= (- lo d) y) (<= y b)))
  (<= lo (+ b d)))
