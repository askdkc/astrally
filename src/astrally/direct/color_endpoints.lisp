; RGBA8 or BGRA8 packed little endian. All four tests are RGB permutation
; invariant. Keep four six-bit counters independent within each SIMD group.
(defkernel color-endpoints ((pixels i32 1 8847360) (frame (buffer i32)))
  (sum i32) (grid pixels)
  (ensures (and (>= result 0) (<= result 266305)))
  (let* ((v (load frame gid))
         (rgb (logand v 16777215))
         (r (logand rgb 255))
         (g (logand (shr rgb 8) 255))
         (b (shr rgb 16)))
    (if (= v rgb) 0
        (+ 1 (if (= rgb 0) 64 0)
             (if (= rgb 16777215) 4096 0)
             (if (= (max (max r g) b) 255) 262144 0)))))
