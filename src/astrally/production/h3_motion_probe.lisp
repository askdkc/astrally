; Read the dimensions and exact sample clock of an unfragmented AVC
; video track. The host passes only the hex-encoded moov atom payload.

(defun nibble ((hex str) (i i64)) i64
  (let ((c (byte-at hex i)))
    (if (<= c 57) (- c 48) (- c 87))))

(defun octet ((hex str) (i i64)) i64
  (+ (* 16 (nibble hex (* 2 i))) (nibble hex (+ 1 (* 2 i)))))

(defun word ((hex str) (start i64) (width i64)) i64
  (fold (i start (+ start width)) (value 0) (+ (* value 256) (octet hex i))))

(defun tag-is ((hex str) (start i64) (tag str)) bool
  (= (slice hex (* 2 start) (* 2 (+ start 4))) tag))

; A range contains a payload offset and the exclusive end. An empty node
; represents a missing or unsupported structure.
(defun range ((start i64) (end i64)) node
  (let ((out (node (decimal start)))) (push! out (node (decimal end))) out))

(defun start-of ((box node)) i64 (integer (tag box)))
(defun end-of ((box node)) i64 (integer (tag (at box 0))))

(defun children ((hex str) (parent node) (kind str)) node
  (let ((rows (node "")) (cursor (node (tag parent))) (end (end-of parent))
        (ok (node "yes")))
    (while (and (= (tag ok) "yes") (< (integer (tag cursor)) end))
      (let ((p (integer (tag cursor))))
        (if (< (- end p) 8)
            (set-tag! ok "")
          (let ((size (word hex p 4)))
            (if (or (< size 8) (> size (- end p)))
                (set-tag! ok "")
              (progn
                (when (tag-is hex (+ 4 p) kind)
                  (push! rows (range (+ p 8) (+ p size))))
                (set-tag! cursor (decimal (+ p size)))))))))
    (if (= (tag ok) "yes") rows (node ""))))

(defun only ((hex str) (parent node) (kind str)) node
  (if (= (size parent) 0) (node "")
    (let ((found (children hex parent kind)))
      (if (= (size found) 1) (at found 0) (node "")))))

(defun length-of-box ((box node)) i64
  (if (= (size box) 0) 0 (- (end-of box) (start-of box))))

(defun gcd ((a i64) (b i64)) i64
  (if (= b 0) a (gcd b (rem a b))))

(defun frame-count ((hex str) (stts node) (duration i64)) i64
  (if (< (length-of-box stts) 8) 0
    (let* ((p (start-of stts)) (rows (word hex (+ p 4) 4)))
      (if (or (= rows 0) (> rows 65536) (/= (+ 8 (* 8 rows)) (length-of-box stts))) 0
        (let* ((state (node "0"))
               (count
                 (fold (i 0 rows) (frames 0)
                   (let* ((q (+ p 8 (* 8 i))) (n (word hex q 4)) (delta (word hex (+ q 4) 4))
                          (total (integer (tag state))))
                     (if (or (< total 0) (= n 0) (> n 100000000)
                             (= delta 0) (> delta 100000000) (> (* n delta) (- duration total)))
                         (progn (set-tag! state "-1") 0)
                       (progn (set-tag! state (decimal (+ total (* n delta)))) (+ frames n)))))))
          (if (= (integer (tag state)) duration) count 0))))))

(defun probe ((hex str) (mdia node)) unit
  (let* ((mdhd (only hex mdia "6d646864")) ; mdhd
         (minf (only hex mdia "6d696e66")) ; minf
         (stbl (only hex minf "7374626c")) ; stbl
         (stsd (only hex stbl "73747364")) ; stsd
         (stts (only hex stbl "73747473")) ; stts
         (stsz (only hex stbl "7374737a"))) ; stsz
    (when (and (>= (length-of-box mdhd) 24) (>= (length-of-box stsd) 94)
               (>= (length-of-box stsz) 12))
      (let* ((p (start-of mdhd)) (entry (+ (start-of stsd) 8))
             (version (octet hex p)) (clock (+ p (if (= version 0) 12 20)))
             (entry-size (word hex entry 4)))
        (when (and (or (= version 0) (and (= version 1) (>= (length-of-box mdhd) 36)))
                   (= (word hex (+ (start-of stsd) 4) 4) 1)
                   (= (+ entry entry-size) (end-of stsd))
                   (tag-is hex (+ 4 entry) "61766331")) ; avc1
          (let* ((extension (range (+ entry 86) (end-of stsd)))
                 (avcc (only hex extension "61766343")) ; avcC
                 (width (word hex (+ entry 32) 2)) (height (word hex (+ entry 34) 2))
                 (scale (word hex clock 4))
                 (duration (word hex (+ clock 4) (if (= version 0) 4 8))))
            (when (and (>= (length-of-box avcc) 7) (> width 0) (> height 0)
                       (> scale 0) (<= scale 100000000) (> duration 0)
                       (<= duration 1000000000000))
              (let ((count (frame-count hex stts duration)))
                (when (and (> count 0) (<= count 100000000)
                           (= count (word hex (+ (start-of stsz) 8) 4)))
                  (let* ((num (* count scale)) (unit (gcd num duration)))
                    (print width) (print height)
                    (print (cat (decimal (/ num unit)) (cat "/" (decimal (/ duration unit)))))))))))))))

(let* ((hex (read-file "-"))
       (parts (children hex (range 0 (/ (bytes hex) 2)) "7472616b")) ; trak
       (video (node "")))
  (fold (i 0 (size parts)) (n 0)
    (let* ((mdia (only hex (at parts i) "6d646961")) ; mdia
           (hdlr (only hex mdia "68646c72"))) ; hdlr
      (when (and (>= (length-of-box hdlr) 12)
                 (tag-is hex (+ (start-of hdlr) 8) "76696465")) ; vide
        (push! video mdia))
      0))
  (when (= (size video) 1) (probe hex (at video 0))))
