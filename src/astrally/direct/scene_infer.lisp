; Screen-space cues, not material or geometry measurements. Fractions in
; thousandths, signed aspect = 1000*(width-height)/max(width,height).
; 0 unknown, 1 backdrop, 2 sky, 3 ground, 4 support, 5 round object,
; 6 column, 7 panel, 8 highlight, 9 trim, 10 foreground object.
(defun scene-role ((edges i64) (top bool) (base bool) (width i64) (height i64)
                   (bottom i64) (aspect i64) (fill i64) (area i64)
                   (red i64) (green i64) (blue i64) (round bool)) i64
  (if (and top (not base) (> width 700) (> blue (+ red 22)) (> blue green)) 2
    (if (and base (not top) (> width 700) (< height 650)) 3
    (if (and (>= edges 3) (> area 90)) 1
    (if (and (< area 4) (> red 210) (> green 210) (> blue 195)) 8
    (if (and (>= width 480) (> bottom 690) (> aspect 390) (> area 55)) 4
    (if (and round (> area 1)) 5
    (if (and (< aspect -210) (>= fill 650) (> area 12)) 6
    (if (and (> fill 930) (>= area 12)) 7
    (if (and (< area 50) (or (> aspect 760) (< aspect -760))) 9
    (if (and (> area 8) (> fill 300)) 10 0)))))))))))

; Distance to a named exemplar in mean colour, silhouette, relative size
; and position. Use absolute differences to bound the effect of outliers.
(defun example-cost ((r i64) (g i64) (b i64) (aspect i64) (fill i64)
                     (width i64) (height i64) (x i64) (y i64)) i64
  (+ (* 4 (+ r g b)) aspect fill (shr (+ width height) 1) (shr (+ x y) 2)))

(defun accept-example ((first i64) (second i64)) bool
  (and (<= first 450) (>= (- second first) 90)))

(defthm reject-tie ((d i64))
  (not (accept-example d d)))

; A-B-A runs are evidence that A continues behind B. Reject nearly
; symmetric evidence and do not force an enclosing backdrop to the front.
(defun occlusion-vote ((front i64) (back i64) (hits i64) (reverse i64)) i64
  (if (and (> front 0) (> back 0) (/= front back)
           (>= hits 2) (> hits (* 2 reverse)))
      (- hits reverse) 0))

(defthm no-self-occlusion ((a i64) (f i64) (b i64))
  (= (occlusion-vote a a f b) 0))

; Tie break among unconstrained surfaces. Low scores are closer.
(defun depth-prior ((role i64) (bottom i64)) i64
  (if (= role 2) 4000
    (if (= role 1) 3500
    (if (= role 3) 3000
    (if (= role 4) 2500
    (if (= role 8) 0 (- 2000 bottom)))))))

; Each ordered layer has a separate interval. Within it estimate convex
; relief on rounded silhouettes, or recession on support planes.
(defun relief ((role i64) (u i64) (v i64)) i64
  (let* ((r2 (+ (* u u) (if (= role 6) 0 (* v v))))
         (r (if (< r2 0) 0 (if (> r2 65536) 65536 r2))))
    (if (or (= role 5) (= role 6)) (+ 128 (shr (* r 3) 8))
    (if (or (= role 3) (= role 4)) (- 512 v) 512))))

(defthm separate-bands ((role i64) (u i64) (v i64))
  (requires (and (<= -256 u) (<= u 256) (<= -256 v) (<= v 256)))
  (let ((z (relief role u v))) (and (> z 0) (< z 1024))))

; 0 unsupported, 1 left only, 2 right only, 3 matched continuation.
(defun backing ((here i64) (left i64) (right i64) (dl i64) (dr i64)) i64
  (let ((l (> left here)) (r (> right here)))
    (if (<= here 0) 0
    (if (and l r (= left right)) 3
    (if (and l (or (not r) (<= dl dr))) 1
    (if r 2 0))))))

(defthm farther-only ((here i64) (l i64) (r i64) (x i64) (y i64))
  (let ((pick (backing here l r x y)))
    (and (or (= pick 0) (> here 0))
         (or (= pick 0) (= pick 2) (> l here))
         (or (= pick 0) (= pick 1) (> r here))
         (or (/= pick 3) (= l r)))))

; Prefer a supported bridge, then a short span with compatible endpoints.
(defun support-cost ((pick i64) (dl i64) (dr i64) (jump i64) (diagonal bool)) i64
  (let ((length (if (= pick 3) (+ dl dr)
    (if (= pick 1) dl dr))))
    (+ (if (= pick 3) (* jump 4) 100000000)
       (* length (if diagonal 14 10)))))

