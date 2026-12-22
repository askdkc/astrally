; IEEE binary32 words. Magnitudes above 65504 include all infinities and NaNs.
; 0x3f7ff000 is halfway between the half below 1 and 1 (ties round to 1).
; Each 6-bit counter receives at most 32 increments per Apple SIMD group.
(defkernel finish-range ((pixels i32 1 268435456) (frame (buffer int4)))
  (sum i32) (grid pixels)
  (ensures (and (>= result 0) (<= result 4161)))
  (let* ((v (load frame gid))
         (r (lane v 0)) (g (lane v 1)) (b (lane v 2)) (a (lane v 3))
         (bad (> (max (max (logand r 2147483647) (logand g 2147483647))
                      (max (logand b 2147483647) (logand a 2147483647))) 1199562752))
         (outside (or (> (max r (max g b)) 1065353216)
                      (and (< r 0) (/= r -2147483648))
                      (and (< g 0) (/= g -2147483648))
                      (and (< b 0) (/= b -2147483648)))))
    (+ (if outside 1 0) (if (< a 1065349120) 64 0) (if bad 4096 0))))
