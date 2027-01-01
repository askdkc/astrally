; JAPANIMATION prompt compiler. The host passes text as data and exact clock ticks.
; Formats: 0 ask, -1 delegate, 1 timed, 2 story, 3 minimal, 4 causal,
; 5 audio-driven, 6 one-take, 7 json. Sound: 0 natural, 1 silent, 2 music.

(defun recommendation ((focus i64) (continuous bool) (sound-led bool) (cuts i64)) i64
  (cond ((= focus 7) 7)
        ((> cuts 1) 1)
        (continuous 6)
        (sound-led 5)
        ((and (>= focus 1) (<= focus 7)) focus)
        (else 2)))

(defun choose-format ((requested i64) (recommended i64)) i64
  (if (= requested -1) recommended requested))

(defun covers ((previous i64) (start i64) (end i64) (duration i64)) bool
  (and (= previous start) (>= start 0) (< start end) (<= end duration)))

(defun valid-duration ((duration i64) (rate i64)) bool
  (and (> rate 0) (<= rate 1000000000)
       (<= (* 3 rate) duration) (<= duration (* 45 rate))))

(defun valid-camera ((continuous bool) (cuts i64)) bool
  (or (not continuous) (= cuts 1)))

(defthm choice-is-explicit ((recommended i64))
  (= (choose-format 0 recommended) 0))
(defthm no-gap-or-overlap ((previous i64) (start i64) (end i64) (duration i64))
  (requires (/= previous start))
  (not (covers previous start end duration)))
(defthm one-take-has-one-cut ((cuts i64))
  (requires (/= cuts 1))
  (not (valid-camera true cuts)))

; Rows: start tick, end tick, start label, end label, cut flag, intent,
; observable action, camera, key pose, VFX, sound cue, continuity.
(defun text-arg ((index i64)) str
  (if (and (>= index 0) (< index (argc))) (arg index) ""))

(defun row ((index i64) (field i64)) str
  (text-arg (+ 17 (* 12 index) field)))

(defun cut-start ((index i64)) bool
  (or (= index 0) (= (row index 4) "1")))

(defun span-label ((first i64) (last i64)) str
  (cat (row first 2) (cat "–" (cat (row last 3) "s"))))

(defun cut-end ((first i64) (count i64)) i64
  (fold (i (+ first 1) count) (last (- count 1))
    (if (and (= last (- count 1)) (cut-start i)) (- i 1) last)))

(defun label ((title str) (content str)) str
  (if (= content "") "" (cat title (cat content "。"))))

(defun render-beat ((index i64) (format i64)) unit
  (if (= format 3) (write " ")
    (write (cat (span-label index index) (cat "｜" (cat (row index 5) "\n")))))
  (when (and (/= format 1) (= (row index 4) "1"))
    (write (cat (row index 2) "秒でカットを切り替える。")))
  (when (= format 5) (write (label "音のきっかけ　" (row index 10))))
  (when (= format 4) (write (label "作用と結果　" (row index 6))))
  (write (label "カメラ　" (row index 7)))
  (unless (= format 4) (write (label "画面　" (row index 6))))
  (write (label "原画　" (row index 8)))
  (write (label "効果　" (row index 9)))
  (unless (= format 5) (write (label "音　" (row index 10))))
  (write (label "次の画面へ　" (row index 11)))
  (unless (= format 3) (print "")))

(defun section ((title str) (body str)) unit
  (print title)
  (print body)
  (print ""))

(defun camera-direction ((locked bool) (continuous bool)) str
  (cond (locked "固定構図で全尺を一続きに撮る。")
        (continuous "カメラの経路をつなぎ、全尺を一続きに撮る。")
        (else "")))

(defun audio-direction ((sound i64)) str
  (cond ((= sound 1) "全編無音。")
        ((= sound 2) "指定された音楽と音のきっかけを指定の位置に置く。")
        (else "BGMなし。指定された環境音・効果音・台詞を使う。")))

