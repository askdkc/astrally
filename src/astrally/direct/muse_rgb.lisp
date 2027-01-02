; Sum on a 960 x 960 RGB review picture fits in 32 bits. Two packed bytes
; per row let the standard Lispect batch ABI scan the original buffers.
(defun channel-delta ((x i64) (y i64)) i64
  (if (< x y) (- y x) (- x y)))

(defthm byte-distance ((x i64) (y i64))
  (requires (and (<= 0 x) (<= x 255) (<= 0 y) (<= y 255)))
  (let ((d (channel-delta x y)))
    (and (<= 0 d) (<= d 255) (= (= d 0) (= x y))
         (= d (channel-delta y x)) (= (+ d (if (<= x y) x y)) (if (>= x y) x y)))))

(defun word-stats ((current i64) (previous i64)) i64
  (let* ((low (logand current 255)) (high (logand (shr current 8) 255))
         (old-low (logand previous 255)) (old-high (logand (shr previous 8) 255))
         (low-delta (if (< low old-low) (- old-low low) (- low old-low)))
         (high-delta (if (< high old-high) (- old-high high) (- high old-high))))
    (+ (shl (+ low high) 32) low-delta high-delta)))

(defthm two-byte-stats ((a i64) (b i64))
  (requires (and (<= 0 a) (< a 65536) (<= 0 b) (< b 65536)))
  (let ((lo (logand a 255)) (hi (shr a 8)) (stats (word-stats a b)))
    (and (= (shr stats 32) (+ lo hi))
         (= (logand stats 4294967295)
            (+ (channel-delta lo (logand b 255)) (channel-delta hi (shr b 8)))))))
