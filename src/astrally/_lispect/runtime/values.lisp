(defun equal_text ((a i64) (b i64)) bool (= (sys_strcmp a b) 0))
(defun prefix ((a i64) (b i64)) bool (= (sys_strncmp a b (sys_strlen b)) 0))
(defun concat ((a i64) (b i64)) i64
  (let* ((n (sys_strlen a)) (m (sys_strlen b)) (p (storage (+ 1 (+ n m)))))
    (sys_memcpy p a n) (sys_memcpy (+ p n) b m) p))
(defun string_out ((d i64) (p i64) (n i64)) i64
  (let* ((o (allocate (+ n 1)))) (sys_memcpy (+ o 96) p n) (ref_out d o)))
(defun p_bytes ((d i64) (s i64)) i64 (number_out d (length_of s)))
(defun p_byte ((d i64) (s i64) (i i64)) i64
  (when (or (< (ld i) 0) (>= (ld i) (length_of s))) (die (addr "byte index out of range")))
  (number_out d (ld8 (+ (text s) (ld i)))))
(defun p_slice ((d i64) (s i64) (a i64) (b i64)) i64
  (when (or (< (ld a) 0) (< (ld b) (ld a)) (> (ld b) (length_of s))) (die (addr "invalid slice")))
  (string_out d (+ (text s) (ld a)) (- (ld b) (ld a))))
(defun p_cat ((d i64) (a i64) (b i64)) i64
  (let* ((n (length_of a)) (m (length_of b)) (o (allocate (+ 1 (+ n m)))) (p (+ o 96)))
    (sys_memcpy p (text a) n) (sys_memcpy (+ p n) (text b) m) (ref_out d o)))
; Only the checked fold lowering calls this service. Copy the shared seed
; on the first trip. Subsequently only the accumulator owns this buffer.
; Never realloc an object linked into the heap or its traced root slots.
(defun p_append ((d i64) (a i64) (b i64) (i i64) (lo i64)) i64
  (let* ((n (length_of a)) (m (length_of b)) (limit 9223372036854775710))
    (when (> m (- limit n)) (die (addr "string too large")))
    (let* ((len (+ n m)) (old (obj a))
           (reuse (and (/= (ld i) (ld lo)) (/= old 0) (<= len (- (field old 24) 97))))
           (cap (cond ((< len 64) 64) ((> len (shr limit 1)) len) (else (* len 2))))
           (o (if reuse old (allocate (+ cap 1)))) (p (+ o 96)))
      (unless reuse (sys_memcpy p (text a) n))
      (sys_memcpy (+ p n) (text b) m) (st8 (+ p len) 0)
      (st (+ o 48) len) (st (+ o 88) 0) (ref_out d o))))
; The encoder supplies 256 immutable descriptors indexed by unsigned
; bytes. Each input contributes at most 255 bytes. Size before allocating
; so even a dense substitution needs only one managed output object.
(defun p_mapbytes ((d i64) (src i64) (table i64)) i64
  (let* ((n (length_of src)) (p (text src)))
    (when (> n 36170086419038336) (die (addr "string too large")))
    (let* ((len (mapped_size p n table)) (o (allocate (+ len 1))))
      (when (/= (mapped_copy p n table (+ o 96) len) 0)
        (die (addr "inconsistent byte substitution length")))
      (ref_out d o))))
(defun label_at ((a i64) (i i64)) i64 (+ (node_access (child a i) false) 56))
(defun p_join ((d i64) (a i64) (sep i64)) i64
  (let* ((k (length_of sep)) (n (field (node_access a false) 32))
         (total (fold (i 0 n) (sum 0)
                  (let* ((len (length_of (label_at a i))))
                    (when (> sum (- (- 9223372036854775710 len) k)) (die (addr "string too large")))
                    (+ (+ sum len) (if (= i 0) 0 k)))))
         (o (allocate (+ total 1))))
    (fold (i 0 n) (p (+ o 96))
      (let* ((v (label_at a i)) (len (length_of v)) (t (if (= i 0) p (+ p k))))
        (when (> i 0) (sys_memcpy p (text sep) k))
        (sys_memcpy t (text v) len) (+ t len)))
    (ref_out d o)))
