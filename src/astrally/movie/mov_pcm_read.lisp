; Locate a whole mdat containing a single contiguous PCM s16le track.
; Other layouts are left to the existing decoder. The movie verifier
; checks decoded presentation timing independently of this byte lookup.

(defun is-audio ((hex str) (mdia node)) bool
  (let ((hdlr (only hex mdia "68646c72")))
    (and (>= (length-of-box hdlr) 12) (tag-is hex (+ (start-of hdlr) 8) "736f756e"))))

(defun expected-pcm ((hex str) (stsd node) (channels i64) (rate i64)) bool
  (and (>= (length-of-box stsd) 44)
       (let* ((p (start-of stsd)) (entry (+ p 8)))
         (and (= (word hex p 4) 0) (= (word hex (+ p 4) 4) 1)
              (= (word hex entry 4) (- (length-of-box stsd) 8))
              (tag-is hex (+ entry 4) "736f7774") ; sowt, PCM signed 16 little endian
              (= (word hex (+ entry 14) 2) 1) (= (word hex (+ entry 16) 2) 0)
              (= (word hex (+ entry 24) 2) channels) (= (word hex (+ entry 26) 2) 16)
              (= (word hex (+ entry 32) 4) (* rate 65536))))))

(defun media-count ((hex str) (mdhd node) (rate i64) (samples i64)) bool
  (and (= (length-of-box mdhd) 24)
       (let ((p (start-of mdhd)))
         (and (= (word hex p 4) 0) (= (word hex (+ p 12) 4) rate)
              (= (word hex (+ p 16) 4) samples)))))

(defun span ((hex str) (track node) (channels i64) (rate i64) (samples i64)) unit
  (let* ((mdhd (only hex track "6d646864")) (minf (only hex track "6d696e66"))
         (stbl (only hex minf "7374626c")) (stsd (only hex stbl "73747364"))
         (dinf (only hex minf "64696e66"))
         (stts (only hex stbl "73747473")) (stsc (only hex stbl "73747363"))
         (stsz (only hex stbl "7374737a")))
    (when (and (media-count hex mdhd rate samples) (local-dref hex dinf)
               (expected-pcm hex stsd channels rate)
               (= (count-rows hex stts 8) 1) (= (count-rows hex stsc 12) 1)
               (= (length-of-box stsz) 12)
               (let ((t (start-of stts)) (c (start-of stsc)) (s (start-of stsz)))
                 (and (= (word hex (+ t 8) 4) samples) (= (word hex (+ t 12) 4) 1)
                      (= (word hex (+ c 8) 4) 1) (= (word hex (+ c 12) 4) samples)
                      (= (word hex (+ c 16) 4) 1)
                      (= (word hex s 4) 0) (= (word hex (+ s 4) 4) (* channels 2))
                      (= (word hex (+ s 8) 4) samples))))
      (let* ((s32 (children hex stbl "7374636f")) (s64 (children hex stbl "636f3634"))
             (wide (= (size s64) 1)) (stride (if wide 8 4)))
        (when (= (+ (size s32) (size s64)) 1)
          (let ((offsets (at (if wide s64 s32) 0)))
            (when (= (count-rows hex offsets stride) 1)
              (let ((position (word hex (+ (start-of offsets) 8) stride)))
                (when (and (> position 0) (< position 1099511627776))
                  (print position) (print (+ position (* channels samples 2))))))))))))

(let* ((hex (read-file "-")) (chans (arg-int-or 0 0)) (rate (arg-int-or 1 0))
       (samples (arg-int-or 2 0)) (root (range 0 (/ (bytes hex) 2)))
       (parts (children hex root "7472616b")) (sound (node "")))
  (when (and (or (= chans 1) (= chans 2)) (<= 1 rate) (<= rate 65535)
             (<= 1 samples) (<= samples 4294967295))
    (fold (i 0 (size parts)) (n 0)
      (let ((track (only hex (at parts i) "6d646961")))
        (when (is-audio hex track) (push! sound track))
        0))
    (when (= (size sound) 1) (span hex (at sound 0) chans rate samples))))
