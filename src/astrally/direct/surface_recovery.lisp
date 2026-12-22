; Integer RGB evidence from different copies of a motif. Flat runs cannot
; establish a repeat. Test the dark lines as well as the large colour fields.
(defun repeat-hit ((dr i64) (dg i64) (db i64)) bool
  (and (<= -4 dr) (<= dr 4) (<= -4 dg) (<= dg 4) (<= -4 db) (<= db 4)))

(defun accept-shift ((tested i64) (hits i64)) bool
  (and (>= tested 64) (>= (* hits 100) (* tested 76))))

(defun supported-phase ((total i64) (hits i64)) bool
  (and (>= hits 3) (>= (* 2 hits) total)))

(defthm no-lone-donor ((total i64) (hits i64))
  (requires (< hits 3))
  (not (supported-phase total hits)))

; A supported phase can be dark in the pattern itself. Require a loss
; relative to the *same* phase, not a global luminance threshold. Permit
; channel-dependent losses from coloured lights, but reject a pigment change.
(defun shadow-evidence ((dr i64) (dg i64) (db i64) (opaque bool)) i64
  (let* ((peak (if (> dr dg) dr dg))
         (loss (if (> peak db) peak db))
         (floor (if (< dr dg) dr dg))
         (least (if (< floor db) floor db)))
    (if (and opaque (>= least -2) (> loss 0)
             (or (< loss 8) (>= (* 12 least) loss)))
        loss 0)))

(defthm unchanged-motif ((opaque bool))
  (= (shadow-evidence 0 0 0 opaque) 0))

; A shadow branch must continue out from the contact, not just be a
; distant dark mark. The input counts are distinct occupied distance bins.
(defun branch ((near i64) (far i64) (support i64)) bool
  (and (>= near 2) (>= far 2) (>= support 6)))

; A light's mask gives its occluded fraction in linear coverage codes.
; Use one sum before division, including when two penumbras overlap.
(defun transmitted ((sum i64) (power i64) (blocked i64)) i64
  (+ sum (* power (- 255 blocked))))

(defthm no-double-subtraction ((s i64) (a i64) (b i64) (u i64) (v i64))
  (= (transmitted (transmitted s a u) b v)
     (transmitted (transmitted s b v) a u)))

(defthm extinction ((s i64) (power i64))
  (= (transmitted s power 255) s))

; Zero and severely underexposed channels cannot be inverted reliably.
(defun recoverable ((lit i64) (seen i64)) bool
  (and (> lit 0) (> seen 0) (<= seen lit) (>= (* seen 16) lit)))

(defthm black-is-unknown ((lit i64))
  (not (recoverable lit 0)))

; Return the numerator of a rounded, saturated linear-light quotient.
; The host handles integer division for the numeric shared-library ABI.
(defun unshadow ((code i64) (lit i64) (seen i64)) i64
  (let ((estimate (+ (* code lit) (shr seen 1)))
        (maximum (* 65535 seen)))
    (if (> estimate maximum) maximum estimate)))

(defthm preserve-black ((lit i64) (seen i64))
  (requires (and (<= 1 seen) (<= seen 267386880)))
  (< (unshadow 0 lit seen) seen))

; A stationary texture needs comparable colour and local variation in
; several independent neighbourhoods. A flat patch cannot seed synthesis.
(defun texture-sample ((mean-gap i64) (roughness i64) (roughness-gap i64)) bool
  (and (<= mean-gap 22) (>= roughness 12) (<= roughness-gap 18)))

(defthm no-smooth-exemplar ((x i64) (y i64))
  (not (texture-sample x 0 y)))

; Robust border loss for choosing an observed patch next to a missing block.
; Full colour contrast is bounded so isolated bright points cannot dominate.
(defun seam-cost ((dr i64) (dg i64) (db i64)) i64
  (let ((r (if (< dr 0) (- 0 dr) dr))
        (g (if (< dg 0) (- 0 dg) dg))
        (b (if (< db 0) (- 0 db) db)))
    (let ((d (+ r g b))) (if (> d 192) 192 d))))

(defthm zero-at-match () (= (seam-cost 0 0 0) 0))

; For nonperiodic textures compare neighbourhood means. Fade the correction
; at the penumbra and retain the original pixel's high-frequency variation.
(defun grain-weight ((loss i64) (samples i64) (r i64) (g i64) (b i64)) i64
  (let ((ramp (* (- loss 6) 24)))
    (if (or (< samples 24) (<= loss 6)
            (and (< loss 12) (< (+ r g b) 24)))
        0 (if (> ramp 256) 256 ramp))))

(defun grain-code ((original i64) (gain i64) (weight i64)) i64
  (let* ((v (shr (+ (* original gain) 2048) 12))
         (lift (if (> v 255) 255 (if (< v original) original v))))
    (+ original (shr (+ 128 (* weight (- lift original))) 8))))

(defthm zero-grain-weight ((original i64) (gain i64))
  (= (grain-code original gain 0) original))
