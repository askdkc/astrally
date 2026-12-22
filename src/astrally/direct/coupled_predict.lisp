; Damped Verlet in displacement space. The last drive lane is decay,
; the other three are acceleration * dt^2. Keep fixed stations at rest.
(defkernel predict ((n i32 1 65536) (now (buffer float4)) (old (buffer float4))
                    (drive (buffer float4)) (pins (buffer i32)))
  (map float4) (grid n)
  (let* ((x (load now gid)) (v (- x (load old gid))) (f (load drive gid))
         (y (+ x (* v (lane f 3)))))
    (if (= (load pins gid) 1)
        (float4 0.0 0.0 0.0 0.0)
        (+ y (float4 (lane f 0) (lane f 1) (lane f 2) 0.0)))))
