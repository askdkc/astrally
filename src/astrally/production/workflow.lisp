; Only the host supplies measured integers. Zero means deny. No shell commands or paths.
; Scoped MCP: 1 context, 2 live cast, 3 inventory, 4 artwork, 5 plan,
; 6 preparation, 7 execute once, 8 pending independent review.
(defun next-tool ((done i64) (cast i64) (pending i64)) i64
  (if (or (< pending 0) (< cast 0) (> cast 1)) 0
    (if (= done 0) 1
    (if (= done 1) (if (= cast 1) 2 3)
    (if (= done 2) (if (= cast 1) 3 0)
    (if (= done 3) (if (> pending 0) 4 0)
    (if (= done 4) (if (> pending 0) 4 5)
    (if (> pending 0) 0
    (if (= done 5) 6 (if (= done 6) 7 (if (= done 7) 8 0)))))))))))

; 1 base, 2 skull and neck, 3 hair, 4 assembly, 5 whole shape,
; 6 local detail, 7 UV and materials, 8 appearance and rotation.
(defun head-stage ((passed i64)) i64
  (if (and (>= passed 0) (< passed 8)) (+ passed 1) 0))

; An iteration limit, an average, and a producer verdict are never inputs.
(defun advance ((prior i64) (stage i64) (coverage i64) (failures i64)
                (regression i64) (review i64)) i64
  (if (and (= (+ prior 1) stage) (= coverage 1) (= failures 0)
           (= regression 0) (= review 1)) 1 0))

; Actions: 1 baseline, 2 diagnose and repair, 3 compare, 4 alternative,
; 5 independent redesign, 6 targeted trial, 7 research and demonstrate.
; Compare both remaining methods after independent design before choosing.
(defun strategy ((open i64) (misses i64) (limit i64) (remaining i64)) i64
  (if (or (< misses 0) (< remaining 0) (> remaining 2)) 0
    (if (= remaining 2) 6
    (if (= remaining 1) 4
    (if (>= misses 3) 5
    (if (= limit 1) 7
    (if (= open 0) 1
    (if (= misses 0) 2 (if (= misses 1) 3 4)))))))))

(defun finish ((passed i64) (required i64) (remaining i64)) i64
  (if (and (> required 0) (= passed required) (= remaining 0)) 1 0))

(defthm no-shortcut ((p i64) (s i64) (c i64) (f i64) (r i64) (v i64))
  (requires (or (not (= (+ p 1) s)) (not (= c 1)) (not (= f 0))
                (not (= r 0)) (not (= v 1))))
  (= (advance p s c f r v) 0))
(defthm no-unseen-art ((d i64) (k i64) (p i64))
  (requires (> p 0))
  (< (next-tool d k p) 5))
(defthm execute-only-after-prepare ((d i64) (k i64) (p i64))
  (requires (not (= d 6)))
  (not (= (next-tool d k p) 7)))
(defthm live-cast-first ((p i64))
  (requires (> p 0))
  (= (next-tool 1 1 p) 2))
(defthm no-early-texture ((p i64))
  (requires (< p 6))
  (< (head-stage p) 7))
(defthm change-strategy ((m i64) (l i64))
  (requires (>= m 3))
  (= (strategy 1 m l 0) 5))
(defthm no-partial-finish ((p i64) (n i64) (r i64))
  (requires (or (< p n) (not (= r 0))))
  (= (finish p n r) 0))
