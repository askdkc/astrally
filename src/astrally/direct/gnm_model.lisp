; Archive topology rules for the GNM Shape evaluator.
; Axis-angle trigonometry and dense tensor operations use the numerical host.

(defun parent-valid ((joint i64) (parent i64)) bool
  (if (= joint 0) (or (= parent -1) (= parent 0))
    (and (> joint 0) (>= parent 0) (< parent joint))))

(defun deformation-route ((row i64) (follow i64) (driver i64) (controls i64)) i64
  (if (or (< row 0) (< follow 0) (>= follow controls)
          (< driver -1) (>= driver controls)
          (and (< row controls) (/= follow row))) -1
    (if (= driver -1) 0 (if (= driver follow) 1 2))))

; Bits indicate regions shared by every corner. Multi-region faces fail.
(defun udim-offset ((regions i64)) i64
  (if (= regions 1) 0
    (if (= regions 2) 1
      (if (= regions 4) 2
        (if (= regions 8) 3
          (if (= regions 16) 4
            (if (= regions 32) 5 (if (= regions 64) 6 -1))))))))

(defthm parents-precede-their-children ((joint i64) (parent i64))
  (requires (> joint 0))
  (implies (parent-valid joint parent) (and (>= parent 0) (< parent joint))))

(defthm driven-rows-use-control-indices ((row i64) (follow i64) (driver i64) (controls i64))
  (implies (> (deformation-route row follow driver controls) 0)
           (and (>= follow 0) (< follow controls) (>= driver 0) (< driver controls))))

(defthm valid-uv-tiles-are-on-first-row ((regions i64))
  (and (>= (udim-offset regions) -1) (<= (udim-offset regions) 6)))
