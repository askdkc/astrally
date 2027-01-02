; The same lane selection is used for byte and 16-bit PNGs.
(export void decode8 ((usize n) (i32 channels) (in_u8 src) (in32 rgb)
                     (in32 alpha) (out32 out))
  (for i 0 n
    (for c 0 3
      (var i64 lane 0)
      (lispect_call_source_lane c (addr lane))
      (set (at out (+ (* 4 i) c)) (at rgb (at src lane))))
    (set (at out (+ (* 4 i) 3)) (at alpha (select (eq channels 4) (at src 3) 255)))
    (set src (+ src channels))))

(export void decode16 ((usize n) (i32 channels) (in_u16 src) (in32 rgb)
                      (in32 alpha) (out32 out))
  (for i 0 n
    (for c 0 3
      (var i64 lane 0)
      (lispect_call_source_lane c (addr lane))
      (set (at out (+ (* 4 i) c)) (at rgb (at src lane))))
    (set (at out (+ (* 4 i) 3)) (at alpha (select (eq channels 4) (at src 3) 65535)))
    (set src (+ src channels))))

(export void blend_layers ((usize n) (in32 a) (in32 b) (f32 weight) (f32 rest)
                           (i32 over) (out32 out))
  (for i 0 n
    (var i64 row (* 4 i))
    (var i64 alpha_lane (+ row 3))
    (var f32 wb (* (at b alpha_lane) weight))
    (var f32 wa (* (at a alpha_lane) (select over (- 1.0f wb) rest)))
    (var f32 alpha (+ wa wb))
    (var u32 bits 0)
    (var i64 limited 0)
    (memcpy (addr bits) (addr alpha) 4)
    (lispect_call_denominator bits (addr limited))
    (set bits (cast u32 limited))
    (var f32 denominator 0.0f)
    (memcpy (addr denominator) (addr bits) 4)
    (for c row alpha_lane
      (set (at out c) (/ (+ (* (at a c) wa) (* (at b c) wb)) denominator)))
    (set (at out alpha_lane) alpha)))

; The host multiplies complex coordinates with NumPy's rounding behavior.
(export void layer_write ((usize n) (i32 width) (in_i64 pixels) (u32 id) (f32 z)
                          (out_u32 ids) (out32 depth) (out32 motion) (out_u8 invalid)
                          (out64 here))
  (for k 0 n
    (var i32 i (cast i32 (at pixels k)))
    (set (at ids i) id)
    (set (at depth i) z)
    (set (at invalid i) 1)
    (set (at motion (* 2 i)) 0)
    (set (at motion (+ (* 2 i) 1)) 0)
    (when here
      (set (at here (* 2 k)) (+ (rem i width) 0.5))
      (set (at here (+ (* 2 k) 1)) (+ (/ i width) 0.5)))))

(export void layer_history ((usize n) (i32 w) (i32 h) (in_i64 pixels) (u32 id)
                            (in64 here) (in64 previous) (in_u32 last) (out32 motion)
                            (out_u8 invalid))
  (for k 0 n
    (var i32 i (cast i32 (at pixels k)))
    (var f64 x (at previous (* 2 k)))
    (var f64 y (at previous (+ (* 2 k) 1)))
    (set (at motion (* 2 i)) (- x (at here (* 2 k))))
    (set (at motion (+ (* 2 i) 1)) (- y (at here (+ (* 2 k) 1))))
    (var i64 index 0)
    (lispect_call_history_index (select (and (ge x 0) (lt x w)) (cast i32 x) -1)
                                (select (and (ge y 0) (lt y h)) (cast i32 y) -1) w h (addr index))
    (set (at invalid i) (or (lt index 0) (ne (at last index) id)))))

; Reject out-of-range half words before indexing either display table.
(export i32 pack_sdr ((usize n) (in_u16 src) (in_u16 rgb) (in_u16 alpha)
                     (i32 retain_alpha) (out_u16 dst))
  (for i 0 (* 4 n)
    (var i32 c (logand i 3))
    (var i64 index 0)
    (when (or (lispect_call_sdr_index (at src i) (addr index)) (lt index 0)) (return 1))
    (when (and (eq c 3) (not retain_alpha) (ne index 15360)) (return 2))
    (set (at dst i) (at (select (eq c 3) alpha rgb) index)))
  (return 0))

(export i32 display_bytes ((usize n) (in_u16 codes) (out_u8 out))
  (for i 0 n
    (var i64 code 0)
    (when (lispect_call_display_byte (at codes i) (addr code)) (return 1))
    (set (at out i) (cast u8 code)))
  (return 0))

(export i32 pack_rgb8 ((usize n) (in_u16 src) (in_u8 table) (out_u8 dst))
  (for-by i 0 (* 4 n) 4
    (when (ne (at src (+ i 3)) 15360) (return 2))
    (for c i (+ i 3)
      (var i64 index 0)
      (when (or (lispect_call_sdr_index (at src c) (addr index)) (lt index 0)) (return 1))
      (set (at dst c) (at table index)))
    (set (at dst (+ i 3)) 255))
  (return 0))
