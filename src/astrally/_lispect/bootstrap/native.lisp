; Link with the compiler definitions, without their final (main).
; The runtime has to execute before enter, allocation or the service table
; exist. Compile its scalar Lispect functions with the Darwin calling
; convention. The normal compiler checks their types before lowering.
; Each import names a fixed symbol, arity and (optional) signed int return.
(defun rt-imports () node
  (read-all "
    (calloc 2) (realloc 2) (free 1) (memcpy 3) (memset 3) (memchr 3)
    (strlen 1) (strcmp 2 int) (strncmp 3 int) (strdup 1) (strspn 2)
    (strtoll 3) (__error 0) (exit 1) (_exit 1) (getenv 1)
    (fopen 2) (fclose 1 int) (fflush 1 int) (ferror 1 int) (fseek 3 int)
    (fread 4) (fwrite 4) (fputs 2 int) (fputc 2 int) (ftell 1)
    (getline 3) (tmpfile 0) (fileno 1 int) (fdopen 2)
    (fork 0 int) (waitpid 3 int) (dup2 2 int) (execvp 2 int) (realpath 2) (strrchr 2)
    (mkdtemp 1) (mkstemp 1 int) (unlink 1 int) (rmdir 1 int)
    (rename 2 int) (close 1 int) (stat 2 int) (fchmod 2 int)
    (lstat 2 int) (mkdir 2 int) (renamex_np 3 int) (copyfile 4 int)
    (dir_open 1 ptr \"opendir\") (dir_next 1 ptr \"readdir\") (dir_close 1 int \"closedir\")
    (chdir 1 int) (setenv 3 int) (unsetenv 1 int) (symlink 2 int) (flock 2 int)
    (chmod 2 int) (execv 2 int)
    (isatty 1 int) (tcgetattr 2 int) (tcsetattr 3 int) (read 3)
    (imagepath 2 int \"_NSGetExecutablePath\") (digest 3 ptr \"CC_SHA256\")
  "))
(defun rt-ops () node
  ; Internal byte substitution. x0..2 are input, count and the immutable
  ; table in the program image. The caller bounds count*255. For the copy
  ; pass x3 is the output cursor and x4 is remaining capacity. Reject any
  ; disagreement with the sizing pass before a store.
  (read-all "
    (mapped_size 3 \"mov x3,#0
      mov x5,#1
      cbz x1,2f
    1: ldrb w4,[x0],#1
      ldr w4,[x2,x4,lsl #2]
      cmp w4,#0
      and w4,w4,#255
      csel w4,w5,w4,eq
      add x3,x3,x4
      subs x1,x1,#1
      b.ne 1b
    2: mov x0,x3\")
    (mapped_copy 5 \"cbz x1,4f
    1: ldrb w5,[x0],#1
      ldr w6,[x2,x5,lsl #2]
      cbnz w6,2f
      cbz x4,5f
      strb w5,[x3],#1
      sub x4,x4,#1
      b 3f
    2: and w7,w6,#255
      cbz w7,3f
      subs x4,x4,x7
      b.lo 5f
      add x6,x2,x6,lsr #8
    6: ldrb w5,[x6],#1
      strb w5,[x3],#1
      subs w7,w7,#1
      b.ne 6b
    3: subs x1,x1,#1
      b.ne 1b
    4: mov x0,x4
      b 7f
    5: mov x0,#-1
    7:\")
    (ld 1 \"ldr x0,[x0]\") (ld32 1 \"ldr w0,[x0]\") (ld8 1 \"ldrb w0,[x0]\")
    (st 2 \"str x1,[x0]\") (st32 2 \"str w1,[x0]\") (st8 2 \"strb w1,[x0]\")
    (swap32 1 \"rev w0,w0\") (addr 1 \"\")
    (state 0 \"adrp x0,_state@PAGE\nadd x0,x0,_state@PAGEOFF\")
    (program 0 \"adrp x0,_program@PAGE\nadd x0,x0,_program@PAGEOFF\")
    (base 0 \"adrp x0,__mh_execute_header@PAGE\nadd x0,x0,__mh_execute_header@PAGEOFF\")
    (services 0 \"adrp x0,_services@PAGE\nadd x0,x0,_services@PAGEOFF\")
    (invoke 5 \"mov x9,x4\nblr x9\")
    (stdin 0 \"adrp x0,___stdinp@GOTPAGE\nldr x0,[x0,___stdinp@GOTPAGEOFF]\nldr x0,[x0]\")
    (stdout 0 \"adrp x0,___stdoutp@GOTPAGE\nldr x0,[x0,___stdoutp@GOTPAGEOFF]\nldr x0,[x0]\")
    (stderr 0 \"adrp x0,___stderrp@GOTPAGE\nldr x0,[x0,___stderrp@GOTPAGEOFF]\nldr x0,[x0]\")
  "))
(defun rt-math () node
  (read-all "
    (+ \"add x0,x0,x1\") (- \"sub x0,x0,x1\") (* \"mul x0,x0,x1\")
    (/ \"sdiv x0,x0,x1\") (rem \"sdiv x2,x0,x1\nmsub x0,x2,x1,x0\")
    (logand \"and x0,x0,x1\") (logior \"orr x0,x0,x1\") (logxor \"eor x0,x0,x1\")
    (shl \"lsl x0,x0,x1\") (shr \"asr x0,x0,x1\") (not \"eor x0,x0,#1\")
    (= \"cmp x0,x1\ncset x0,eq\") (/= \"cmp x0,x1\ncset x0,ne\")
    (< \"cmp x0,x1\ncset x0,lt\") (<= \"cmp x0,x1\ncset x0,le\")
    (> \"cmp x0,x1\ncset x0,gt\") (>= \"cmp x0,x1\ncset x0,ge\")
  "))
(defun rt-bindings ((table node) (decls node) (rows node) (kind str)) unit
  (each rows (lambda ((r node)) unit
    (let* ((name (if (= kind "sys") (cat "sys_" (head r)) (head r)))
           (n (if (= kind "math") (if (= name "not") 1 2) (integer (get r 1))))
           (ins (cond ((= kind "sys")
                       (cat3 "bl _" (if (= (size r) 4) (get (at r 3) 0) (head r))
                          (if (and (> (size r) 2) (= (get r 2) "int")) "\nsxtw x0,w0" "")))
                      (else (get (at r (- (size r) 1)) 0)))))
      (push! table (two name (node (decimal n)) (node ins)))
      (unless (= kind "math")
        (let ((params (fold (i 0 n) (s "")
                 (cat4 s "(a" (decimal i) (if (= name "addr") " str)" " i64)")))))
          (put decls (cat4 "(defun " name " (" (cat params ") i64 0)")))))))))
; The tag counts labels. A zero entry limit disables the runtime frame fast path.
(defun rt-context ((table node) (limit i64)) node
  (add (add (two "0" (node "") (name-index table)) (node "0")) (iv-num limit)))
(defun rt-out ((c node) (s str)) unit (put (at c 0) s))
(defun rt-label ((c node)) str (move c (+ (pos c) 1)) (cat "L" (tag c)))
(defun rt-slot ((c node) (slot i64)) str
  (when (>= slot (pos (at c 2))) (move (at c 2) (+ slot 1)))
  (cat3 ",[sp,#" (decimal (* 8 slot)) "]"))
(defun rt-save ((c node) (slot i64)) unit (rt-out c (cat "str x0" (rt-slot c slot))))
(defun rt-seq ((c node) (env node) (x node) (i i64) (s i64)) unit
  (fold (j i (size x)) (n 0) (rt-expr c env (at x j) s) 0) (progn0))
(defun rt-call ((c node) (env node) (x node) (s i64)) unit
  (let* ((op (head x)) (fn (named-lookup (at c 1) op)) (n (- (size x) 1)))
    (require (found fn) (cat "unsupported runtime operation " op))
    (require (and (<= n 8) (= n (integer (get fn 0)))) (cat "runtime arity: " op))
    ; Evaluate effectful arguments in source order. Constants and private
    ; immutable slots can wait until all calls have completed. Only the
    ; earlier computed values need staging. The last is already in x0.
    (let ((places (node "")) (last (iv-num -1)) (used (iv-num s)))
      (fold (i 0 n) (k 0)
        (let* ((arg (at x (+ i 1))) (name (tag arg))
               (local (if (or (group? arg) (= name "\"") (integer? name)
                              (= name "true") (= name "false")) (missing) (lookup env name))))
          (cond
            ((found local) (put places (cat3 "ldr x" (decimal i) (get local 0))))
            ((and (integer? name) (>= (pos arg) 0) (< (pos arg) 65536))
             (put places (cat4 "movz x" (decimal i) ",#" (decimal (pos arg)))))
            (else
             (when (>= (pos last) 0)
               (rt-save c (pos used))
               (set-at! places (pos last) (node (cat3 "ldr x" (tag last) (rt-slot c (pos used)))))
               (tick used))
             (rt-expr c env arg (pos used))
             (put places "") (move last i)))) 0)
      (when (> (pos last) 0) (rt-out c (cat3 "mov x" (tag last) ",x0")))
      (each places (lambda ((ins node)) unit (when (found ins) (rt-out c (tag ins))))))
    (rt-out c (get fn 1))))
; An if consumes the predicate and evaluates one complete expression on
; either edge. A short-circuit and/or, in contrast, can return the bit.
(defun rt-if-false ((c node) (env node) (test node) (s i64) (no str)) unit
  (rt-expr c env test s)
  (let* ((out (at c 0)) (i (- (size out) 1)) (last (get out i))
         (cc (cond ((= last "cmp x0,x1\ncset x0,eq") "ne")
                   ((= last "cmp x0,x1\ncset x0,ne") "eq")
                   ((= last "cmp x0,x1\ncset x0,lt") "ge")
                   ((= last "cmp x0,x1\ncset x0,le") "gt")
                   ((= last "cmp x0,x1\ncset x0,gt") "le")
                   ((= last "cmp x0,x1\ncset x0,ge") "lt")
                   (else ""))))
    (if (= cc "") (rt-out c (cat "cbz x0," no))
      (progn (set-at! out i (node "cmp x0,x1")) (rt-out c (cat4 "b." cc " " no))))))
(defun rt-expr ((c node) (env node) (x node) (s i64)) unit
  (let* ((op (head x)) (a (tag x)) (end (rt-label c)))
    (cond ((= a "\"")
           (let ((v (get x 0)) (lit (rt-label c)))
             (rt-out c (cat4 "adr x0," lit "\nb " end))
             (rt-out c (cat lit ":"))
             (fold (i 0 (bytes v)) (k 0) (rt-out c (cat ".byte " (decimal (byte-at v i)))) 0)
             (rt-out c (cat3 ".byte 0\n.p2align 2\n" end ":"))))
          ((integer? a)
           (let ((v (integer a)))
             (rt-out c (cat "movz x0,#" (decimal (logand v 65535))))
             (fold (i 1 4) (k 0)
               (let ((h (logand (shr v (* i 16)) 65535)))
                 (when (/= h 0) (rt-out c (cat4 "movk x0,#" (decimal h) ",lsl #" (decimal (* i 16))))) 0))
             (progn0)))
          ((or (= a "true") (= a "false")) (rt-out c (if (= a "true") "mov x0,#1" "mov x0,#0")))
          ((not (group? x))
           (let ((b (lookup env a)))
             (require (found b) (cat "unbound runtime variable " a))
             (rt-out c (cat "ldr x0" (get b 0)))))
          ((= op "progn") (rt-seq c env x 1 s))
          ((= op "let*")
           (let ((local (copy env)) (bindings (at x 1)))
             (fold (i 0 (size bindings)) (k 0)
               (let ((b (at bindings i)))
                 (rt-expr c local (at b 1) (+ s i)) (rt-save c (+ s i))
                 (push! local (one (get b 0) (node (rt-slot c (+ s i))))) 0))
             (rt-seq c local x 2 (+ s (size bindings)))))
          ((= op "cond")
           (fold (i 1 (size x)) (k 0)
             (let ((arm (at x i)) (skip (rt-label c)))
               (unless (= (head arm) "else")
                 (rt-if-false c env (at arm 0) s skip))
               (rt-seq c env arm 1 s) (rt-out c (cat "b " end))
               (rt-out c (cat skip ":")) 0))
           (rt-out c (cat end ":")))
          ((= op "if")
           (let ((no (rt-label c)))
             (rt-if-false c env (at x 1) s no)
             (rt-expr c env (at x 2) s) (rt-out c (cat "b " end))
             (rt-out c (cat no ":")) (rt-expr c env (at x 3) s) (rt-out c (cat end ":"))))
          ((or (= op "and") (= op "or"))
           (require (> (size x) 1) "empty logical expression")
           (fold (i 1 (size x)) (k 0)
             (rt-expr c env (at x i) s)
             (rt-out c (cat (if (= op "and") "cbz x0," "cbnz x0,") end)) 0)
           (rt-out c (cat end ":")))
          ((or (= op "while") (= op "when") (= op "unless"))
           (let ((begin (rt-label c)))
             (rt-out c (cat begin ":")) (rt-expr c env (at x 1) s)
             (rt-out c (cat (if (= op "unless") "cbnz x0," "cbz x0,") end))
             (rt-seq c env x 2 s)
             (when (= op "while") (rt-out c (cat "b " begin))) (rt-out c (cat end ":"))))
          ((= op "fold")
           (let* ((index (at x 1)) (acc (at x 2)) (local (copy env)) (begin (rt-label c)))
             (rt-expr c env (at index 1) s) (rt-save c s)
             (rt-expr c env (at index 2) (+ s 1)) (rt-save c (+ s 1))
             (rt-expr c env (at acc 1) (+ s 2)) (rt-save c (+ s 2))
             (push! local (one (head index) (node (rt-slot c s))))
             (push! local (one (head acc) (node (rt-slot c (+ s 2)))))
             (rt-out c (cat begin ":"))
             (rt-out c (cat "ldr x0" (rt-slot c s))) (rt-out c (cat "ldr x1" (rt-slot c (+ s 1))))
             (rt-out c (cat "cmp x0,x1\nb.ge " end))
             (rt-seq c local x 3 (+ s 3)) (rt-save c (+ s 2))
             (rt-out c (cat "ldr x0" (rt-slot c s))) (rt-out c "add x0,x0,#1") (rt-save c s)
             (rt-out c (cat "b " begin)) (rt-out c (cat end ":"))
             (rt-out c (cat "ldr x0" (rt-slot c (+ s 2))))))
          (else (rt-call c env x s)))))
; A typechecked two-argument scalar indexed load has the same address
; arithmetic as AArch64 LDR (register offset). Match the entire body;
; never elide calls, stores, additional expressions or other widths.
(defun rt-indexed-load? ((d node)) bool
  (and (= (size d) 5) (= (get d 3) "i64")
       (let ((ps (at d 2)) (body (at d 4)))
         (and (= (size ps) 2)
              (= (get (at ps 0) 1) "i64") (= (get (at ps 1) 1) "i64")
              (iv-arity body "ld" 1)
              (let ((address (at body 1)))
                (and (iv-arity address "+" 2)
                     (not (group? (at address 1))) (not (group? (at address 2)))
                     (= (get address 1) (head (at ps 0)))
                     (= (get address 2) (head (at ps 1)))))))))
; The state base is a fixed image-local address. These checked scalar
; leaf forms preserve the exact 64-bit effective address and ST's
; returned address, not just the store effect.
(defun rt-state-offset? ((x node) (param node)) bool
  (and (iv-arity x "+" 2) (iv-arity (at x 1) "state" 0)
       (not (group? (at x 2))) (= (get x 2) (head param))))
(defun rt-state-load? ((d node)) bool
  (and (= (size d) 5) (= (get d 3) "i64")
       (let ((ps (at d 2)) (body (at d 4)))
         (and (= (size ps) 1) (= (get (at ps 0) 1) "i64")
              (iv-arity body "ld" 1)
              (rt-state-offset? (at body 1) (at ps 0))))))
(defun rt-state-store? ((d node)) bool
  (and (= (size d) 5) (= (get d 3) "i64")
       (let ((ps (at d 2)) (body (at d 4)))
         (and (= (size ps) 2) (= (get (at ps 0) 1) "i64") (= (get (at ps 1) 1) "i64")
              (iv-arity body "st" 2) (rt-state-offset? (at body 1) (at ps 0))
              (not (group? (at body 2))) (= (get body 2) (head (at ps 1)))))))
; A complete three-slot scalar write, using distinct typed formals,
; can keep all inputs in argument registers. Preserve the three separate
; stores and their order, and the explicit constant numeric result.
(defun rt-triple-slot? ((x node) (base node) (val node) (off str)) bool
  (and (iv-arity x "st" 2) (not (group? (at x 2)))
       (= (get x 2) (head val))
       (let ((addr (at x 1)))
         (if (= off "0")
           (and (not (group? addr)) (= (tag addr) (head base)))
           (and (iv-arity addr "+" 2) (not (group? (at addr 1)))
                (not (group? (at addr 2))) (= (get addr 1) (head base))
                (= (get addr 2) off))))))
(defun rt-triple-store? ((d node)) bool
  (and (= (size d) 8) (= (get d 3) "i64")
       (let ((ps (at d 2)))
         (and (= (size ps) 4)
              (fold (i 0 4) (ok true) (and ok (= (get (at ps i) 1) "i64")))
              (rt-triple-slot? (at d 4) (at ps 0) (at ps 1) "0")
              (rt-triple-slot? (at d 5) (at ps 0) (at ps 2) "8")
              (rt-triple-slot? (at d 6) (at ps 0) (at ps 3) "16")
              (not (group? (at d 7))) (= (get d 7) "0")))))
; The same verified leaf bodies can be emitted at a call site once
; RT-CALL has evaluated every argument in order into x0..x3.
(defun rt-offset-load ((d node)) str
  (let* ((params (at d 2)) (x (at d 4)) (address (at x 1)))
    (if (and (iv-arity address "+" 2) (= (get address 1) (head (at params 0)))
             (not (group? (at address 1))) (integer? (get address 2))
             (>= (pos (at address 2)) 0) (< (pos (at address 2)) 32768)
             (= (rem (pos (at address 2)) 8) 0))
      (cat3 "ldr x0,[x0,#" (decimal (pos (at address 2))) "]") "")))
(defun rt-leaf-code ((d node)) str
  (cond ((and (= (size (at d 2)) 0) (= (size d) 5) (= (get d 3) "i64")
              (integer? (get d 4)) (<= 0 (pos (at d 4))) (< (pos (at d 4)) 65536))
         (cat "movz x0,#" (decimal (pos (at d 4)))))
        ((rt-indexed-load? d) "ldr x0,[x0,x1]")
        ((and (= (size d) 5) (= (size (at d 2)) 1) (= (get (at (at d 2) 0) 1) "i64")
              (= (get d 3) "i64") (iv-arity (at d 4) "ld" 1)
              (not (rt-state-load? d))) (rt-offset-load d))
        ((rt-state-load? d) "adrp x1,_state@PAGE\nadd x1,x1,_state@PAGEOFF\nldr x0,[x1,x0]")
        ((rt-state-store? d) "adrp x2,_state@PAGE\nadd x2,x2,_state@PAGEOFF\nadd x0,x2,x0\nstr x1,[x0]")
        ((rt-triple-store? d) "str x1,[x0]\nstr x2,[x0,#8]\nstr x3,[x0,#16]\nmov x0,#0")
        ((and (= (get d 1) "item") (= (repl-text d) "(defun item ((p i64) (i i64)) i64 (+ p (* i 24)))"))
         "add x1,x1,x1,lsl #1\nadd x0,x0,x1,lsl #3")
        (else "")))
; Only fold a wrapper if the callee is the checked three-word writer.
; Transfer loads the entire source before writing a potentially
; overlapping destination, preserving the evaluation order of VALUE.
(defun rt-value-wrapper ((d node)) str
  (let ((body (repl-text d)))
    (cond ((= body "(defun transfer ((d i64) (a i64)) i64 (value d (ld a) (ld (+ a 8)) (ld (+ a 16))))")
           "ldp x2,x3,[x1]\nldr x4,[x1,#16]\nstp x2,x3,[x0]\nstr x4,[x0,#16]\nmov x0,#0")
          ((= body "(defun number_out ((d i64) (n i64)) i64 (value d n 0 0))")
           "stp x1,xzr,[x0]\nstr xzr,[x0,#16]\nmov x0,#0")
          ((= body "(defun ref_out ((d i64) (o i64)) i64 (value d 0 o 0))")
           "stp xzr,x1,[x0]\nstr xzr,[x0,#16]\nmov x0,#0")
          ((= body "(defun literal ((d i64) (s i64)) i64 (value d 0 0 s))")
           "stp xzr,xzr,[x0]\nstr x1,[x0,#16]\nmov x0,#0")
          (else ""))))
; The caller may observe SAVE's returned address. Preserve both the
; depth decrement and the signed byte-to-slot conversion, in order.
(defun rt-leave-code () str
  "adrp x1,_state@PAGE\nadd x1,x1,_state@PAGEOFF\nldr x2,[x1,#16]\nsub x2,x2,#1\nstr x2,[x1,#16]\nldr x2,[x1]\nsub x2,x0,x2\nmov x3,#24\nsdiv x2,x2,x3\nadd x0,x1,#8\nstr x2,[x0]")
(defun rt-clear? ((d node)) bool
  (and (= (get d 1) "clear")
       (= (repl-text d) "(defun clear ((p i64) (n i64)) i64 (sys_memset p 0 (* 24 n)))")))
; Only use the compact entry with the checked frame layout and the
; actual depth limit from this runtime. On failure x0 is unchanged,
; so the ordinary body signals the original error before any store.
(defun rt-entry-limit ((defs node) (access i64)) i64
  (let ((limit (iv-num 0)))
    (let ((mask (fold (i 0 (size defs)) (bits access)
                  (let ((d (at defs i)))
                    (cond ((rt-clear? d) (logior bits 4))
                          ((and (= (get d 1) "item")
                                (= (repl-text d) "(defun item ((p i64) (i i64)) i64 (+ p (* i 24)))"))
                           (logior bits 8))
                          ((and (= (get d 1) "call_depth_limit") (= (size d) 5)
                                (= (size (at d 2)) 0) (integer? (get d 4)))
                           (move limit (pos (at d 4))) bits)
                          (else bits))))))
      (if (and (= mask 15) (> (pos limit) 0) (< (pos limit) 65536)) (pos limit) 0))))
(defun rt-frame-entry ((d node) (limit i64)) unit
  (when (and (> limit 0) (= (get d 1) "enter")
             (= (repl-text d) "(defun enter ((n i64)) i64 (let* ((top (global 8)) (p (item (global 0) top))) (when (>= (global 16) (call_depth_limit)) (die (addr \"E_LIMIT: call depth exceeded\"))) (when (or (< n 0) (> n (- 1048576 top))) (die (addr \"root stack exhausted\"))) (save 16 (+ (global 16) 1)) (save 8 (+ top n)) (clear p n) p))"))
    (print (cat3 "adrp x1,_state@PAGE
add x1,x1,_state@PAGEOFF
ldp x2,x3,[x1,#8]
movz x4,#" (decimal limit) "
cmp x3,x4
b.hs Lrt_entry_slow
mov x4,#1048576
subs x4,x4,x2
b.lo Lrt_entry_slow
cmp x0,x4
b.hi Lrt_entry_slow
ldr x4,[x1]
add x5,x2,x0
add x3,x3,#1
stp x5,x3,[x1,#8]
add x2,x2,x2,lsl #1
mov x1,x0
add x0,x4,x2,lsl #3
b _rt_clear
Lrt_entry_slow:"))))
(defun rt-function ((c node) (d node)) unit
  (let ((code (get (named-lookup (at c 1) (get d 1)) 1)))
    (cond ((rt-clear? d)
           ; Tail-call memset with 3*8 bytes per V. Its return is p.
           (print "_rt_clear:\nadd x2,x1,x1,lsl #1\nlsl x2,x2,#3\nmov x1,#0\nb _memset"))
          ((begins code "bl _rt_") (rt-stack-function c d))
          (else (print (cat4 "_rt_" (get d 1) ":\n" (cat code "\nret")))))))
; A scalar runtime frame contains only private 64-bit slots. Redirect a
; self call to the argument saves only if it returns immediately, possibly
; through the join labels of nested conditionals. Arguments have already
; been evaluated in parallel into the Darwin argument registers.
(defun rt-loop-body ((c node) (d node) (body node)) node
  (let* ((rows (split-lines (cat (join body "\n") "\n")))
         (self (cat "bl _rt_" (get d 1))) (again (rt-label c))
         (exits (node "")) (tail (iv-num (size rows))) (looped (node "")))
    (while (and (> (pos tail) 0) (begins (get rows (- (pos tail) 1)) "L")
                (dialect-suffix (get rows (- (pos tail) 1)) ":"))
      (move tail (- (pos tail) 1))
      (let ((s (get rows (pos tail)))) (put exits (cat "b " (slice s 0 (- (bytes s) 1))))))
    (fold (i 0 (size rows)) (k 0)
      (when (and (begins (get rows i) "bl _rt_")
                 (or (= (+ i 1) (pos tail))
                     (and (< (+ i 1) (size rows)) (found (lookup exits (get rows (+ i 1)))))))
        (if (= (get rows i) self)
          (progn (set-tag! looped "yes") (set-at! rows i (node (cat "b " again))))
          ; Mark a same-ABI return. Keep BL if any stack slot survives.
          (put (at rows i) "tail"))) 0)
    (when (found looped) (set-tag! rows again)) rows))

; Reject every extra stack access, register conflict and call. Keep the
; private slots in x10..x17 only for leaves that pass the entire scan.
(defun rt-register-body ((rows node) (slots i64)) node
  (let ((out (node "leaf")) (valid (node "yes")))
    (when (<= slots 8)
      (each rows (lambda ((row node)) unit
        (let* ((s (tag row)) (load (begins s "ldr x"))
               (slot (and (or load (begins s "str x")) (> (bytes s) 12)
                          (>= (byte-at s 5) 48) (<= (byte-at s 5) 55)
                          (= (slice s 6 12) ",[sp,#") (dialect-suffix s "]"))))
          (cond
            ((and (= (size row) 1) (= (get row 0) "tail")) (put out (cat "b " (slice s 3 (bytes s)))))
            (slot
             (let* ((off (slice s 12 (- (bytes s) 1))) (arg (slice s 4 6)))
               (if (and (dialect-digits? off) (= (rem (integer off) 8) 0) (< (integer off) (* slots 8)))
                 (let ((reg (cat "x" (decimal (+ 10 (/ (integer off) 8))))))
                   (put out (cat4 "mov " (if load arg reg) "," (if load reg arg))))
                 (set-tag! valid ""))))
            ((or (repl-contains s "sp") (repl-contains s "bl ") (repl-contains s "blr ")
                 (fold (n 10 18) (hit false)
                   (or hit (repl-contains s (cat "x" (decimal n))) (repl-contains s (cat "w" (decimal n))))))
             (set-tag! valid ""))
            (else (put out s)))))))
    (if (and (<= slots 8) (found valid)) out (missing))))

(defun rt-stack-function ((c node) (d node)) unit
  (let* ((ps (at d 2)) (env (node "")) (body (node "")))
    (set-at! c 0 (share body)) (move (at c 2) 0)
    (fold (i 0 (size ps)) (k 0)
      (rt-out c (cat3 "str x" (decimal i) (rt-slot c i)))
      (push! env (one (head (at ps i)) (node (rt-slot c i)))) 0)
    (rt-seq c env d 4 (size ps))
    (let* ((slots (pos (at c 2))) (frame (logand (+ 15 (* 8 slots)) -16))
           (rows (if (= (pos (at c 3)) 0) (rt-loop-body c d body) (share body)))
           (leaf (if (= (pos (at c 3)) 0) (rt-register-body rows slots) (missing))))
      (require (< frame 4096) "runtime frame too large")
      (print (cat3 "_rt_" (get d 1) ":"))
      (rt-frame-entry d (pos (at c 3)))
      (unless (found leaf)
        (print "stp x29,x30,[sp,#-16]!\nmov x29,sp")
        (print (cat "sub sp,sp,#" (decimal frame))))
      (when (found rows) (print (cat (tag rows) ":")))
      (print (join (if (found leaf) leaf rows) "\n"))
      (print (if (found leaf) "ret" "mov sp,x29\nldp x29,x30,[sp],#16\nret")))))
(defun rt-source () str
  (let ((files (node "")))
    (fold (i 1 (argc)) (k 0) (put files (read-file (arg i))) 0)
    (join files "\n")))
(defun rt-assembly () unit
  (let* ((table (node "")) (decls (node "")) (src (rt-source)) (defs (read-all src))
         (state-access (fold (i 0 (size defs)) (bits 0)
                         (let ((d (at defs i)))
                           (cond ((and (= (get d 1) "global") (rt-state-load? d)) (logior bits 1))
                                 ((and (= (get d 1) "save") (rt-state-store? d)) (logior bits 2))
                                 (else bits)))))
         (writer (fold (i 0 (size defs)) (ok false)
                   (let ((d (at defs i))) (or ok (and (= (get d 1) "value") (rt-triple-store? d)))))))
    (rt-bindings table decls (rt-imports) "sys")
    (rt-bindings table decls (rt-ops) "op")
    (rt-bindings table decls (rt-math) "math")
    (each defs (lambda ((d node)) unit
      (require (= (head d) "defun") "runtime definitions only")
      (let ((name (get d 1)))
        (require (and (symbol? name) (<= (size (at d 2)) 8)
                      (fold (i 0 (bytes name)) (ok true)
                        (let ((b (byte-at name i)))
                          (and ok (or (= b 95) (and (>= b 97) (<= b 122)) (and (>= b 48) (<= b 57)))))))
                 (cat "invalid runtime function " name))
        (require (or (= (get d 3) "i64") (= (get d 3) "bool")) name)
        (each (at d 2) (lambda ((param node)) unit
          (require (or (= (get param 1) "i64") (= (get param 1) "bool")) name)))
        (let ((code (cond ((and writer (= (size d) 5) (= (head (at d 4)) "value"))
                           (rt-value-wrapper d))
                          ((and (= state-access 3) (= name "leave")
                                (= (repl-text d) "(defun leave ((p i64)) i64 (save 16 (- (global 16) 1)) (save 8 (/ (- p (global 0)) 24)))"))
                           (rt-leave-code))
                          (else (rt-leaf-code d)))))
          (push! table (two name (node (decimal (size (at d 2)))) (node (if (= code "") (cat "bl _rt_" name) code))))))))
    (let ((checked (cat3 (join decls "\n") "\n" src)))
      (compile-file checked (read-all checked) "check" (compiler-options false)))
    (let ((c (rt-context table (rt-entry-limit defs state-access))))
      (print ".text\n.p2align 2\n.globl _main\n_main:\nb _rt_start")
      (each defs (lambda ((d node)) unit (rt-function c d)))
      (print ".zerofill __DATA,__bss,_state,256,4\n.section __DATA_CONST,__const\n.p2align 3\n_services:")
      (each (at (arm-unit) 0) (lambda ((name node)) unit
        (print (cat ".quad _rt_" (if (or (= (tag name) "requires") (= (tag name) "ensures"))
                                   (cat "fail_" (tag name)) (tag name))))))
      (print ".section __TEXT,__lispect,regular,pure_instructions\n.p2align 4\n_program:\n.space 4194304"))))

; Run the scalar compiler in a child so that only its assembly reaches as.
; The empty command name asks run-process to execute this same driver.
(defun rt-run ((cmd node) (input str)) str
  (let ((r (run-process cmd input)))
    (console "stderr" (get r 1))
    (require (= (tag r) "0") (cat "bootstrap failed: " (tag cmd))) (get r 0)))
(defun rt-compile ((path str)) str
  (let ((src (read-file path)) (opts (compiler-options false)))
    (set-tag! (at opts 6) "arm64-opt")
    (compile-file src (read-all src) "build" opts)))
(defun rt-inputs () node
  (let ((cmd (one "" (node "assembly"))))
    (put cmd "runtime/heap.lisp") (put cmd "runtime/values.lisp")
    (put cmd "runtime/io.lisp") (put cmd "runtime/console.lisp")
    (put cmd "runtime/process.lisp") (put cmd "runtime/image.lisp") cmd))
(defun rt-link ((dir str)) str
  (let* ((obj (cat dir "/runtime.o")) (shell (cat dir "/runtime"))
         (asm (rt-run (rt-inputs) ""))
         (sdk (repl-trim (rt-run (one "xcrun" (node "--show-sdk-path")) "")))
         (assemble (two "env" (node "MACOSX_DEPLOYMENT_TARGET=13.0") (node "as")))
         (link (two "ld" (node "-arch") (node "arm64"))))
    (put assemble "-arch") (put assemble "arm64") (put assemble "-o")
    (put assemble obj) (put assemble "-") (rt-run assemble asm)
    (put link "-platform_version") (put link "macos") (put link "13.0") (put link "13.0")
    (put link "-syslibroot") (put link sdk) (put link "-lSystem") (put link "-no_uuid")
    (put link "-o") (put link shell) (put link obj)
    (rt-run link "") shell))
(defun rt-bootstrap () unit
  (cond ((= (arg 0) "assembly") (rt-assembly))
        ((= (arg 0) "words") (print (rt-compile (arg 1))))
        ((= (arg 0) "build")
         (let* ((shell (rt-link (arg 1))) (words (rt-compile (arg 2))))
           (rt-run (one shell (node (cat (arg 1) "/first"))) words) (progn0)))
        (else (error "expected assembly, words or build"))))
(rt-bootstrap)
