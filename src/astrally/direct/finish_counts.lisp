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

; Inputs are the finite, rounded RGB words from the saved master.
; max(rgb) == 0 iff no channel is positive and at least one is +/-0.
(defun positive ((r i64) (g i64) (b i64)) bool
  (or (and (> r 0) (< r 32768)) (and (> g 0) (< g 32768)) (and (> b 0) (< b 32768))))
(defun zero ((r i64) (g i64) (b i64)) bool
  (or (= (logand r 32767) 0) (= (logand g 32767) 0) (= (logand b 32767) 0)))
(defthm half-classification ((u i64))
  (requires (and (<= 0 u) (<= u 65535) (not (= (logand u 31744) 31744))))
  (let ((is-zero (and (= (logand u 31744) 0) (= (logand u 1023) 0))))
    (and (= (positive u u u) (and (= (shr u 15) 0) (not is-zero)))
         (= (zero u u u) is-zero))))

; Equality of finite half words identifies the two signed zeros.
(defun different ((x i64) (y i64)) bool
  (and (/= x y) (/= (logand (logior x y) 32767) 0)))
(defthm half-equality ((x i64) (y i64))
  (requires (and (<= 0 x) (<= x 65535) (<= 0 y) (<= y 65535)
                 (/= (logand x 31744) 31744) (/= (logand y 31744) 31744)))
  (= (different x y) (/= (if (= x 32768) 0 x) (if (= y 32768) 0 y))))
