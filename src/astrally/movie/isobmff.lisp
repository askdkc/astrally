; Bounded atom reads shared by the H3 probe and the MOV muxer.
; All offsets are byte positions in the host's hexadecimal metadata buffer.

(defun nibble ((hex str) (i i64)) i64
  (let ((c (byte-at hex i)))
    (if (<= c 57) (- c 48) (- c 87))))

(defun octet ((hex str) (i i64)) i64
  (+ (* 16 (nibble hex (* 2 i))) (nibble hex (+ 1 (* 2 i)))))

(defun word ((hex str) (start i64) (width i64)) i64
  (fold (i start (+ start width)) (value 0) (+ (* value 256) (octet hex i))))

(defun tag-is ((hex str) (start i64) (tag str)) bool
  (= (slice hex (* 2 start) (* 2 (+ start 4))) tag))

; A range contains a payload offset and its exclusive end.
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

(defun count-rows ((hex str) (box node) (stride i64)) i64
  (if (< (length-of-box box) 8) 0
    (let ((p (start-of box)))
      (let ((n (word hex (+ p 4) 4)))
        (if (and (= (word hex p 4) 0) (<= n 2000000)
                 (= (+ 8 (* n stride)) (length-of-box box)))
            n 0)))))

(defun local-dref ((hex str) (dinf node)) bool
  (let ((dref (only hex dinf "64726566")))
    (and (= (length-of-box dref) 20)
         (= (slice hex (* 2 (start-of dref)) (* 2 (end-of dref)))
            "00000000000000010000000c75726c2000000001"))))
