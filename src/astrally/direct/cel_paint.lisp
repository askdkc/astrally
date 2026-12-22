; Linear interpolation of two byte codes at 8-bit coverage. With denominator
; 255 a tie at exactly half a code cannot occur.
(defun paint-code ((base i64) (ink i64) (alpha i64)) i64
  (let ((x (+ 127 (* base (- 255 alpha)) (* ink alpha))))
    (if (= alpha 255) ink (shr (+ x 1 (shr x 8)) 8))))

(defthm nearest-byte ((x i64))
  (requires (and (<= 0 x) (<= x 65025)))
  (let* ((biased (+ x 127)) (q (shr (+ biased 1 (shr biased 8)) 8)))
    (and (<= 0 q) (<= q 255) (<= (- (* 255 q) 127) x) (<= x (+ (* 255 q) 127)))))

(defthm full-ink ((base i64) (ink i64))
  (requires (and (<= 0 ink) (<= ink 255)))
  (= (paint-code base ink 255) ink))

(defun interior-change ((a i64) (b i64) (line i64) (prev i64)
                        (dr i64) (dg i64) (db i64)) i64
  (if (and (= a b) (= line 0) (= prev 0))
      (let* ((r (if (< dr 0) (- 0 dr) dr)) (g (if (< dg 0) (- 0 dg) dg))
             (blue (if (< db 0) (- 0 db) db)) (rg (if (> r g) r g)))
        (if (> rg blue) rg blue))
      -1))

(defthm unchanged ((a i64) (b i64) (line i64) (prev i64)
                   (dr i64) (dg i64) (db i64))
  (requires (and (<= -255 dr) (<= dr 255) (<= -255 dg) (<= dg 255)
                 (<= -255 db) (<= db 255)))
  (= (= (interior-change a b line prev dr dg db) 0)
     (and (= a b) (= line 0) (= prev 0) (= dr 0) (= dg 0) (= db 0))))

; Cancellation selects a possible majority. Only a recount can certify it.
(defun vote-balance ((balance i64) (same bool)) i64
  (if (or same (= balance 0)) (+ balance 1) (- balance 1)))

(defthm bounded-balance ((b i64) (same bool))
  (requires (and (>= b 0) (<= b 4294967294)))
  (let ((next (vote-balance b same)))
    (and (>= next 0) (<= next (+ b 1))
         (= (= next 0) (and (= b 1) (not same))))))

(defun majority-id ((id i64) (votes i64) (total i64)) i64
  (if (> votes (- total votes)) id 0))

(defthm no-tie ((id i64) (votes i64) (total i64))
  (requires (and (> id 0) (<= id 65535) (<= 0 votes) (<= votes total)
                 (<= total 4294967295)))
  (= (= (majority-id id votes total) id) (> (* 2 votes) total)))