(defun p_lower ((d i64) (s i64)) i64
  (let* ((n (length_of s)) (o (allocate (+ n 1))) (p (text s)))
    (fold (i 0 n) (k 0)
      (let* ((b (ld8 (+ p i))))
        (st8 (+ (+ o 96) i) (if (and (>= b 65) (<= b 90)) (+ 32 b) b)) 0))
    (ref_out d o)))
(defun p_streq ((d i64) (a i64) (b i64)) i64 (boolean_out d (equal_text (text a) (text b))))
; Keep the magnitude negative so INT64_MIN fits throughout.
(defun digits ((p i64) (n i64)) i64
  (if (> n -10) (progn (st8 p (- 48 n)) (+ p 1))
    (let* ((q (if (<= n -100) (digits p (/ n 100)) p))
           (last (rem n 100)))
      (st8 q (- 48 (/ last 10)))
      (st8 (+ q 1) (- 48 (rem last 10))) (+ q 2))))
(defun format_int ((p i64) (n i64)) i64
  (when (< n 0) (st8 p 45))
  (let* ((end (if (< n 0) (digits (+ p 1) n) (digits p (- 0 n)))))
    (st8 end 0) (- end p)))
(defun decimal_out ((d i64) (n i64)) i64
  ; The immutable string payload is canonical. Keep the original
  ; integer in the unused numeric word of its header label (not a root).
  (let* ((o (allocate 24)))
    (st (+ o 48) (format_int (+ o 96) n))
    (st (+ o 56) n) (st (+ o 88) 1) (ref_out d o)))
(defun p_decimal ((d i64) (v i64)) i64 (decimal_out d (ld v)))
(defun digit ((b i64)) bool (and (>= b 48) (<= b 57)))
; A single-threaded parse keeps its end pointer and result in slots 128/136.
(defun parse_int ((s i64)) bool
  (let* ((b (ld8 s)) (p (if (or (= b 45) (= b 43)) (+ s 1) s)))
    (if (not (digit (ld8 p))) false
      (let* ((err (sys___error)))
        (st32 err 0) (save 136 (sys_strtoll s (+ (state) 128) 10))
        (and (= (ld32 err) 0) (= (ld8 (global 128)) 0))))))
(defun integer_out ((d i64) (p i64)) i64
  (unless (parse_int p) (die (addr "expected i64"))) (number_out d (global 136)))
(defun decimal_cached ((o i64)) bool
  (and (/= o 0) (= (field o 88) 1)))
(defun p_numeric ((d i64) (v i64)) i64
  (boolean_out d (or (decimal_cached (obj v)) (parse_int (text v)))))
(defun p_integer ((d i64) (v i64)) i64
  (let* ((o (obj v)))
    (if (decimal_cached o) (number_out d (field o 56)) (integer_out d (text v)))))
(defun p_div ((d i64) (a i64) (b i64)) i64
  (when (= (ld b) 0) (die (addr "division by zero"))) (number_out d (/ (ld a) (ld b))))
(defun p_rem ((d i64) (a i64) (b i64)) i64
  (when (= (ld b) 0) (die (addr "remainder by zero"))) (number_out d (rem (ld a) (ld b))))
(defun p_root20 ((d i64) (a i64)) i64
  (number_out d (fold (i 0 10) (r 0)
    (let* ((t (+ r (shr 512 i)))) (if (<= (* t t) (ld a)) t r)))))
(defun p_assert ((d i64) (a i64)) i64
  (when (= (ld a) 0) (die (addr "assertion failed"))) (number_out d 0))
(defun fail_requires () i64 (die (addr "requires failed")))
(defun fail_ensures () i64 (die (addr "ensures failed")))
(defun p_error ((d i64) (msg i64)) i64 (die (text msg)))
(defun p_isarm ((d i64)) i64 (number_out d 1))
(defun p_step ((d i64) (op i64) (x i64) (y i64)) i64 (die (addr "native-step outside lowering")))
(defun p_assemble ((d i64) (src i64) (path i64) (dest i64) (rules i64) (visitor i64)) i64
  (when (/= (sys_getenv (addr "LISPECT_TRACE_ARM64")) 0)
    (sys_fputs (addr "arm64: general (Lispect runtime)\n") (stderr)))
  (number_out d 0))
