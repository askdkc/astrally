; Lossless MOV muxing for one unfragmented AVC stream and one s16le PCM
; stream. stdin carries source moov metadata. The caller copies media
; bytes between the three output blocks without decoding or re-encoding.

(defun three ((a str) (b str) (c str)) str (cat a (cat b c)))

(defun be ((value i64) (width i64)) str
  (let ((digits "0123456789abcdef"))
    (fold (i 0 width) (out "")
      (let* ((v (logand (shr value (* 8 (- width (+ i 1)))) 255))
             (upper (shr v 4)) (lower (logand v 15)))
        (three out (slice digits upper (+ upper 1)) (slice digits lower (+ lower 1)))))))

(defun u32 ((value i64)) str (be value 4))
(defun u16 ((value i64)) str (be value 2))
(defun clip ((hex str) (start i64) (end i64)) str (slice hex (* 2 start) (* 2 end)))

(defun atom ((kind str) (payload str)) str
  (three (u32 (+ 8 (/ (bytes payload) 2))) kind payload))

(defun complete ((hex str) (box node)) str
  (clip hex (- (start-of box) 8) (end-of box)))

(defun clear-dates ((hex str) (box node) (kind str)) str
  (let* ((p (start-of box)) (wide (= (octet hex p) 1))
         (dates (if wide "00000000000000000000000000000000" "0000000000000000")))
    (atom kind (three (clip hex p (+ p 4)) dates
                      (clip hex (+ p (if wide 20 12)) (end-of box))))))

(defun replace-box ((hex str) (parent node) (old node) (replacement str)) str
  (three (clip hex (start-of parent) (- (start-of old) 8))
         replacement (clip hex (end-of old) (end-of parent))))

(defun mdat ((payload i64)) str
  (if (<= payload 4294967287)
      (cat (u32 (+ payload 8)) "6d646174")
    (cat "000000016d646174" (be (+ payload 16) 8))))

(defun sample-bytes ((hex str) (sizes i64) (fixed i64) (from i64) (n i64)) i64
  (if (> fixed 0) (* fixed n)
    (fold (i from (+ from n)) (total 0)
      (let ((size (word hex (+ sizes (* i 4)) 4)))
        (if (or (= size 0) (< total 0)) -1 (+ total size))))))

(defun valid-groups ((hex str) (table i64) (n i64) (chunks i64)) bool
  (= n (fold (i 0 n) (valid 0)
    (let* ((p (+ table (* i 12))) (first (word hex p 4)))
      (if (and (= valid i)
               (if (= i 0) (= first 1) (> first (word hex (- p 12) 4)))
               (<= first chunks) (> (word hex (+ p 4) 4) 0)
               (= (word hex (+ p 8) 4) 1))
          (+ valid 1) valid)))))

(defun track-offsets ((hex str) (stbl node) (low i64) (high i64) (new i64)) node
  (let* ((stsz (only hex stbl "7374737a")) (stsc (only hex stbl "73747363"))
         (s32 (children hex stbl "7374636f")) (s64 (children hex stbl "636f3634"))
         (groups (count-rows hex stsc 12)) (out (node "")))
    (when (and (>= (length-of-box stsz) 12) (> groups 0)
               (= (+ (size s32) (size s64)) 1))
      (let* ((wide (= (size s64) 1)) (offsets (at (if wide s64 s32) 0))
             (stride (if wide 8 4)) (chunks (count-rows hex offsets stride))
             (p (start-of stsz)) (sizes (+ p 12))
             (fixed (word hex (+ p 4) 4)) (count (word hex (+ p 8) 4))
             (table (+ (start-of stsc) 8)))
        (when (and (> chunks 0) (> count 0) (<= count 2000000) (= (word hex p 4) 0)
                   (= (length-of-box stsz) (+ 12 (if (> fixed 0) 0 (* count 4))))
                   (valid-groups hex table groups chunks))
          (let* ((group (node "0")) (position (node (decimal low))) (rows (node ""))
                 (wide-out (> (+ new (- high low)) 4294967295))
                 (used (fold (i 0 chunks) (samples 0)
                   (if (< samples 0) -1
                     (let ((g (integer (tag group))))
                       (when (and (< (+ g 1) groups)
                                  (= (+ i 1) (word hex (+ table (* (+ g 1) 12)) 4)))
                         (set-tag! group (decimal (+ g 1))))
                       (let* ((n (word hex (+ table (* (integer (tag group)) 12) 4) 4))
                              (offset (word hex (+ (start-of offsets) 8 (* i stride)) stride))
                              (limit (if (<= n (- count samples))
                                         (sample-bytes hex sizes fixed samples n) -1)))
                         (if (and (= offset (integer (tag position))) (> limit 0)
                                  (<= limit (- high offset)))
                             (progn
                               (set-tag! position (decimal (+ offset limit)))
                               (push! rows (node (be (+ new (- offset low)) (if wide-out 8 4))))
                               (+ samples n))
                           -1)))))))
            (when (and (= used count) (= (integer (tag position)) high))
              (push! out offsets)
              (set-tag! out (atom (if wide-out "636f3634" "7374636f")
                                  (three "00000000" (u32 chunks) (join rows "")))))))))
    out))

