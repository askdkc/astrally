; A tile stores n pixels per layer. Preserve stable equal-depth order.
(export i32 pixel_tile ((usize n) (i32 count) (i32 selection) (in_u8 rgba)
                        (in_u32 depth_bits) (index owners) (in_i64 linear)
                        (out_i64 light) (out_u8 front) (out_u8 order))
  (when (or (lt count 1) (gt count 255)) (return 1))
  (array i64 keys 255)
  (for i 0 n
    (var i32 hits 0)
    (for j 0 count
      (var usize pixel (+ (* n j) i))
      (var i64 key 0)
      (when (lispect_call_sample_key (at depth_bits pixel) (+ j 1) (at owners j)
                                     (at rgba (+ (* 4 pixel) 3)) selection (addr key))
        (return 1))
      (when (eq key 0) (continue))
      (var i32 slot hits)
      (set hits (+ hits 1))
      (while (and (gt slot 0) (gt (at keys (- slot 1)) key))
        (set (at keys slot) (at keys (- slot 1)))
        (set slot (- slot 1)))
      (set (at keys slot) key))
    (set (at front i) (select hits (cast u8 (at keys 0)) 0))
    (when order
      (for j 0 hits
        (set (at order (+ (* i count) j)) (cast u8 (at keys j)))))
    (var i64 room 1073741824)
    (for j 0 hits
      (when (eq room 0) (break))
      (var in_u8 color (+ rgba (* 4 (+ (* n (- (cast u8 (at keys j)) 1)) i))))
      (var i64 weight 0)
      (when (or (lispect_call_coverage room (at color 3) (addr weight))
                (lt weight 0) (gt weight room))
        (return 1))
      (for lane 0 3
        (var usize index (+ (* 4 i) lane))
        (when (lispect_call_add_light (at light index) weight (at linear (at color lane))
                                     (addr (at light index)))
          (return 1)))
      (set room (- room weight)))
    (set (at light (+ (* 4 i) 3)) (- 1073741824 room)))
  (return 0))

; The first plane preserves invisible RGB for byte-exact round trips.
(export i32 visible_plane ((usize n) (i32 layer) (in_u8 src) (out_u8 ids) (out_u8 dst))
  (for i 0 n
    (var usize offset (* 4 i))
    (var i64 owner 0)
    (when (or (lispect_call_visible_owner (at ids i) layer (at src (+ offset 3)) (addr owner))
              (lt owner 0))
      (return 1))
    (set (at ids i) (cast u8 owner))
    (when (or (eq layer 1) (eq owner layer))
      (memcpy (+ dst offset) (+ src offset) 4)))
  (return 0))
