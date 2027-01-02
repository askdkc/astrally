; Palette row zero is transparent. Keep semantic ownership separate from ink.
(export i32 paint_rgba ((usize n) (in_u16 ids) (in_u16 owners) (in_u8 ink)
                        (in_u8 palette) (in_u8 shade) (out_u8 rgba))
  (for i 0 n
    (var u16 id (at ids i))
    (var u16 owner (at owners i))
    (var usize offset (* 4 i))
    (var in_u8 base (select (and shade (at shade (+ offset 3)))
                             (+ shade offset) (+ palette (* id 6))))
    (var u8 alpha (at ink i))
    (set (at rgba (+ offset 3)) (select id 255 (select owner alpha 0)))
    (for c 0 3
      (var i64 value (at base c))
      (when (and owner alpha)
        (var u8 line (at palette (+ (* owner 6) 3 c)))
        (when (and id (lispect_call_paint_code value line alpha (addr value))) (return 1))
        (when (not id) (set value line)))
      (set (at rgba (+ offset c)) (cast u8 value))))
  (return 0))

; Each region stores area, stable interior, changed interior and peak error.
(export i32 paint_stats ((usize n) (in_u16 ids) (in_u8 line) (in_u8 rgb) (in_u16 old)
                         (in_u8 previous_line) (in_u8 prior) (out_u64 rows))
  (for i 0 n
    (var u16 id (at ids i))
    (var out_u64 row (+ rows (* 4 id)))
    (set (at row 0) (+ (at row 0) 1))
    (when (or (not old) (eq id 0)) (continue))
    (var usize pixel (* 4 i))
    (var i64 delta 0)
    (when (lispect_call_interior_change id (at old i) (at line i) (at previous_line i)
            (- (at rgb pixel) (at prior pixel)) (- (at rgb (+ pixel 1)) (at prior (+ pixel 1)))
            (- (at rgb (+ pixel 2)) (at prior (+ pixel 2))) (addr delta))
      (return 1))
    (when (lt delta 0) (continue))
    (set (at row 1) (+ (at row 1) 1))
    (set (at row 2) (+ (at row 2) (ne delta 0)))
    (when (gt (cast u64 delta) (at row 3)) (set (at row 3) (cast u64 delta))))
  (return 0))

; Boyer-Moore candidates are followed by an exact count including zero votes.
; Each caller-owned row is balance, matches, total as three native u32 words.
(export i32 paint_majorities ((usize n) (usize groups) (index labels) (in_u16 prior)
                              (out_u32 rows) (out_u16 out))
  (when (gt n 4294967295) (return 1))
  (for i 0 n
    (var u32 group (cast u32 (at labels i)))
    (when (ge group groups) (return 1))
    (when (eq group 0) (continue))
    (var out_u32 row (+ rows (* (cast usize group) 3)))
    (when (eq (at row 0) 0) (set (at out group) (at prior i)))
    (var i64 balance 0)
    (when (lispect_call_vote_balance (at row 0) (eq (at out group) (at prior i)) (addr balance))
      (return 1))
    (set (at row 0) (cast u32 balance))
    (set (at row 2) (+ (at row 2) 1)))
  (for i 0 n
    (var i32 group (at labels i))
    (when group
      (var usize matches (+ (* (cast usize group) 3) 1))
      (set (at rows matches) (+ (at rows matches) (eq (at out group) (at prior i))))))
  (for group 1 groups
    (var usize row (* group 3))
    (var i64 id 0)
    (when (lispect_call_majority_id (at out group) (at rows (+ row 1)) (at rows (+ row 2)) (addr id))
      (return 1))
    (set (at out group) (cast u16 id)))
  (return 0))
