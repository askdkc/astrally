; Keep the four byte counters independent by summing at most 255 pixels at once.
(fn i32 scan_range ((usize n) (in_u8 rgba) (out_u64 out))
  (while n
    (var usize batch (select (gt n 255) 255 n))
    (var u32 packed 0)
    (for i 0 batch
      (var i64 flags 0)
      (when (lispect_call_endpoints (at rgba 0) (at rgba 1) (at rgba 2) (at rgba 3) (addr flags))
        (return 1))
      (set packed (+ packed (cast u32 flags)))
      (set rgba (+ rgba 4)))
    (for lane 0 4
      (set (at out lane) (+ (at out lane) (logand (shr packed (* 8 lane)) 255))))
    (set n (- n batch)))
  (return 0))
