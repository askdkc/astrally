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

; All nonnegative binary16 words through 1.0 form an ordered dense interval.
; Normalize -0 before indexing. Reject sub-zero, HDR and nonfinite values.
(defun sdr-index ((word i64)) i64
  (if (= word 32768) 0 (if (and (<= 0 word) (<= word 15360)) word -1)))

(defthm display-domain ((word i64))
  (requires (and (<= 0 word) (< word 65536)))
  (let ((index (sdr-index word))
        (sign (shr word 15))
        (exponent (logand (shr word 10) 31))
        (fraction (logand word 1023)))
    (and (<= -1 index) (<= index 15360)
         (= (>= index 0)
            (or (and (= exponent 0) (= fraction 0))
                (and (= sign 0) (or (< exponent 15)
                                   (and (= exponent 15) (= fraction 0))))))
         (or (< index 0) (= index word) (= word 32768)))))

; Nearest full-range RGB8 display code. Every step spans exactly 257
; RGB16 values, so there is no halfway tie. Alpha stays opaque.
(defun display-byte ((value i64)) i64
  (let ((v (+ value 128)))
    (shr (- v (shr v 8)) 8)))

(defthm nearest-display-code ((value i64))
  (requires (and (>= value 0) (<= value 65535)))
  (let ((q (display-byte value)))
    (and (<= 0 q) (<= q 255)
         (<= (- (* 257 q) 128) value)
         (<= value (+ (* 257 q) 128)))))
