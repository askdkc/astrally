; Audit each xyz displacement as IEEE binary32 words. Ignore signed zeros.
; Lane 3 is the immutable pinned flag copied into the trace by the solver.
(defkernel inspect ((n i32 1 4194304) (trace (buffer int4)))
  (map i32) (grid n)
  (ensures (and (>= result 0) (<= result 2)))
  (let* ((d (load trace gid))
         (x (logand (lane d 0) 2147483647))
         (y (logand (lane d 1) 2147483647))
         (z (logand (lane d 2) 2147483647))
         (peak (max x (max y z))))
    (if (>= peak 2139095040) 2
        (if (and (/= (lane d 3) 0) (> peak 0)) 1 0))))
