; A cleared Z buffer contains +0 or -0. Any nonzero IEEE-754 word marks
; its group occupied, including diagnostic infinities and NaNs.
(defkernel depth-tiles ((n i32 1 67108864) (depth (buffer i32)))
  (sum i32) (grid n)
  (ensures (and (>= result 0) (<= result 1)))
  (if (= (logand (load depth gid) 2147483647) 0) 0 1))
