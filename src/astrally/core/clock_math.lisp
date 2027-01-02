; Exact integer clock arithmetic for the native buffer ABI.
; Denominators are positive and the host checks widened products before entry.
(export i64 floor_ratio ((i64 numerator) (i64 denominator))
  (return (- (/ numerator denominator) (lt (rem numerator denominator) 0))))

(export i64 ceil_ratio ((i64 numerator) (i64 denominator))
  (return (+ (/ numerator denominator) (gt (rem numerator denominator) 0))))

(export i64 round_ratio ((i64 numerator) (i64 denominator))
  (var i64 whole (/ numerator denominator))
  (var i64 remainder (rem numerator denominator))
  (var i64 distance (select (lt remainder 0) (- remainder) remainder))
  (var i64 complement (- denominator distance))
  (when (or (gt distance complement) (and (eq distance complement) (logand whole 1)))
    (set whole (+ whole (select (lt remainder 0) -1 1))))
  (return whole))

; From the first frame, sum successive speeds with a constant second difference.
(export i64 retime_frame ((i64 first) (i64 frame) (i64 speed) (i64 ramp) (i64 denominator))
  (var i64 position (* frame (+ speed (* (- frame 1) ramp))))
  (return (+ first (floor_ratio position denominator))))

; Sorted half-open review windows. Account for every gap in author coordinates.
(export void union_windows ((i64 n) (i64 start) (i64 end) (in_i64 windows)
                            (out_i64 merged) (out_i64 gaps) (out_i64 summary))
  (var i64 cursor start)
  (var i64 spans 0)
  (var i64 missing 0)
  (for i 0 n
    (var i64 first (at windows (* 2 i)))
    (var i64 stop (at windows (+ (* 2 i) 1)))
    (var i64 after (select (gt stop cursor) stop cursor))
    (when (gt first cursor)
      (set (at gaps (* missing 2)) cursor)
      (set (at gaps (+ (* missing 2) 1)) first)
      (set missing (+ missing 1)))
    (when (and spans (le first cursor)) (set (at merged (- (* 2 spans) 1)) after))
    (when (or (not spans) (gt first cursor))
      (set (at merged (* spans 2)) first)
      (set (at merged (+ (* spans 2) 1)) stop)
      (set spans (+ spans 1)))
    (set cursor after))
  (when (lt cursor end)
    (set (at gaps (* missing 2)) cursor)
    (set (at gaps (+ (* missing 2) 1)) end)
    (set missing (+ missing 1)))
  (var i64 covered 0)
  (for i 0 spans
    (set covered (+ covered (- (at merged (+ (* 2 i) 1)) (at merged (* 2 i))))))
  (set (at summary 0) spans)
  (set (at summary 1) missing)
  (set (at summary 2) covered))
