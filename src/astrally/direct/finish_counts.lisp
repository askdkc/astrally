; Finite RGB32F from the original frame and A16F from its rounded copy.
; Input words are zero extended. Negative zero is in range.
(defun flags ((r i64) (g i64) (b i64) (a i64)) i64
  (ensures (and (<= (logand result 4294967295) 1)
                (<= 0 (shr result 32)) (<= (shr result 32) 1)))
  (let ((red (if (and (> r 1065353216) (not (= r 2147483648))) 1 0))
        (green (if (and (> g 1065353216) (not (= g 2147483648))) 1 0))
        (blue (if (and (> b 1065353216) (not (= b 2147483648))) 1 0)))
    (+ (logior red (logior green blue))
       (if (or (< a 15360) (>= a 32768)) 4294967296 0))))

; Independent specification via sign, biased exponent and fraction.
(defun finite32 ((u i64)) bool
  (and (<= 0 u) (<= u 4294967295) (not (= (logand u 2139095040) 2139095040))))

(defun outside ((u i64)) bool
  (let ((negative (= (logand u 2147483648) 2147483648))
        (exponent (logand (shr u 23) 255))
        (fraction (logand u 8388607)))
    (if negative
        (or (> exponent 0) (> fraction 0))
        (or (> exponent 127) (and (= exponent 127) (> fraction 0))))))

(defthm finite-rgba ((r i64) (g i64) (b i64) (a i64))
  (requires (and (<= 0 a) (<= a 65535) (not (= (logand a 31744) 31744))))
  (or (not (and (finite32 r) (finite32 g) (finite32 b)))
      (= (flags r g b a)
         (+ (if (or (outside r) (outside g) (outside b)) 1 0)
            (if (or (= (logand a 32768) 32768) (< (logand (shr a 10) 31) 15))
                4294967296 0)))))

; Inductive step for the batch sum. The bridge reserves UINT64_MAX for errors.
; Signed Lispect i64 addition and unsigned C++ addition agree modulo 2^64.
(defthm packed-step ((lo i64) (hi i64) (delta i64))
  (requires (and (<= 0 lo) (< lo 4294967294) (<= 0 hi) (< hi 4294967294)
                 (<= (logand delta 4294967295) 1)
                 (<= 0 (shr delta 32)) (<= (shr delta 32) 1)))
  (let ((total (+ (logior lo (shl hi 32)) delta)))
    (and (= (logand total 4294967295) (+ lo (logand delta 4294967295)))
         (= (logand (shr total 32) 4294967295) (+ hi (shr delta 32)))
         (not (= total -1)))))
