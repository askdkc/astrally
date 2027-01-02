(export i32 apply_repair ((usize n) (in_u8 a) (in_u8 b) (in_u8 mask)
                         (in_u8 guard) (out_u8 out))
  (for i 0 n
    (for c 0 3
      (var usize k (+ (* i 3) c))
      (var i64 value 0)
      (when (lispect_call_repair_code (at a k) (at b k) (at mask i) (at guard i) (addr value))
        (return 1))
      (set (at out k) (cast u8 value))))
  (return 0))

(export i32 ink_mask ((usize n) (in_u8 sketch) (in_u8 alpha) (out_u8 out))
  (for i 0 n
    (var i64 value 0)
    (when (lispect_call_ink_code (at sketch i) (at alpha i) (addr value)) (return 1))
    (set (at out i) (cast u8 value)))
  (return 0))

; The first and last three pixels use truncated, renormalized filters.
(fn i32 first_tap ((usize position))
  (return (select (lt position 3) (- 5 (* 2 (cast i32 position))) 0)))

(fn i32 last_tap ((usize remaining))
  (return (select (le remaining 3) (+ 5 (* 2 (cast i32 remaining))) 12)))

(fn i32 horizontal_row ((usize w) (usize y) (in_u8 input) (out_u8 output) (index weights))
  (var in_u8 src (+ input (* y 6 w)))
  (var out_u8 dst (+ output (* y 3 w)))
  (for x 0 w
    (var index taps (+ weights (* x 12)))
    (array i32 acc 3 0)
    (for j (first_tap x) (last_tap (- w x))
      (var in_u8 pixel (+ src (* 3 (- (+ (* 2 x) j) 5))))
      (for c 0 3
        (set (at acc c) (+ (at acc c) (* (at pixel c) (at taps j))))))
    (for c 0 3
      (var i64 value 0)
      (when (lispect_call_filter_byte (at acc c) (addr value)) (return 1))
      (set (at dst (+ (* 3 x) c)) (cast u8 value))))
  (return 0))

(fn i32 vertical_row ((usize w) (usize h) (usize y) (in_u8 src) (out_u8 dst) (index weights))
  (var usize stride (* 3 w))
  (var index taps (+ weights (* y 12)))
  (var i32 lo (first_tap y))
  (var i32 hi (last_tap (- h y)))
  (for x 0 stride
    (var i32 sum 0)
    (for j lo hi
      (var usize index (+ (* (- (+ (* 2 y) j) 5) stride) x))
      (set sum (+ sum (* (at src index) (at taps j)))))
    (var i64 value 0)
    (when (lispect_call_filter_byte sum (addr value)) (return 1))
    (set (at dst (+ (* y stride) x)) (cast u8 value)))
  (return 0))
