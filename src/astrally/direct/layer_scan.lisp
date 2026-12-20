; cv2 stores BGR or BGRA. Alpha uses a linear table, never the sRGB curve.
(defun source-lane ((c i64)) i64
  (if (= c 3) 3 (- 2 c)))

(defthm rgb-swap ((c i64))
  (requires (and (<= 0 c) (<= c 2)))
  (let ((v (source-lane c)))
    (and (<= 0 v) (<= v 2) (= (source-lane v) c))))

; 730643660 is the binary32 encoding of the reference alpha floor 1e-12.
; Negative finite values have the high bit set.
(defun denominator ((word i64)) i64
  (if (or (>= word 2147483648) (< word 730643660)) 730643660 word))

(defthm positive-denominator ((word i64))
  (requires (and (<= 0 word) (< word 2139095040)))
  (let ((d (denominator word)))
    (and (>= d 730643660) (>= d word) (or (= d word) (= d 730643660)))))

; Negative sample positions and out-of-frame reprojections have no history.
(defun history-index ((u i64) (v i64) (w i64) (h i64)) i64
  (if (and (<= 0 u) (< u w) (<= 0 v) (< v h)) (+ (* v w) u) -1))

(defthm outside-history ((u i64) (v i64) (w i64) (h i64))
  (requires (or (< u 0) (< v 0) (>= u w) (>= v h)))
  (= (history-index u v w h) -1))
