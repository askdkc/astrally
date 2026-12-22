; Four byte counters in a 32-bit word. Only bit 8 can carry when adding
; one to a byte, and does so precisely at 255. Skip invisible RGB.
(defun endpoints ((r i64) (g i64) (b i64) (a i64)) i64
  (let ((visible (shr (+ a 255) 8))
        (black (- 1 (shr (+ (logior r (logior g b)) 255) 8)))
        (white (shr (+ (logand r (logand g b)) 1) 8))
        (high (shr (logior (+ r 1) (logior (+ g 1) (+ b 1))) 8)))
    (* visible (+ 1 (shl black 8) (shl white 16) (shl high 24)))))

(defthm visible-endpoints ((r i64) (g i64) (b i64) (a i64))
  (requires (and (<= 0 r) (<= r 255) (<= 0 g) (<= g 255)
                 (<= 0 b) (<= b 255) (<= 0 a) (<= a 255)))
  (let ((bits (endpoints r g b a)))
    (and (= (logand bits 255) (if (> a 0) 1 0))
         (= (logand (shr bits 8) 255)
            (if (and (> a 0) (= r 0) (= g 0) (= b 0)) 1 0))
         (= (logand (shr bits 16) 255)
            (if (and (> a 0) (= r 255) (= g 255) (= b 255)) 1 0))
         (= (shr bits 24)
            (if (and (> a 0) (or (> r 254) (> g 254) (> b 254))) 1 0)))))
