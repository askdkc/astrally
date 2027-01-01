; The unmanaged scalar subset uses i64 addresses and byte offsets.
; Values are three words: number, managed object, literal address.
; Object header: next, gray, mark, bytes, length, capacity, text length,
; label (three words), items, code. Byte 96 starts string data or the
; fixed capture vector. A cons uses the label for its tail and code
; word for its i64 head. Only the tail needs tracing.
(defun field ((p i64) (off i64)) i64 (ld (+ p off)))
(defun global ((off i64)) i64 (ld (+ (state) off)))
(defun save ((off i64) (value i64)) i64 (st (+ (state) off) value))
(defun item ((p i64) (i i64)) i64 (+ p (* i 24)))
(defun obj ((v i64)) i64 (ld (+ v 8)))
(defun text ((v i64)) i64
  (let* ((o (obj v))) (if (= o 0) (field v 16) (+ o 96))))
(defun length_of ((v i64)) i64
  (let* ((o (obj v))) (if (= o 0) (sys_strlen (field v 16)) (field o 48))))
(defun value ((d i64) (n i64) (o i64) (s i64)) i64
  (st d n) (st (+ d 8) o) (st (+ d 16) s) 0)
(defun number_out ((d i64) (n i64)) i64 (value d n 0 0))
(defun boolean_out ((d i64) (b bool)) i64 (number_out d (if b 1 0)))
(defun ref_out ((d i64) (o i64)) i64 (value d 0 o 0))
(defun literal ((d i64) (s i64)) i64 (value d 0 0 s))
(defun transfer ((d i64) (a i64)) i64 (value d (ld a) (ld (+ a 8)) (ld (+ a 16))))
(defun check_ptr ((p i64)) i64 (when (= p 0) (die (addr "out of memory"))) p)
(defun storage ((n i64)) i64 (check_ptr (sys_calloc 1 n)))

; State slots 0..56 hold root base, top, depth, heap, live count, bytes,
; collection count and trigger. Only slots below top are live roots.
(defun clear ((p i64) (n i64)) i64 (sys_memset p 0 (* 24 n)))
; The ordinary tool retains its original guard; the private CL image can
; use a separately bounded depth for recursive host evaluation.
(defun call_depth_limit () i64 1024)
(defun enter ((n i64)) i64
  (let* ((top (global 8)) (p (item (global 0) top)))
    (when (>= (global 16) (call_depth_limit)) (die (addr "E_LIMIT: call depth exceeded")))
    (when (or (< n 0) (> n (- 1048576 top))) (die (addr "root stack exhausted")))
    (save 16 (+ (global 16) 1)) (save 8 (+ top n)) (clear p n) p))
(defun leave ((p i64)) i64
  (save 16 (- (global 16) 1)) (save 8 (/ (- p (global 0)) 24)))
; Gray links make marking iterative even for cyclic or very deep graphs.
(defun shade ((gray i64) (v i64)) i64
  (let* ((o (obj v)))
    (if (or (= o 0) (/= (field o 16) 0)) gray
      (progn
        (st (+ o 16) 1)
        ; Childless strings and nodes are already black.
        (if (and (= (field o 32) 0) (= (field o 64) 0)) gray
          (progn (st (+ o 8) gray) o))))))
(defun scan_values ((gray i64) (p i64) (n i64)) i64
  (fold (i 0 n) (g gray)
    (let* ((o (obj (item p i))))
      (if (or (= o 0) (/= (field o 16) 0)) g
        (progn
          (st (+ o 16) 1)
          (if (and (= (field o 32) 0) (= (field o 64) 0)) g
            (progn (st (+ o 8) g) o)))))))
; Encode fixed capacity as ~n, including zero. An adjacent allocation
; can start exactly one byte past the header of an ordinary node.
(defun fixed_items ((o i64)) bool (< (field o 40) 0))
(defun free_object ((o i64)) i64
  (when (and (/= (field o 80) 0) (>= (field o 40) 0)) (sys_free (field o 80)))
  (sys_free o))
(defun collect () i64
  (let* ((gray (+ (state) 64)) (link (+ (state) 72)))
    (st gray (scan_values 0 (global 0) (global 8)))
    (while (/= (ld gray) 0)
      ; Strings have no children. Conses have only a tail. Do not
      ; enter a second scanner for either empty region.
      (let* ((o (ld gray)) (n (field o 32)) (link0 (field o 8))
             (next (if (= (field o 64) 0) link0 (shade link0 (+ o 56)))))
        (st gray (if (= n 0) next (scan_values next (field o 80) n)))))
    (st link (+ (state) 24))
    (while (/= (ld (ld link)) 0)
      (let* ((o (ld (ld link))))
        (if (/= (field o 16) 0)
          (progn (st (+ o 16) 0) (st link o))
          (progn (st (ld link) (ld o))
                 (save 40 (- (global 40) (field o 24))) (save 32 (- (global 32) 1))
                 (free_object o)))))
    (save 56 (+ 262144 (* 2 (global 40)))) (save 48 (+ 1 (global 48)))))
(defun p_gc ((d i64)) i64 (collect) (number_out d 0))
(defun p_live ((d i64)) i64 (number_out d (global 32)))
(defun p_cycles ((d i64)) i64 (number_out d (global 48)))
(defun allocate ((extra i64)) i64
  (when (or (>= (global 40) (global 56)) (/= (global 120) 0)) (collect))
  (when (or (< extra 0) (> extra 9223372036854775711)) (die (addr "object too large")))
  (let* ((n (+ 96 extra)) (o (storage n)))
    (st o (global 24)) (save 24 o) (st (+ o 24) n)
    (when (> extra 0) (st (+ o 48) (- extra 1)))
    (save 40 (+ (global 40) n)) (save 32 (+ (global 32) 1)) o))
