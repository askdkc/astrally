; Preserve authored tap order and the planar 1024-sample working set.
(export i32 score_mix ((i32 n) (i32 count) (in64 dry) (in64 reflected)
                       (index lags) (in64 gains) (out64 out))
  (when (or (lt n 1) (gt n 288000) (lt count 3) (gt count 35)) (return 1))
  (for channel 0 2
    (var i64 first_tap (* channel count))
    (for-by base 0 n 1024
      (array f64 block 1024)
      (var i64 stop (select (lt (+ base 1024) n) (+ base 1024) n))
      (for j base stop
        (set (at block (- j base)) (* (at dry j) (at gains first_tap))))
      (for i 1 count
        (var i64 tap (+ first_tap i))
        (var i32 delay (at lags tap))
        (var i64 start 0)
        (when (or (lt delay 0) (lispect_call_echo_start base stop delay (addr start)))
          (return 1))
        (var in64 source (select (eq i 1) reflected dry))
        (for j start stop
          (var i64 index (- j base))
          (set (at block index) (+ (at block index) (* (at gains tap) (at source (- j delay)))))))
      (for j base stop
        (set (at out (+ (* 2 j) channel)) (at block (- j base))))))
  (return 0))
