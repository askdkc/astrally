; A delayed reflection takes its first sample from the start of the dry
; voice and must stop at the end of the current output block.
(defun echo-start ((start i64) (stop i64) (delay i64)) i64
  (if (< delay start) start (if (< delay stop) delay stop)))

(defthm bounded-echo ((start i64) (stop i64) (delay i64))
  (requires (and (<= 0 start) (<= start stop) (<= 0 delay)))
  (let ((i (echo-start start stop delay)))
    (and (<= start i) (<= i stop)
         (or (= i stop) (>= i delay))
         (or (= i start) (= i delay) (<= stop delay)))))

(defthm no-early-echo ((start i64) (stop i64) (lag i64) (i i64))
  (requires (and (<= 0 start) (<= start i) (< i stop) (<= 0 lag)))
  (= (>= i (echo-start start stop lag)) (>= i lag)))
