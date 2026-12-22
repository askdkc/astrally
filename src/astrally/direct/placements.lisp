; Use exactly the same high 27 + 26 bits as Random.random().
(defun fraction-bits ((a i64) (b i64)) i64
  (+ (shl (shr a 5) 26) (shr b 6)))

(defthm random-lanes ((a i64) (b i64))
  (requires (and (<= 0 a) (<= a 4294967295) (<= 0 b) (<= b 4294967295)))
  (let ((v (fraction-bits a b)))
    (and (<= 0 v) (< v 9007199254740992)
         (= (shr v 26) (shr a 5)) (= (logand v 67108863) (shr b 6)))))

; Invalid positions never index the dense exclusion grid.
(defun cell-index ((x i64) (y i64) (z i64) (nx i64) (ny i64) (nz i64)) i64
  (if (or (< x 0) (>= x nx) (< y 0) (>= y ny) (< z 0) (>= z nz))
      -1 (+ (* (+ (* x ny) y) nz) z)))

(defun blocked ((inside-x bool) (inside-y bool) (inside-z bool)) bool
  (and inside-x inside-y inside-z))

(defthm clear-axis ((x bool) (y bool) (z bool))
  (= (not (blocked x y z)) (or (not x) (not y) (not z))))

(defthm next-cell ((x i64) (y i64) (z i64) (nx i64) (ny i64) (nz i64))
  (requires (and (<= 0 x) (< x nx) (<= 0 y) (< y ny)
                 (<= 0 z) (< z (- nz 1)) (<= 2 nz)))
  (= (+ 1 (cell-index x y z nx ny nz)) (cell-index x y (+ z 1) nx ny nz)))
