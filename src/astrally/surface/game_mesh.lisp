; Quad ratio applies to each editable mesh. Never pool it across objects.
(defun game-topology ((faces i64) (quads i64) (percent i64) (triangles i64)
                      (valid-uv i64)) bool
  (and (> faces 0) (>= quads 0) (<= quads faces)
       (>= percent 0) (<= percent 100)
       (>= (* 100 quads) (* percent faces))
       (> triangles 0) (= valid-uv triangles)))

; Input sizes are decoded pixel counts. Missing channels contribute zero.
(defun game-pbr ((base i64) (roughness i64) (metallic i64) (normal i64)) bool
  (and (> base 0) (> roughness 0) (> metallic 0) (> normal 0)))

; A zero texture limit denotes the untextured topology check only.
(defun game-budget ((triangles i64) (limit i64) (texels i64) (texture-limit i64)
                    (slots i64) (covered i64)) bool
  (and (> triangles 0) (<= triangles limit)
       (or (and (= texture-limit 0) (= texels 0) (= covered 0))
           (and (> texels 0) (<= texels texture-limit)
                (> slots 0) (= covered slots)))))

(defthm no-partial-uv ((f i64) (q i64) (p i64) (n i64) (valid i64))
  (requires (< valid n))
  (not (game-topology f q p n valid)))

(defthm no-uncovered-material ((n i64) (limit i64) (size i64) (cap i64)
                               (slots i64) (covered i64))
  (requires (and (> cap 0) (< covered slots)))
  (not (game-budget n limit size cap slots covered)))

(defthm no-missing-map ((base i64) (roughness i64) (metallic i64) (normal i64))
  (requires (or (= base 0) (= roughness 0) (= metallic 0) (= normal 0)))
  (not (game-pbr base roughness metallic normal)))
