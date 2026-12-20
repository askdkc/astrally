; Edge damage and normalized tensile load in millionths. Abrasion and
; fatigue increments are integrated over the caller's time step.
(defun damage ((prior i64) (load i64) (fatigue i64) (abrasion i64)) i64
  (requires (and (>= prior 0) (<= prior 1000000)
                 (>= load 0) (<= load 1000000)
                 (>= fatigue 0) (<= fatigue 1000000)
                 (>= abrasion 0) (<= abrasion 1000000)))
  (ensures (and (>= result prior) (<= result 1000000)))
  (let ((next (+ prior fatigue abrasion)))
    (if (or (>= (+ load prior) 1000000) (>= next 1000000)) 1000000 next)))

(defthm snapped-stays-snapped ((load i64) (fatigue i64) (abrasion i64))
  (requires (and (>= load 0) (<= load 1000000)
                 (>= fatigue 0) (<= fatigue 1000000)
                 (>= abrasion 0) (<= abrasion 1000000)))
  (= (damage 1000000 load fatigue abrasion) 1000000))

(defthm resting ((prior i64))
  (requires (and (>= prior 0) (<= prior 1000000)))
  (= (damage prior 0 0 0) prior))