; Reserve exactly n values before publishing any references. Fill with
; append_value so the CL image retains its host-to-nursery write barrier.
(defun fixed_object ((n i64)) i64
  (when (or (< n 0) (> n 384307168202282321)) (die (addr "object too large")))
  (let* ((o (allocate (* n 24))))
    (st (+ o 48) 0) (st (+ o 40) (- -1 n)) (st (+ o 80) (+ o 96)) o))
(defun append_value ((o i64) (v i64)) i64
  (let* ((n (field o 32)))
    (when (and (fixed_items o) (>= n (- -1 (field o 40)))) (die (addr "cannot grow fixed object")))
    (when (= n (field o 40))
      (when (> n 192153584101141160) (die (addr "node too large")))
      (let* ((cap (if (= n 0) 4 (* n 2))) (delta (* 24 (- cap n))))
        (st (+ o 80) (check_ptr (sys_realloc (field o 80) (* 24 cap))))
        (st (+ o 40) cap) (st (+ o 24) (+ (field o 24) delta))
        (save 40 (+ (global 40) delta))))
    (transfer (item (field o 80) n) v) (st (+ o 32) (+ n 1))))
(defun closure ((d i64) (args i64) (n i64) (fn i64)) i64
  (let* ((o (fixed_object n)))
    (st (+ o 88) fn)
    (fold (i 0 n) (k 0) (append_value o (item args i)) 0)
    (ref_out d o)))
(defun p_node ((d i64) (a i64)) i64
  (let* ((o (allocate 0))) (transfer (+ o 56) a) (ref_out d o)))
; For nodes only, the code word holds a reader count or a negative
; exclusive generation. Ordinary aliases carry zero in their number slot.
; Slot 248 holds the last generation, which must never wrap or be reused.
(defun node_access ((v i64) (write bool)) i64
  (let* ((o (obj v)) (loan (field o 88)))
    (when (or (and (> loan 0) write)
              (and (or (< loan 0) (/= (ld v) 0)) (/= loan (ld v))))
      (die (addr "E_BORROW: conflicting or expired node access"))) o))
(defun p_shared ((d i64) (v i64)) i64
  (when (/= (logand (obj v) 7) 0) (die (addr "E_BORROW: expected native node")))
  (let* ((o (node_access v false)) (n (field o 88)))
    (when (or (< n 0) (= n 9223372036854775807)) (die (addr "E_BORROW: invalid shared borrow")))
    (st (+ o 88) (+ n 1)) (ref_out d o)))
(defun p_exclusive ((d i64) (v i64)) i64
  (when (/= (logand (obj v) 7) 0) (die (addr "E_BORROW: expected native node")))
  (let* ((o (node_access v true)))
    (when (or (/= (field o 88) 0) (= (global 248) -9223372036854775808))
      (die (addr "E_BORROW: invalid exclusive borrow")))
    (save 248 (- (global 248) 1))
    (st (+ o 88) (global 248)) (value d (global 248) o 0)))
(defun p_unborrow ((d i64) (v i64)) i64
  (let* ((o (node_access v false)) (n (field o 88)))
    (when (= n 0) (die (addr "E_BORROW: inactive borrow")))
    (st (+ o 88) (if (< n 0) 0 (- n 1))) (number_out d 0)))
(defun p_same ((d i64) (a i64) (b i64)) i64 (boolean_out d (= (obj a) (obj b))))
(defun p_tag ((d i64) (a i64)) i64 (transfer d (+ (node_access a false) 56)))
(defun p_retag ((d i64) (a i64) (b i64)) i64 (transfer (+ (node_access a true) 56) b) (number_out d 0))
(defun p_size ((d i64) (a i64)) i64 (number_out d (field (node_access a false) 32)))
(defun child ((a i64) (i i64)) i64
  (when (or (< i 0) (>= i (field (node_access a false) 32))) (die (addr "node index out of range")))
  (item (field (obj a) 80) i))
(defun p_at ((d i64) (a i64) (i i64)) i64 (transfer d (child a (ld i))))
(defun p_push ((d i64) (a i64) (b i64)) i64 (append_value (node_access a true) b) (number_out d 0))
(defun p_set ((d i64) (a i64) (i i64) (b i64)) i64
  (node_access a true) (transfer (child a (ld i)) b) (number_out d 0))
(defun p_cons ((d i64) (a i64) (b i64)) i64
  (let* ((o (allocate 0)))
    (st (+ o 88) (ld a)) (transfer (+ o 56) b) (value d (+ 1 (ld b)) o 0)))
(defun p_car ((d i64) (a i64)) i64
  (when (= (obj a) 0) (die (addr "car of empty list"))) (number_out d (field (obj a) 88)))
(defun p_cdr ((d i64) (a i64)) i64
  (when (= (obj a) 0) (die (addr "cdr of empty list"))) (transfer d (+ (obj a) 56)))
(defun p_endp ((d i64) (a i64)) i64 (boolean_out d (= (obj a) 0)))
(defun p_length ((d i64) (a i64)) i64 (number_out d (ld a)))
