; Astrally cel crop. Signed Q32.32 affine coefficients, 4096 phases.
; Array addresses are clamped by the host. Negative coordinates use
; sign-extending right shift, so the fractional field is always positive.
(defun sample-axis ((i i64) (j i64) (a i64) (b i64) (t0 i64)) i64
  (shr (+ (+ (* i a) (* j b)) (+ t0 524288)) 20))

(defun tap-index ((axis i64) (tap i64) (length i64)) i64
  (requires (and (> length 0) (<= length 32768)))
  (ensures (and (>= result 0) (< result length)))
  (let ((n (+ (shr axis 12) (- tap 3))))
    (if (< n 0) 0 (if (>= n length) (- length 1) n))))

; Integrate a sorted horizontal span inside one destination pixel.
; Both coordinates and the output use twenty fractional bits.
(defun covered ((left i64) (right i64) (pixel i64)) i64
  (requires (and (>= left 0) (>= right left) (<= right 17179869184)
                 (>= pixel 0) (< pixel 16384)))
  (ensures (and (<= 0 result) (<= result 1048576)))
  (let* ((x (shl pixel 20))
         (lo (if (> x left) x left))
         (hi (if (< (+ x 1048576) right) (+ x 1048576) right)))
    (if (> hi lo) (- hi lo) 0)))

; Horizontal and vertical Lanczos-4: keep the signed intermediate lobes.
; Host table sums to exactly 2^20, sum of absolute weights < 2^21.
(defun filter-eight ((p0 i64) (p1 i64) (p2 i64) (p3 i64)
                     (p4 i64) (p5 i64) (p6 i64) (p7 i64)
                     (w0 i64) (w1 i64) (w2 i64) (w3 i64)
                     (w4 i64) (w5 i64) (w6 i64) (w7 i64)) i64
  (shr (+ 524288
       (+ (+ (* p0 w0) (* p1 w1)) (+ (* p2 w2) (* p3 w3)))
       (+ (+ (* p4 w4) (* p5 w5)) (+ (* p6 w6) (* p7 w7)))) 20))

; Do not extend a negative lobe past the neighbouring signal envelope.
(defun limited ((x i64) (a i64) (b i64) (c i64) (d i64)) i64
  (let* ((lo1 (if (< a b) a b)) (lo2 (if (< c d) c d))
         (hi1 (if (> a b) a b)) (hi2 (if (> c d) c d))
         (lo (if (< lo1 lo2) lo1 lo2)) (hi (if (> hi1 hi2) hi1 hi2)))
    (if (< x lo) lo (if (> x hi) hi x))))

; Associated foreground over an opaque linear-light plate, Q20.
(defun composite ((fg i64) (alpha i64) (back i64)) i64
  (+ fg (shr (+ 524288 (* (- 1048576 alpha) back)) 20)))

(defthm opaque ((fg i64) (back i64))
  (= (composite fg 1048576 back) fg))

(defthm transparent ((back i64))
  (requires (and (<= 0 back) (<= back 1048576)))
  (= (composite 0 0 back) back))

(defthm constant-colour ((x i64) (v i64))
  (= (limited x v v v v) v))

(defthm whole-pixel ((u i64))
  (requires (and (>= u 0) (< u 16384)))
  (= (covered (shl u 20) (shl (+ u 1) 20) u) 1048576))

(defthm sample-centre ((u i64) (v i64))
  (requires (and (>= u 0) (< u 16384)))
  (= (sample-axis u v 4294967296 0 0) (shl u 12)))

; A crop on the exact source grid must not blur or displace an original pixel.
(defthm identity-filter ((a i64) (b i64) (c i64) (d i64)
                         (e i64) (f i64) (g i64) (h i64))
  (requires (and (<= 0 d) (<= d 1048576)))
  (= (filter-eight a b c d e f g h 0 0 0 1048576 0 0 0 0) d))

(defthm no-overshoot ((x i64) (a i64) (b i64) (c i64) (d i64))
  (let ((v (limited x a b c d)))
    (and (or (>= v a) (>= v b) (>= v c) (>= v d))
         (or (<= v a) (<= v b) (<= v c) (<= v d)))))
