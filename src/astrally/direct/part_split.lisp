; Edge cost for straight-alpha sRGB. Keep a narrow saturated line even if
; only one channel changes. Alpha zero cuts the graph, including hidden RGB.
(defun boundary-cost ((dr i64) (dg i64) (db i64) (a i64) (b i64)) i64
  (if (or (= a 0) (= b 0)) -1
      (let* ((r (if (< dr 0) (- 0 dr) dr))
             (g (if (< dg 0) (- 0 dg) dg))
             (blue (if (< db 0) (- 0 db) db))
             (rg (if (> r g) r g))
             (peak (if (> rg blue) rg blue))
             (opacity (if (> a b) (- a b) (- b a))))
        (if (> peak (shr opacity 2)) peak (shr opacity 2)))))

(defthm bucket-domain ((r i64) (g i64) (b i64) (x i64) (y i64))
  (requires (and (<= -255 r) (<= r 255) (<= -255 g) (<= g 255)
                 (<= -255 b) (<= b 255) (<= 0 x) (<= x 255) (<= 0 y) (<= y 255)))
  (let ((cost (boundary-cost r g b x y)))
    (and (<= -1 cost) (<= cost 255) (= (< cost 0) (or (= x 0) (= y 0)))
         (= cost (boundary-cost (- 0 r) (- 0 g) (- 0 b) y x)))))

; Process edges from low to high contrast. Give small unmarked islands
; one extra band for joining their closest neighbour. A mark protects thin
; details from cleanup. Positive joins keep the left root, negative the right.
(defun join-regions ((cost i64) (edge i64) (area i64)
                     (left i64) (right i64) (mark-l bool) (mark-r bool) (keep i64)) i64
  (if (and (>= cost 0)
           (not (and (> keep 0) (> cost 3) (>= left keep) (>= right keep)
                     (or (>= left (* 2 keep)) (>= right (* 2 keep)))))
           (or (<= cost edge)
               (and (<= cost (* 2 edge))
                    (or (and (< left area) (not mark-l))
                        (and (< right area) (not mark-r))))))
      (if (>= left right) 1 -1) 0))

(defthm protected-edge ((cost i64) (edge i64) (area i64) (l i64) (r i64))
  (requires (> cost edge))
  (and (= (join-regions cost edge area l r true true 0) 0)
       (or (< l area) (< r area) (= (join-regions cost edge area l r false false 0) 0))))

(defthm barrier ((cost i64) (edge i64) (area i64) (l i64) (r i64) (a bool) (b bool))
  (requires (and (<= 0 edge) (<= edge 255) (or (< cost 0) (> cost (* 2 edge)))))
  (= (join-regions cost edge area l r a b 0) 0))

; Keep two large surfaces separate even at a weak bridge.
(defthm retain-large ((cost i64) (edge i64) (area i64) (l i64) (r i64) (keep i64))
  (requires (and (> cost 3) (> keep 0) (>= l (* 2 keep)) (>= r keep) (<= keep 8847360)))
  (= (join-regions cost edge area l r false false keep) 0))

; For a retained component, count pairs with one visible point inside
; and the other outside. A collapsed scene earns zero. Unretained specks
; cannot improve this score. The sum is bounded by visible^2.
(defun separation-score ((area i64) (visible i64)) i64
  (* area (- visible area)))

(defthm no-single-blob ((n i64))
  (and (= (separation-score n n) 0) (= (separation-score 0 n) 0)))

; On a highly fragmented ground a nearly solid object can absorb sparse,
; contrasting grains at its rim. Keep marked samples and interior detail.
(defun trim-grain ((area i64) (same i64) (marked bool)) bool
  (and (not marked) (>= area 128) (< same area) (>= (* same 100) (* area 98))))

(defthm retain-mark ((area i64) (same i64))
  (not (trim-grain area same true)))
