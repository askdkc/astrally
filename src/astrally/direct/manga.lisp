; The separable Lanczos filter rounds after EACH axis, using Q22 coefficients.
(defun filter-byte ((sum i64)) i64
  (if (<= sum 0) 0
      (if (>= sum 1069547520) 255 (shr (+ sum 2097152) 22))))

(defthm filter-range ((sum i64))
  (let ((v (filter-byte sum)))
    (and (<= 0 v) (<= v 255)
         (or (< sum 0) (> sum 1069547520)
             (and (<= (- (shl v 22) 2097152) sum)
                  (< sum (+ (shl v 22) 2097152)))))))

; Candidate paint never crosses the supplied permission mask.
(defun repair-code ((original i64) (paint i64) (permit i64) (guard i64)) i64
  (if (and (= permit 255) (= guard 0)) paint original))

(defthm keep-protected ((a i64) (b i64) (permit i64) (guard i64))
  (or (and (= permit 255) (= guard 0))
      (= a (repair-code a b permit guard))))

; Sketch models emit dark-on-white. Paint mattes use high ink coverage.
(defun ink-code ((white i64) (alpha i64)) i64
  (let ((v (+ 127 (* (- 255 white) alpha))))
    (shr (+ v 1 (shr v 8)) 8)))

(defthm no-invisible-ink ((white i64))
  (= (ink-code white 0) 0))
