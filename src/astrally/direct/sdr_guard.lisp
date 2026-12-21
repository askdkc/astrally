; Two independent flags per SIMD group. +0 and -0 both name table entry 0.
; Positive, finite binary16 values up to 1.0 occupy indices 1..15360.
(defkernel sdr-guard ((n i32 1 67108864) (opaque i32 0 1) (frame (buffer int2)))
  (sum i32) (grid n)
  (ensures (and (>= result 0) (<= result 257)))
  (let* ((v (load frame gid)) (rg (lane v 0)) (ba (lane v 1))
         (r (logand rg 65535)) (g (+ (if (< rg 0) 32768 0) (shr (logand rg 2147483647) 16)))
         (b (logand ba 65535)) (a (+ (if (< ba 0) 32768 0) (shr (logand ba 2147483647) 16)))
         (invalid (or (and (> r 15360) (/= r 32768))
                      (and (> g 15360) (/= g 32768))
                      (and (> b 15360) (/= b 32768))
                      (and (> a 15360) (/= a 32768)))))
    (+ (if invalid 1 0) (if (and (= opaque 1) (/= a 15360)) 256 0))))
