; One output per query. A horizontal run repeated on adjacent rows forms
; a filled integer rectangle. Clamp independently for the exact nearest site.
(defkernel edge-min ((n i32 1 268435456) (runs i32 1 4096)
                     (queries (buffer i32)) (boxes (buffer int2)))
  (map i32) (grid n)
  (ensures (and (>= result 0) (<= result 2147352578)))
  (let* ((q (load queries gid))
         (x (logand q 32767)) (y (shr (logand q 2147483647) 16)))
    (min-over (i (min runs count))
      (let* ((box (load boxes i)) (a (lane box 0)) (b (lane box 1))
             (left (logand a 32767)) (top (shr (logand a 2147483647) 16))
             (right (logand b 32767)) (bottom (shr (logand b 2147483647) 16))
             (dx (- x (max left (min right x)))) (dy (- y (max top (min bottom y)))))
        (+ (* dx dx) (* dy dy))))))
