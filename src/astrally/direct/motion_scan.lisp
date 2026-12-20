; Project both swept intervals onto one axis. A hit requires overlap
; on every axis, including a single shared endpoint.
(defun overlaps ((p i64) (q i64) (lo i64) (hi i64)) bool
  (not (or (and (< p lo) (< q lo)) (and (> p hi) (> q hi)))))

(defthm no-lost-intersection ((p i64) (q i64) (lo i64) (hi i64) (x i64))
  (requires (and (<= lo x) (<= x hi)
                 (or (and (<= p x) (<= x q)) (and (<= q x) (<= x p)))))
  (overlaps p q lo hi))

; A root or explicit world rotation is absolute (-1). Otherwise compose
; with the already computed parent. Reject malformed links before lookup.
(defun rotation-source ((joint i64) (parent i64) (absolute bool)) i64
  (if (or (< parent -1) (>= parent joint) (/= (= joint 0) (= parent -1)))
      -2 (if absolute -1 parent)))

(defthm earlier-parent ((joint i64) (parent i64) (absolute bool))
  (requires (<= 0 joint))
  (let ((k (rotation-source joint parent absolute)))
    (or (< k 0) (and (< k joint) (= k parent) (not absolute)))))

; The most recent emitted local quaternion fixes the hemisphere.
(defun key-sign ((has-key bool) (negative-dot bool)) i64
  (if (and has-key negative-dot) -1 1))

(defthm first-key ((negative-dot bool)) (= (key-sign false negative-dot) 1))

; A quadratic Bernstein curve stays in the convex hull of its coefficients.
; Retain uncertain faces for the precise solver, including a zero at either end.
(defun stable-axis ((a i64) (b i64) (c i64)) bool
  (or (and (> a 0) (> b 0) (> c 0)) (and (< a 0) (< b 0) (< c 0))))

(defthm zero-in-hull ((a i64) (b i64) (c i64))
  (= (not (stable-axis a b c))
     (and (or (<= a 0) (<= b 0) (<= c 0)) (or (>= a 0) (>= b 0) (>= c 0)))))