(defun render-prompt ((format i64) (count i64) (continuous bool) (locked bool)
                     (sound i64) (sound-led bool)) unit
  (let ((style (text-arg 9)) (cast (text-arg 10)) (space (text-arg 11))
        (light (text-arg 12)) (motion (text-arg 13)) (fx (text-arg 14))
        (continuity (text-arg 15)) (frames (text-arg 16))
        (camera (camera-direction locked continuous))
        (audio (cat (audio-direction sound)
                    (if sound-led "指定の音を次の動きのきっかけにする。" ""))))
    (if (= format 1)
      (progn
        (section "【01｜全体の画風】" style)
        (section "【02｜人物と参照素材】" (cat cast (cat " " frames)))
        (section "【03｜空間と初期配置】" space)
        (section "【04｜色と光】" light)
        (section "【05｜芝居と動き】" motion)
        (section "【06｜効果の作画】" fx)
        (print "【07｜カット割り】")
        (unless (= camera "") (print camera)))
      (progn
        (write (label "" style))
        (write (label "" cast))
        (write (label "" space))
        (write (label "" light))
        (write (label "" motion))
        (write (label "" fx))
        (write frames)
        (write camera)
        (unless (= format 3) (print ""))))
    (fold (i 0 count) (cut 0)
      (let ((new-cut (and (= format 1) (cut-start i))))
        (when new-cut
          (let ((number (+ cut 1)))
            (print (cat "CUT " (cat (if (< number 10) "0" "")
                   (cat (decimal number) (cat "｜" (span-label i (cut-end i count)))))))))
        (render-beat i format)
        (if new-cut (+ cut 1) cut)))
    (if (= format 1)
      (progn (section "【08｜音】" audio) (section "【09｜連続性と制約】" continuity))
      (print (cat audio continuity)))))

(defun timeline-error ((count i64) (duration i64)) str
  (let ((end (fold (i 0 count) (previous 0)
               (let ((start (arg-int-or (+ 17 (* 12 i)) -1))
                     (end (arg-int-or (+ 18 (* 12 i)) -1)))
                 (cond ((< previous 0) previous)
                       ((covers previous start end duration) end)
                       (else (- (+ i 1))))))))
    (cond ((< end 0) (cat "Timeline gap, overlap or out of range at beat " (decimal (- end))))
          ((/= end duration) "Timeline must cover the full shot")
          (else ""))))

(let* ((requested (arg-int-or 0 0)) (focus (arg-int-or 1 0))
       (continuous (= (text-arg 2) "1")) (locked (= (text-arg 3) "1"))
       (sound-led (= (text-arg 4) "1")) (sound (arg-int-or 5 0))
       (rate (arg-int-or 6 0)) (duration (arg-int-or 7 0))
       (count (arg-int-or 8 0))
       (cuts (fold (i 0 count) (n 0) (if (cut-start i) (+ n 1) n)))
       (audible (fold (i 0 count) (any false) (or any (/= (row i 10) ""))))
       (recommended (recommendation focus (or locked continuous) sound-led cuts))
       (format (choose-format requested recommended))
       (one-take (or continuous locked (= format 6)))
       (message
         (cond ((not (valid-duration duration rate)) "Expected a prompt duration of 3–45 seconds")
               ((not (valid-camera one-take cuts)) "Continuous photography cannot contain a cut")
               ((and (= sound 1) (or sound-led audible (= format 5)))
                "Silent direction conflicts with a sound cue or sound-led format")
               ((and (/= format 0) (or sound-led (= format 5)) (not audible))
                "Sound-led direction requires a timed sound cue")
               ((/= format 0) (timeline-error count duration))
               (else ""))))
  (if (/= message "")
    (progn (print "error") (print message))
    (progn
      (print format)
      (print recommended)
      (print cuts)
      (print (if one-take 1 0))
      (when (and (> format 0) (< format 7))
        (render-prompt format count one-take locked sound (or sound-led (= format 5)))))))
