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