(defun interpolate ((a i64) (b i64) (t16 i64)) i64
  (shr (+ (* (- 65536 t16) a) (* t16 b) 32768) 16))

(defthm constant-plate ((byte i64) (t16 i64))
  (requires (and (<= 0 byte) (<= byte 255)))
  (= (interpolate byte byte t16) byte))

; Relax one unknown colour channel on a scale pyramid. Values use eight
; fractional bits. A Dirichlet sample is never changed by the solver.
(defun harmonic ((fixed bool) (here i64) (left i64) (right i64) (up i64) (down i64)) i64
  (if fixed here (shr (+ left right up down 2) 2)))

(defthm bounded-colour ((a i64) (b i64) (c i64) (d i64))
  (requires (and (<= 0 a) (<= a 65280) (<= 0 b) (<= b 65280)
                 (<= 0 c) (<= c 65280) (<= 0 d) (<= d 65280)))
  (let ((v (harmonic false 0 a b c d))) (and (<= 0 v) (<= v 65280))))

; A broad sheet spanning an occluder can displace a one-sided guess.
; Keep a directly bracketed local object ahead of a more distant sheet.
(defun sheet-support ((here i64) (prior i64) (candidate i64) (method i64)) bool
  (and (> here 0) (> candidate here)
       (or (< method 2) (<= candidate prior))))

(defthm visible-not-covered ((here i64) (prior i64) (candidate i64) (method i64))
  (requires (<= candidate here))
  (not (sheet-support here prior candidate method)))

; A specular lobe is a lighting cue, never a new physical owner by itself.
; Reunite colour fragments only with strong contour and contrast evidence.
(defun reflective-shell ((rim i64) (glints i64) (range i64) (purity i64)
                         (coverage i64) (opaque bool) (locked bool)) bool
  (and opaque (not locked) (>= rim 680) (>= glints 2)
       (>= range 95) (>= purity 930) (>= coverage 210)))

(defthm independent-parts-protected ((a i64) (b i64) (c i64) (d i64) (e i64) (f bool))
  (not (reflective-shell a b c d e f true)))

; Distinguish a near-neutral glint, a bright or coloured reflected band,
; and the main body. Inputs refer to the fitted surface's local palette.
(defun reflection-class ((peak i64) (low i64) (value i64) (base i64) (chroma i64)) i64
  (if (and (>= peak 234) (>= low 193) (>= value (+ base 30))) 2
      (if (or (>= value (+ base 29)) (> chroma 36)) 3 1)))

; Compare brightness in Q8 display codes, including sub-byte differences.
; Shadow candidates must be darker than their own receiver. Chromatic
; residual is the largest absolute channel error after scaling to equal light.
; A soft boundary allows partial attenuation at a penumbra.
(defun shadow-weight ((enabled bool) (light i64) (lit i64) (error i64)
                      (window i64) (flat bool)) i64
  (let* ((loss (- lit light))
         (fade (shr (* 24 (- loss 512)) 8))
         (limit (if (> fade 256) 256 fade)))
    (if (and enabled (> loss 0) (>= lit 6144) (<= error 18))
        (if (and flat (<= error 3)) window
            (if (> loss 512) (shr (* limit window) 8) 0)) 0)))

(defthm never-touch-protected ((a i64) (b i64) (c i64) (d i64) (flat bool))
  (= (shadow-weight false a b c d flat) 0))

(defthm never-brighten-lit ((a i64) (b i64) (c i64) (d i64) (flat bool))
  (requires (and (<= 0 b) (<= b a) (<= a 65280)))
  (= (shadow-weight true a b c d flat) 0))

(defun relight-byte ((old i64) (reference i64) (weight i64)) i64
  (if (> reference old)
      (+ old (shr (+ (* (- reference old) weight) 128) 8)) old))

(defthm zero-weight-preserves ((old i64) (reference i64))
  (= (relight-byte old reference 0) old))

; A small bright patch enclosed by a single material may belong to
; a planar or irregular reflector. Keep ambiguous rims independent.
(defun enclosed-glint ((boundary i64) (ratio i64) (neutral i64)
                       (contrast i64) (locked bool)) bool
  (and (not locked) (>= boundary 900) (<= ratio 100)
       (>= neutral 500) (>= contrast 60)))

(defthm glint-lock ((a i64) (b i64) (c i64) (d i64))
  (not (enclosed-glint a b c d true)))

; A hard shadow may have been split off as a separate dark island.
; Accept a shallow, attached island only if it has no authored identity.
(defun contact-island ((near bool) (wide bool) (small bool) (dark bool) (authored bool)) bool
  (and near wide small dark (not authored)))

(defthm no-authored-shadow ((a bool) (b bool) (c bool) (d bool))
  (not (contact-island a b c d true)))
