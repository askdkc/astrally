; Sum pixel positions over a half-open horizontal run. Keep twice the x
; moment to avoid rounding. The host bounds each axis by 2^14, so even
; a full frame contributes less than 2^43 to either accumulator.
(defun twice-x ((lo i64) (hi i64)) i64
  (* (- hi lo) (- (+ lo hi) 1)))

(defun sum-y ((lo i64) (hi i64) (y i64)) i64
  (* (- hi lo) y))

(defthm empty-run ((x i64) (y i64))
  (and (= (twice-x x x) 0) (= (sum-y x x y) 0)))

(defthm append-pixel ((lo i64) (x i64) (y i64))
  (and (= (twice-x lo (+ x 1)) (+ (twice-x lo x) (* 2 x)))
       (= (sum-y lo (+ x 1) y) (+ (sum-y lo x y) y))))

; Mark both owners on a transfer, even if the colours agree. On an
; unchanged mask only a byte difference in the part itself counts.
(defun changed ((owner i64) (prior i64) (pixels-differ bool)) bool
  (or (/= owner prior) pixels-differ))

(defthm mask-or-colour ((part i64) (owner i64) (prior i64) (diff bool))
  (= (and (or (= part owner) (= part prior)) (changed owner prior diff))
     (or (/= (= part owner) (= part prior)) (and (= part owner) diff))))
