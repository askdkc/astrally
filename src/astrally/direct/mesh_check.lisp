; Non-negative IEEE 754 binary64 bit patterns sort in magnitude order.
; 0x40c3880000000000 is exactly 10000. Infinities and NaNs are larger.
(defun coordinate ((bits i64)) bool
  (<= (logand bits 9223372036854775807) 4666723172467343360))

(defthm finite-coordinate ((bits i64))
  (or (not (coordinate bits)) (/= (logand bits 9218868437227405312) 9218868437227405312)))

(defun valid-index ((i i64) (limit i64)) bool
  (and (>= i 0) (< i limit)))

(defthm channel-range ((i i64))
  (= (valid-index i 256) (= (logand i 255) i)))

(defun face-size ((n i64)) bool
  (and (>= n 3) (<= n 8)))

(defthm local-storage ((n i64))
  (or (not (face-size n)) (and (> n 2) (< n 9))))

; Keep polygon winding when turning a convex cap into a triangle fan.
(defun fan-corner ((triangle i64) (lane i64)) i64
  (if (= lane 0) 0 (+ triangle lane)))

(defthm fan-in-bounds ((n i64) (i i64) (lane i64))
  (requires (and (<= 3 n) (<= n 1000000) (<= 0 i) (< i (- n 2))
                 (<= 0 lane) (<= lane 2)))
  (let ((k (fan-corner i lane)))
    (and (<= 0 k) (< k n) (= (= k 0) (= lane 0)))))

; Close the seam on the final edge, including the last-to-first band of a torus.
(defun next-ring-index ((i i64) (n i64)) i64
  (if (= (+ i 1) n) 0 (+ i 1)))

(defthm seam ((i i64) (n i64))
  (requires (and (<= 3 n) (<= 0 i) (< i n)))
  (let ((j (next-ring-index i n)))
    (and (<= 0 j) (< j n) (/= i j) (= (= j 0) (= i (- n 1))))))
