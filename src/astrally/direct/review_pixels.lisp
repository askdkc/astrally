; A 5x5 min or max separates into the same operation on rows, then columns.
(defun extreme ((a i64) (b i64) (c i64) (d i64) (e i64) (high bool)) i64
  (let* ((ab (if (= high (> a b)) a b))
         (cd (if (= high (> c d)) c d))
         (four (if (= high (> ab cd)) ab cd)))
    (if (= high (> four e)) four e)))

(defthm extreme-is-sample ((a i64) (b i64) (c i64) (d i64) (e i64) (high bool))
  (let ((v (extreme a b c d e high)))
    (and (or (= v a) (= v b) (= v c) (= v d) (= v e))
         (if high
             (and (>= v a) (>= v b) (>= v c) (>= v d) (>= v e))
             (and (<= v a) (<= v b) (<= v c) (<= v d) (<= v e))))))

; Accumulate one of the five block moments. The two first moments use y=1.
(defun moment ((sum i64) (x i64) (y i64)) i64
  (+ sum (* x y)))

(defthm block-fits ((sum i64) (x i64) (y i64))
  (requires (and (<= 0 sum) (<= sum 4096575) (<= 0 x) (<= x 255) (<= 0 y) (<= y 255)))
  (and (<= sum (moment sum x y)) (<= (moment sum x y) 4161600)))

; The nearest horizontal hit on a row is sufficient. Once the vertical
; distance alone reaches best, neither this row nor any later row can win.
(defun nearer ((best i64) (dx i64) (dy i64)) i64
  (let ((d (+ (* dx dx) (* dy dy))))
    (if (< d best) d best)))

(defthm prune-row ((best i64) (dx i64) (dy i64))
  (requires (and (<= 0 dx) (<= dx 65535) (<= 0 dy) (<= dy 65535)
                 (<= best (* dy dy))))
  (= (nearer best dx dy) best))

; A bounded Euclidean search can stop as soon as one row contains a hit.
(defun within-edge ((dx i64) (dy i64) (radius-squared i64)) bool
  (<= (+ (* dx dx) (* dy dy)) radius-squared))

(defthm bounded-edge-search ((dx i64) (dy i64) (limit i64))
  (requires (and (<= 0 dx) (<= dx 65535) (<= 0 dy) (<= dy 65535)
                 (<= 0 limit) (<= limit 256)))
  (and (= (within-edge dx dy limit) (< (nearer (+ limit 1) dx dy) (+ limit 1)))
       (or (<= (* dy dy) limit) (not (within-edge dx dy limit)))))

; Compare RGB16 to the master, then compare consecutive signed residuals.
(defun residual ((decoded i64) (expected i64)) i64 (- decoded expected))

(defthm temporal-error-bound ((a i64) (b i64) (x i64) (y i64))
  (requires (and (<= 0 a) (<= a 65535) (<= 0 b) (<= b 65535)
                 (<= 0 x) (<= x 65535) (<= 0 y) (<= y 65535)))
  (let* ((current (residual a b)) (prior (residual x y))
         (delta (residual current prior)))
    (and (<= -65535 current) (<= current 65535)
         (<= -131070 delta) (<= delta 131070)
         (= (= delta 0) (= (- a x) (- b y))))))

; A packed pixel includes the RGB of fully transparent pixels.
(defun changed ((a i64) (b i64)) i64 (if (= a b) 0 255))

(defthm exact-mask ((a i64) (b i64))
  (let ((m (changed a b)))
    (and (= (= m 0) (= a b)) (or (= m 0) (= m 255)))))
