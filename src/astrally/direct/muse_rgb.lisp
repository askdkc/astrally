; C supplies two unsigned bytes per channel. Sum on a 960 x 960 RGB review
; picture fits in 32 bits even at maximum contrast.
(defun channel-delta ((x i64) (y i64)) i64
  (if (< x y) (- y x) (- x y)))

(defthm byte-distance ((x i64) (y i64))
  (requires (and (<= 0 x) (<= x 255) (<= 0 y) (<= y 255)))
  (let ((d (channel-delta x y)))
    (and (<= 0 d) (<= d 255) (= (= d 0) (= x y))
         (= d (channel-delta y x)) (= (+ d (if (<= x y) x y)) (if (>= x y) x y)))))
