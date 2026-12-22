; Astrally short-film review plan. Study source (no upstream code or assets):
; https://github.com/yoshi-visuals/shorts/tree/5aecc58d52b4f208f0320755148ec869d3ac9458
;
; 1. Pin one editable world, film camera, clock and a protected part at each cue.
;    Sample offsets are zero based. Frame f starts at floor(f * rate / fps).
;    Test membership without rounding or accumulating per-frame durations.
(defun owns-sample ((sample i64) (fps i64) (rate i64) (frame i64)) bool
  (let ((end (* (+ sample 1) fps)))
    (and (< (* frame rate) end) (<= end (* (+ frame 1) rate)))))

; 2. Inspect the approach, event and release. -1 means no adjacent exposure.
;    A loop also needs the seam even if there is no cue there.
(defun before-cue ((frame i64) (frames i64) (looping bool)) i64
  (if (and (= frame 0) looping) (- frames 1) (- frame 1)))

(defun after-cue ((frame i64) (frames i64) (looping bool)) i64
  (if (= (+ frame 1) frames) (if looping 0 -1) (+ frame 1)))

; Independently check the reported frame against both absolute sample boundaries.
(defun review-window ((sample i64) (fps i64) (rate i64) (frames i64)
                      (looping bool) (left i64) (frame i64) (right i64)) bool
  (and (>= frame 0) (< frame frames)
       (owns-sample sample fps rate frame)
       (= left (before-cue frame frames looping))
       (= right (after-cue frame frames looping))))

; The camera and sound keep the original frame. Only the designated cel layer
; samples its pose at the start of a hold, counted from frame zero.
(defun cel-exposure ((frame i64) (hold i64) (index i64) (pose i64)) bool
  (and (> hold 0) (>= index 0) (= pose (* index hold))
       (<= pose frame) (< frame (+ pose hold))))

; 3. Split wire and untextured clay against final at identical framing. For a
;    hybrid transition isolate each look first. Orbit separately, then reset.
; 4. Compare preview and delivery at equal aspect. Keep the clock and camera
;    fixed when reducing resolution or simulation density.
(defun matched-tiers ((w i64) (h i64) (width i64) (height i64)) bool
  (and (> w 0) (> h 0) (< w width) (< h height)
       (= (* w height) (* h width))))

(defthm loop-seam ((frames i64))
  (requires (>= frames 2))
  (and (= (before-cue 0 frames true) (- frames 1))
       (= (after-cue (- frames 1) frames true) 0)))

(defthm open-ends ((frames i64))
  (requires (>= frames 2))
  (and (= (before-cue 0 frames false) -1)
       (= (after-cue (- frames 1) frames false) -1)))

; Concrete schedules also get checked by create-3d. No theorem inspects pixels.
(defthm fractional-boundary ((rate i64))
  (requires (= rate 44100))
  (and (owns-sample 1836 24 rate 0) (owns-sample 1837 24 rate 1)))