(defun video-track ((hex str) (trak node) (low i64) (high i64) (new i64)) str
  (let* ((tkhd (only hex trak "746b6864")) (edits (children hex trak "65647473"))
         (mdia (only hex trak "6d646961")) (mdhd (only hex mdia "6d646864"))
         (hdlr (only hex mdia "68646c72")) (minf (only hex mdia "6d696e66"))
         (stbl (only hex minf "7374626c")) (stsd (only hex stbl "73747364"))
         (dinf (only hex minf "64696e66")))
    (if (and (= (length-of-box tkhd) 84) (= (octet hex (start-of tkhd)) 0)
             (<= (size edits) 1)
             (or (and (= (length-of-box mdhd) 24) (= (octet hex (start-of mdhd)) 0))
                 (and (= (length-of-box mdhd) 36) (= (octet hex (start-of mdhd)) 1)))
             (>= (length-of-box hdlr) 24) (tag-is hex (+ (start-of hdlr) 8) "76696465")
             (local-dref hex dinf) (>= (length-of-box stsd) 94)
             (= (word hex (+ (start-of stsd) 4) 4) 1)
             (= (word hex (+ (start-of stsd) 8) 4) (- (length-of-box stsd) 8))
             (tag-is hex (+ (start-of stsd) 12) "61766331")
             (= (word hex (+ (start-of stsd) 22) 2) 1))
        (let ((offsets (track-offsets hex stbl low high new)))
          (if (= (size offsets) 1)
              (let* ((samples (atom "7374626c" (replace-box hex stbl (at offsets 0) (tag offsets))))
                     (media-info (atom "6d696e66" (replace-box hex minf stbl samples)))
                     (handler (atom "68646c72"
                       "000000006d686c72766964650000000000000000000000000c566964656f48616e646c6572"))
                     (media (atom "6d646961" (three (clear-dates hex mdhd "6d646864") handler media-info))))
                (atom "7472616b" (three (clear-dates hex tkhd "746b6864")
                  (if (= (size edits) 1) (complete hex (at edits 0)) "") media)))
            ""))
      "")))

(defun pcm-table ((channels i64) (rate i64) (samples i64) (start i64)) str
  (let* ((desc (three "00000000000000010000000000000000" (u16 channels)
                     (cat "001000000000" (u32 (* rate 65536)))))
         (stsd (atom "73747364" (cat "0000000000000001" (atom "736f7774" desc))))
         (stts (atom "73747473" (three "0000000000000001" (u32 samples) "00000001")))
         (stsc (atom "73747363" (three "000000000000000100000001" (u32 samples) "00000001")))
         (stsz (atom "7374737a" (three "00000000" (u32 (* channels 2)) (u32 samples))))
         (wide (> start 4294967295))
         (stco (atom (if wide "636f3634" "7374636f")
                     (cat "0000000000000001" (be start (if wide 8 4))))))
    (atom "7374626c" (cat stsd (cat stts (three stsc stsz stco))))))

(defun pcm-track ((id i64) (channels i64) (rate i64) (samples i64)
                  (start i64) (duration i64)) str
  (let* ((matrix "000100000000000000000000000000000001000000000000000000000000000040000000")
         (tkhd (atom "746b6864" (cat (three "000000030000000000000000" (u32 id) "00000000")
                  (cat (u32 duration) (three "00000000000000000000000001000000" matrix "0000000000000000")))))
         (mdhd (atom "6d646864" (cat "000000000000000000000000"
                  (three (u32 rate) (u32 samples) "55c40000"))))
         (hdlr (atom "68646c72" "000000006d686c72736f756e0000000000000000000000000c536f756e6448616e646c6572"))
         (smhd (atom "736d6864" "0000000000000000"))
         (dinf (atom "64696e66" (atom "64726566" "00000000000000010000000c75726c2000000001")))
         (minf (atom "6d696e66" (three smhd dinf (pcm-table channels rate samples start)))))
    (atom "7472616b" (cat tkhd (atom "6d646961" (three mdhd hdlr minf))))))

(defun mux ((hex str) (low i64) (high i64) (channels i64) (rate i64) (samples i64)) unit
  (let* ((root (range 0 (/ (bytes hex) 2))) (mvhd (only hex root "6d766864"))
         (trak (only hex root "7472616b")) (tkhd (only hex trak "746b6864")))
    (when (and (= (length-of-box mvhd) 100) (= (word hex (start-of mvhd) 4) 0)
               (= (length-of-box tkhd) 84) (<= 0 low) (< low high) (< high 1099511627776)
               (or (= channels 1) (= channels 2)) (<= 1 rate) (<= rate 65535)
               (<= 1 samples) (<= samples 4294967295)
               (= (size (children hex root "6d766578")) 0))
      (let* ((p (start-of mvhd)) (id (word hex (+ (start-of tkhd) 12) 4))
             (scale (word hex (+ p 12) 4)))
        (when (and (> id 0) (<= id 4294967293) (> scale 0) (<= scale 1000000))
          (let* ((ftyp "0000001466747970717420200000020071742020")
                 (video-size (- high low)) (video-head (cat ftyp (mdat video-size)))
                 (video-start (/ (bytes video-head) 2))
                 (audio-head (mdat (* channels samples 2)))
                 (audio-start (+ video-start video-size (/ (bytes audio-head) 2)))
                 (duration (/ (- (+ (* samples scale) rate) 1) rate))
                 (film (video-track hex trak low high video-start)))
            (when (and (/= film "") (<= duration 4294967295))
              (let* ((old (word hex (+ p 16) 4))
                     (header (atom "6d766864" (three (cat "000000000000000000000000" (u32 scale))
                                (u32 (if (> old duration) old duration))
                                (cat (clip hex (+ p 20) (+ p 96)) (u32 (+ id 2))))))
                     (sound (pcm-track (+ id 1) channels rate samples audio-start duration)))
                (print video-head)
                (print audio-head)
                (print (atom "6d6f6f76" (three header film sound)))))))))))

(mux (read-file "-") (arg-int-or 0 -1) (arg-int-or 1 -1) (arg-int-or 2 0)
     (arg-int-or 3 0) (arg-int-or 4 0))
