; Projected parts. Positive finite IEEE binary32 metre values sort as unsigned
; words. One-based layer numbers resolve ties in author order. Zero means air.
; A positive selection isolates an owner, a negative one removes that owner.
(defun sample-key ((z i64) (layer i64) (owner i64) (alpha i64) (selection i64)) i64
  (if (and (> alpha 0) (> z 0) (< z 2139095040)
           (if (> selection 0) (= selection owner) (/= selection (- 0 owner))))
      (+ (shl z 8) layer) 0))

(defthm ordered-hits ((a i64) (b i64) (i i64) (j i64))
  (requires (and (> a 0) (< a 2139095040) (> b 0) (< b 2139095040)
                 (> i 0) (<= i 255) (> j 0) (<= j 255)))
  (= (< (sample-key a i 1 1 0) (sample-key b j 2 255 0))
     (or (< a b) (and (= a b) (< i j)))))

(defthm isolated-owner ((p i64) (s i64))
  (requires (and (> p 0) (> s 0)))
  (and (= (> (sample-key 1 1 p 255 s) 0) (= p s))
       (= (= (sample-key 1 1 p 255 (- 0 s)) 0) (= p s))
       (= (sample-key 1 1 p 0 s) 0)))

; Front-to-back integration. One unit of transmission is 2^30.
; Replicate the byte four times, then round to 30 fractional bits.
(defun coverage ((room i64) (alpha i64)) i64
  (let ((opacity (shr (+ (* alpha 16843009) 2) 2)))
    (shr (+ (* room opacity) 536870912) 30)))

(defthm endpoints ((room i64))
  (requires (and (<= 0 room) (<= room 1073741824)))
  (and (= (coverage room 0) 0) (= (coverage room 255) room)))

(defthm occluded ((alpha i64))
  (= (coverage 0 alpha) 0))

; The colour table uses 24 fractional bits. Divide by total coverage only
; after all samples, so intermediate layers never round back to display codes.
(defun add-light ((sum i64) (weight i64) (linear i64)) i64
  (+ sum (* weight linear)))

(defthm hidden-light ((sum i64) (linear i64))
  (= (add-light sum 0 linear) sum))

(defthm nearest-opacity ((alpha i64))
  (requires (and (<= 0 alpha) (<= alpha 255)))
  (let* ((q (coverage 1073741824 alpha))
         (delta (- (* q 255) (* alpha 1073741824))))
    (and (<= 0 q) (<= q 1073741824) (<= -127 delta) (<= delta 127))))

; A flat source has exactly one sample per visible pixel. Reject overlapping
; edits until the author supplies actual depth for the entire set.
(defun visible-owner ((prior i64) (layer i64) (alpha i64)) i64
  (if (= alpha 0) prior (if (= prior 0) layer -1)))

(defthm exclusive-hit ((prior i64) (layer i64) (alpha i64))
  (requires (and (>= prior 0) (> layer 0) (>= alpha 0)))
  (= (< (visible-owner prior layer alpha) 0) (and (> prior 0) (> alpha 0))))
