; Sculta-Pipe box's welded vertices and outward faces, in construction order.
; Arguments are integral micrometres. Coordinates use half-micrometre units
; so an odd dimension retains its exact centre.

(defun signed-axis ((length i64) (positive bool)) i64
  (if positive length (- length)))

(defthm exact-centred-extent ((length i64))
  (requires (and (>= length 100) (<= length 10000000)))
  (and (= (+ (signed-axis length true) (signed-axis length false)) 0)
       (= (- (signed-axis length true) (signed-axis length false)) (* 2 length))))

(defun box-length ((i i64)) i64
  (let ((value (arg-int-or i 0)))
    (if (and (>= value 100) (<= value 10000000)) value 0)))

(defun vertex ((i i64) (x i64) (y i64) (z i64)) str
  (let ((ring (logand i 3)))
    (cat (decimal (signed-axis x (or (= ring 1) (= ring 2))))
      (cat " " (cat (decimal (signed-axis y (>= ring 2)))
        (cat " " (decimal (signed-axis z (>= i 4)))))))))

(let ((x (box-length 0)) (y (box-length 1)) (z (box-length 2)))
  (when (and (> x 0) (> y 0) (> z 0))
    (fold (i 0 8) (n 0) (progn (print (vertex i x y z)) (+ n 1)))
    (print "4 5 6 7")
    (print "0 3 2 1")
    (print "0 1 5 4")
    (print "2 3 7 6")
    (print "3 0 4 7")
    (print "1 2 6 5")))
