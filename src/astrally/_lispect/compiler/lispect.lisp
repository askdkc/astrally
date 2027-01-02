; Lispect compiler. Primitive rows give source name, runtime name, return
; type, then argument types. Only this table may select a C runtime symbol.
(defun builtins () str
  "(+ add i64 i64 i64) (- sub i64 i64 i64) (* mul i64 i64 i64)
   (/ div i64 i64 i64) (rem rem i64 i64 i64)
   (< lt bool i64 i64) (> gt bool i64 i64)
   (<= le bool i64 i64) (>= ge bool i64 i64) (not not bool bool)
   (logand band i64 i64 i64) (logior bor i64 i64 i64)
   (logxor xor i64 i64 i64) (shr shr i64 i64 i64) (shl shl i64 i64 i64)
   (argc argc i64) (arg arg str i64) (arg-int argint i64 i64)
   (arg-int-or argor i64 i64 i64) (assert assert unit bool)
   (cons cons list i64 list) (car car i64 list) (cdr cdr list list)
   (endp endp bool list) (length length i64 list)
   (node node node str) (tag tag str node) (set-tag! retag unit node str)
   (size size i64 node) (at at node node i64) (same-node? same bool node node)
   (push! push unit node node) (set-at! set unit node i64 node)
   (join join str node str) (cat cat str str str)
   (byte-at byte i64 str i64) (bytes bytes i64 str) (slice slice str str i64 i64)
   (lower lower str str) (decimal decimal str i64) (integer integer i64 str)
   (integer? numeric bool str) (read-file read str str)
   (write write unit str) (error error unit str)
   (gc gc unit) (gc-live live i64) (gc-count cycles i64)
   (probe-z3 probe str str) (root20 root20 i64 i64) (z3-query z3 str str) (native-build build unit str str str) (native-run run unit str i64)
   (native-assemble assemble bool str str str str (fn (i64) i64))
   (native-step step i64 i64 i64 i64) (native-arm64? isarm bool)
   (run-process process node node str) (console console str str str)
   (diagnostic-at location unit str i64 bool)")

(defun cat3 ((a str) (b str) (c str)) str (cat a (cat b c)))
(defun cat4 ((a str) (b str) (c str) (d str)) str (cat (cat a b) (cat c d)))
(defun fail ((msg str)) node (error msg) (node ""))
(defun add ((xs node) (x node)) node (push! xs x) xs)
(defun one ((key str) (x node)) node (add (node key) x))
(defun two ((key str) (x node) (y node)) node (add (one key x) y))
(defun get ((x node) (i i64)) str (tag (at x i)))
(defun put ((x node) (s str)) unit (push! x (node s)))
(defun each ((xs node) (visit (fn (node) unit))) unit
  (fold (i 0 (size xs)) (state 0) (funcall visit (at xs i)) 0)
  (progn0))
(defun progn0 () unit (assert true))
(defun require ((ok bool) (msg str)) unit (if ok (progn0) (error msg)))
(defun missing () node (node ""))
(defun found ((x node)) bool (not (= (tag x) "")))
(defun lookup ((xs node) (key str)) node
  (lookup-before xs key (size xs)))
; Bindings shadow earlier entries. Only a miss needs a sentinel.
(defun lookup-before ((xs node) (key str) (end i64)) node
  (if (= end 0) (missing)
    (let ((entry (at xs (- end 1))))
      (if (= (tag entry) key) entry (lookup-before xs key (- end 1))))))
(defun copy ((xs node)) node
  (let* ((out (node (tag xs))))
    (each xs (lambda ((x node)) unit (push! out x)))
    out))

; Reader. The cursor is a mutable byte offset. List nodes are tagged "(",
; string nodes carry an unmodified byte string in child zero.
(defun pos ((p node)) i64 (integer (tag p)))
(defun move ((p node) (i i64)) unit (set-tag! p (decimal i)))
(defun peek ((s str) (i i64)) i64
  (if (< i (bytes s)) (byte-at s i) -1))
(defun delimiter ((b i64)) bool
  (or (<= b 32) (= b 40) (= b 41) (= b 34) (= b 59) (= b 39) (= b 96) (= b 44)))
(defun unescape ((b i64)) str
  (cond ((= b 110) "\n") ((= b 116) "\t") ((= b 114) "\r")
        ((= b 34) "\"") ((= b 92) "\\")
        (else (error "bad string escape") "")))
(defun string-end ((s str) (i i64)) i64
  (let ((b (peek s i)))
    (if (or (< b 0) (= b 34) (= b 92)) i (string-end s (+ i 1)))))
(defun read-string ((s str) (p node) (out node)) node
  (while (not (= (peek s (pos p)) 34))
    (let* ((i (pos p)) (b (peek s i)))
      (require (>= b 0) "E_INCOMPLETE: unclosed string")
      (if (= b 92)
        (progn
          (require (< (+ i 1) (bytes s)) "E_INCOMPLETE: unclosed string")
          (put out (if (and (> (size p) 0) (= (get p 0) "common-lisp"))
                     (slice s (+ i 1) (+ i 2)) (unescape (peek s (+ i 1)))))
          (move p (+ i 2)))
        (let ((end (string-end s (+ i 1))))
          (move p end)
          (put out (slice s i end))))))
  (move p (+ 1 (pos p)))
  (one "\"" (node (join out ""))))
(defun scan ((s str) (i i64) (comment bool)) i64
  ; Keep the byte offset unboxed, as in string-end. The reader calls
  ; this once for each register, opcode and type in a native module.
  (decreases (- (bytes s) i))
  (if (>= i (bytes s)) i
    (let ((b (byte-at s i)))
      (if (if comment (= b 10) (delimiter b)) i (scan s (+ i 1) comment)))))
(defun skip ((s str) (i i64)) i64
  (let ((b (peek s i)))
    (cond ((= b 59) (skip s (scan s i true)))
          ((and (>= b 0) (<= b 32)) (skip s (+ i 1)))
          (else i))))
(defun read-el-code ((s str) (p node)) node
  (let* ((i (pos p)) (escape (= (peek s i) 92)) (j (if escape (+ i 1) i)) (b (peek s j))
         (n (cond ((< b 128) 1) ((< b 224) 2) ((< b 240) 3) (else 4))))
    (require (and (>= b 0) (or (< b 128) (and (>= b 194) (<= b 244))) (<= (+ j n) (bytes s)))
             "E_SYNTAX: incomplete character")
    (move p (+ j n))
    (require (or (delimiter (peek s (pos p))) (= (peek s (pos p)) 93)) "E_SYNTAX: invalid character literal")
    (let ((v (fold (k (+ j 1) (+ j n)) (c (logand b (cond ((= n 1) 127) ((= n 2) 31) ((= n 3) 15) (else 7))))
               (require (= (logand (byte-at s k) 192) 128) "E_SYNTAX: malformed UTF-8")
               (+ (* c 64) (logand (byte-at s k) 63)))))
      (node (decimal (cond ((not escape) v) ((= v 110) 10) ((= v 116) 9) ((= v 114) 13)
                           ((= v 115) 32) ((= v 101) 27)
                           (else (require (or (< v 48) (and (> v 57) (< v 65)) (and (> v 90) (< v 97))
                                              (> v 122)) "E_SYNTAX: unsupported character escape") v)))))))
(defun read-el-vector ((s str) (p node) (depth i64)) node
  (let ((items (node "(")))
    (move p (skip s (pos p)))
    (while (and (< (pos p) (bytes s)) (/= (peek s (pos p)) 93))
      (push! items (read-one s p depth))
      (move p (skip s (pos p))))
    (require (= (peek s (pos p)) 93) "E_INCOMPLETE: unclosed vector")
    (move p (+ (pos p) 1))
    (two "(" (node "vector-literal") items)))
(defun read-one ((s str) (p node) (depth i64)) node
  (read-at s p depth (skip s (pos p))))
(defun read-at ((s str) (p node) (depth i64) (i i64)) node
  (let* ((b (peek s i)) (el (and (> (size p) 0) (= (get p 0) "elisp"))))
    (require (< depth 128) "reader nesting exceeds 128")
    (unless (and (>= b 0) (not (= b 41))) (error (cat "expected expression at byte " (decimal i))))
    (move p (+ i 1))
    (cond ((= b 40) (read-many s p (+ depth 1) (node "(")))
          ((= b 34)
           (let* ((start (+ i 1)) (end (string-end s start)))
             (if (= (peek s end) 34)
               (progn (move p (+ end 1)) (one "\"" (node (slice s start end))))
               (progn
                 (move p end)
                 (read-string s p (if (= start end) (node "") (one "" (node (slice s start end)))))))))
          ((and el (= b 91)) (read-el-vector s p (+ depth 1)))
          ((and el (= b 93)) (fail "E_SYNTAX: unexpected ]"))
          ((and el (= b 63)) (read-el-code s p))
          ((and (> (size p) 0) (= (get p 0) "common-lisp") (= b 35) (= (peek s (+ i 1)) 92))
           (require (< (+ i 2) (bytes s)) "E_INCOMPLETE: missing character")
           (move p (if (delimiter (peek s (+ i 2))) (+ i 3) (scan s (+ i 2) false)))
           (node (slice s i (pos p))))
          ((and (> (size p) 0) (= b 35) (= (peek s (+ i 1)) 39))
           (move p (+ i 2))
           (two "(" (node "function") (read-one s p (+ depth 1))))
          ((and (= b 44) (= (peek s (+ i 1)) 64))
           (move p (+ i 2)) (two "(" (node "unquote-splicing") (read-one s p (+ depth 1))))
          ((and (> (size p) 0) (= (get p 0) "common-lisp") (= b 35) (= (peek s (+ i 1)) 40))
           (move p (+ i 2)) (two "(" (node "vector-literal") (read-many s p (+ depth 1) (node "("))))
          ((and (> (size p) 0) (= (get p 0) "common-lisp") (= b 35)
                (or (= (peek s (+ i 1)) 99) (= (peek s (+ i 1)) 67)) (= (peek s (+ i 2)) 40))
           (move p (+ i 3)) (two "(" (node "complex-literal") (read-many s p (+ depth 1) (node "("))))
          ((or (= b 39) (= b 96) (= b 44))
           (two "(" (node (cond ((= b 39) "quote") ((= b 96) "quasiquote") (else "unquote")))
             (read-one s p (+ depth 1))))
          (else (let* ((end (if el
                         (progn
                           (while (let ((c (peek s (pos p)))) (and (not (delimiter c)) (/= c 91) (/= c 93)))
                             (move p (+ (pos p) 1))) (pos p))
                         (scan s i false))))
                  (require (not (= b 64)) "reserved generated name")
                  (move p end)
                  (node (if (and (> (size p) 0) (= (get p 0) "elisp"))
                          (slice s i end) (lower (slice s i end)))))))))
(defun read-many ((s str) (p node) (depth i64) (out node)) node
  (move p (skip s (pos p)))
  (while (let* ((b (peek s (pos p)))) (and (>= b 0) (not (= b 41))))
    (push! out (read-at s p depth (pos p)))
    (move p (skip s (pos p))))
  (if (= (peek s (pos p)) -1)
    (require (= depth 0) "E_INCOMPLETE: unclosed list")
    (progn (unless (> depth 0) (error (cat "unexpected ) at byte " (tag p))))
           (move p (+ (pos p) 1))))
  out)
(defun read-all ((s str)) node
  (let* ((start (if (and (= (peek s 0) 35) (= (peek s 1) 33)) (scan s 0 true) 0)))
    (read-many s (node (decimal start)) 0 (node "("))))
(defun group? ((x node)) bool (= (tag x) "("))
(defun head ((x node)) str (if (and (group? x) (> (size x) 0)) (get x 0) ""))
(defun arity ((x node) (n i64)) unit
  (unless (= (size x) (+ n 1)) (error (cat "E_ARITY: wrong arity for " (head x)))))

; Type syntax is retained as a tree so higher-order results stay typed.
(defun scalar? ((s str)) bool
  (or (= s "str") (= s "node") (= s "bool") (= s "unit") (= s "i64") (= s "list")))
(defun type-name ((t node)) str
  (if (scalar? (tag t)) (tag t)
    (let* ((parts (node "")))
      (require (and (= (head t) "fn") (= (size t) 3) (group? (at t 1))) "invalid type")
      (each (at t 1) (lambda ((x node)) unit (put parts (type-name x))))
      (cat4 "(fn (" (join parts " ") ") " (cat (type-name (at t 2)) ")")))))
(defun check-type ((t node)) unit (type-name t) (progn0))
(defun expect ((v node) (ty node)) unit
  (let* ((actual (type-name (at v 0))) (wanted (type-name ty)))
    (unless (= actual wanted) (error (cat4 "E_TYPE: expected " wanted ", got " actual)))))
(defun symbol? ((s str)) bool
  (and (> (bytes s) 0) (not (integer? s))
       (not (or (= s "true") (= s "false") (= s "nil") (= s "result")))
       (fold (i 0 (bytes s)) (ok true)
        (let* ((c (byte-at s i)))
          (and ok (or (and (>= c 97) (<= c 122)) (= c 95)
            (and (> i 0) (or (and (>= c 48) (<= c 57)) (= c 33) (= c 63)
              (= c 45) (= c 43) (= c 42) (= c 47) (= c 60) (= c 61) (= c 62)))))))))
(defun name-ok ((s str)) unit (unless (or (= (peek s 0) 64) (symbol? s)) (error (cat "invalid identifier " s))))
(defun signature ((ps node) (ret node)) node
  (let* ((types (node "(")) (seen (node "")))
    (require (group? ps) "expected parameter list")
    (each ps (lambda ((p node)) unit
      (require (and (group? p) (= (size p) 2)) "E_SYNTAX: expected (name type)")
      (name-ok (get p 0))
      (require (not (found (lookup seen (get p 0)))) "duplicate parameter")
      (push! seen (at p 0)) (push! types (at p 1))))
    (add (two "(" (node "fn") types) ret)))
; Generated names alone enter C. Escape every literal byte, including '?'.
(defun octal ((n i64)) str (decimal (logand n 7)))
(defun c-string ((s str)) str
  (let* ((parts (node "")))
    (fold (i 0 (bytes s)) (dummy 0)
      (let* ((b (byte-at s i)))
        (put parts (cat4 "\\" (octal (shr b 6)) (octal (shr b 3)) (octal b))) 0))
    (cat3 "lit(\"" (join parts "") "\")")))

; The verified C witness uses four bytes per literal byte. Reuse
; immutable octal escapes within a translation unit. No node from the
; table is exposed to user programs or to a mutable source AST.
(defun module-string ((m node) (s str)) str
  (let ((table (at m 12)))
    (when (and (= (size table) 0) (>= (bytes s) 32))
      (fold (i 0 256) (k 0)
        (put table (cat4 "\\" (octal (shr i 6)) (octal (shr i 3)) (octal i))) 0)
      (progn0))
    (if (= (size table) 0) (c-string s)
      (let ((parts (fold (i 0 (bytes s)) (out (node ""))
                     (add out (share (at table (byte-at s i)))))))
        (cat3 "lit(\"" (join parts "") "\")")))))

; Module slots hold builtins, named functions, declarations and bodies.
; Frame slots hold the module, statement buffer and lexical bindings.
; A compiled expression pairs a C slot name with its static type.
(defun line ((f node) (s str)) unit (put (at f 1) s))
(defun scope ((f node)) node (at f 2))
(defun local ((f node) (name str) (v node)) unit (push! (scope f) (one name v)))
(defun fresh ((f node) (ty node)) node
  (let* ((s (cat3 "s[" (tag f) "]")))
    (move f (+ (pos f) 1))
    ; The ARM root arena is zeroed at entry and slots are monotone.
    ; A trailing i64 or Boolean cannot add a reference to the live set.
    (when (and (> (size f) 5) (not (numeric-type? (tag ty))) (not (arm-scalar-frame-marked? f)))
      (set-tag! (at f 5) (tag f)))
    (one s ty)))
(defun store ((f node) (dst node) (rhs str)) unit (line f (cat4 (tag dst) "=" rhs ";")))
(defun value ((f node) (ty node) (rhs str)) node
  (let* ((dst (fresh f ty))) (store f dst rhs) dst))
(defun scalar ((f node) (ty str) (rhs str)) node (value f (node ty) rhs))
; Ownership is checked during typed lowering, after expansion. A node
; location carries its possible origin and zero or more lexical owners.
; Each binding gets a distinct token, even when it reuses a machine slot.
; Module slot 10 is the current function's moved tokens and active loans.
(defun oc-state ((f node)) node (at (at f 0) 10))
(defun oc-moves ((f node)) node (at (oc-state f) 0))
(defun oc-loans ((f node)) node (at (oc-state f) 1))
(defun oc-has ((xs node) (v node)) bool
  (fold (i 0 (size xs)) (yes false) (or yes (same-node? (at xs i) v))))
(defun oc-origin ((v node)) node (if (> (size v) 1) (at v 1) (node "unknown")))
(defun oc-origin-pair ((a node) (b node) (conservative bool)) bool
  (cond ((same-node? a b) true)
        ((and conservative (or (= (tag a) "unknown") (= (tag b) "unknown"))) true)
        ((= (tag a) "sources")
         (fold (i 0 (size a)) (hit false)
           (or hit (oc-origin-pair (at a i) b conservative))))
        ((= (tag b) "sources") (oc-origin-pair b a conservative))
        (else false)))
(defun oc-overlap ((a node) (b node)) bool (oc-origin-pair a b true))
(defun oc-add-source ((out node) (v node)) unit
  (if (= (tag v) "sources")
    (each v (lambda ((a node)) unit (oc-add-source out a)))
    (unless (oc-has out v) (push! out v))))
(defun oc-live ((f node) (v node)) unit
  (when (and (> (size v) 2) (> (size (oc-moves f)) 0))
    (fold (i 2 (size v)) (n 0)
      (when (oc-has (oc-moves f) (at v i))
        (error (cat "E_MOVE: use after move: " (get v i)))) 0)
    (progn0)))
(defun oc-access ((f node) (v node) (write bool)) unit
  (when (and (= (get v 0) "node") (> (size (oc-loans f)) 0))
    (each (oc-loans f) (lambda ((loan node)) unit
      (when (and (not (same-node? v (at loan 0))) (or write (= (tag loan) "write"))
                 (oc-overlap (oc-origin v) (oc-origin (at loan 0))))
        (error (cat "E_BORROW: conflicting access during borrow of " (get loan 1))))))))
(defun oc-take ((f node) (v node)) unit
  (when (or (= (get v 0) "node") (fn? (at v 0)))
    (oc-live f v) (oc-access f v true)
    (fold (i 2 (size v)) (n 0)
      (require (= (size (at v i)) 0) (cat "E_MOVE: cannot move out of reusable closure: " (get v i)))
      (push! (oc-moves f) (at v i)) 0)
    (progn0)))
(defun oc-bind ((f node) (key str) (v node)) node
  (if (not (or (= (get v 0) "node") (fn? (at v 0)))) v
    (progn (oc-take f v) (add (two (tag v) (at v 0) (oc-origin v)) (node key)))))
(defun oc-forward ((dst node) (v node)) unit
  (when (or (= (get v 0) "node") (fn? (at v 0)))
    (fold (i 1 (size v)) (n 0) (push! dst (at v i)) 0)
    (progn0)))
(defun oc-merge ((dst node) (yes node) (no node)) unit
  (when (or (= (get dst 0) "node") (fn? (at dst 0)))
    (let ((a (oc-origin yes)) (b (oc-origin no)))
      (push! dst (if (same-node? a b) a (node "unknown"))))
    (fold (i 2 (size yes)) (n 0) (push! dst (at yes i)) 0)
    (fold (i 2 (size no)) (n 0) (push! dst (at no i)) 0)
    (progn0)))
; Both arms start at the same incoming state. A value moved on either
; path is unavailable after their join. Loop back-edges must preserve
; every owner live at entry, including outer bindings hidden by shadowing.
(defun oc-rewind ((f node) (count i64)) node
  (let ((before (oc-moves f)) (prefix (node "")))
    (fold (i 0 count) (n 0) (push! prefix (at before i)) 0)
    (set-at! (oc-state f) 0 prefix) before))
(defun oc-join ((f node) (arm node) (count i64)) unit
  (fold (i count (size arm)) (n 0)
    (unless (oc-has (oc-moves f) (at arm i)) (push! (oc-moves f) (at arm i))) 0)
  (progn0))
(defun oc-back-edge ((f node) (outer node) (count i64)) unit
  (when (> (size (oc-moves f)) count)
    (each outer (lambda ((binding node)) unit
      (let ((v (at binding 0)))
        (fold (i count (size (oc-moves f))) (n 0)
          (when (and (> (size v) 2) (same-node? (at v 2) (at (oc-moves f) i)))
            (error (cat "E_MOVE: loop moves outer binding: " (tag binding)))) 0)
        (progn0))))))
(defun oc-transfer ((f node) (x node)) node
  (arity x 1)
  (let ((v (expr f (at x 1))))
    (expect v (node "node"))
    (if (= (head x) "move!") (oc-take f v) (oc-access f v false))
    (two (tag v) (at v 0) (oc-origin v))))
(defun literal ((f node) (x node)) node
  (let* ((s (tag x)))
    (cond ((= s "\"") (arm-string f (get x 0)))
          ((= s "true") (arm-number f "bool" 1))
          ((= s "false") (arm-number f "bool" 0))
          ((= s "nil") (arm-number f "list" 0))
          ((integer? s) (arm-number f "i64" (integer s)))
          (else (let* ((binding (lookup (scope f) s)))
            (require (or (found binding) (symbol? s) (= (peek s 0) 64) (= s "result")) "E_SYNTAX: invalid literal")
            (unless (found binding) (error (cat "E_NAME: unbound variable " s)))
            (unless (= (size binding) 1) (error (cat "E_BORROW: view cannot escape: " s)))
            (oc-live f (at binding 0)) (oc-access f (at binding 0) false)
            (at binding 0))))))
; Clear temporary roots as soon as a discarded expression or lexical scope
; finishes. A returned value gets a slot outside the discarded interval.
(defun release ((f node) (base i64)) unit
  (if (< base (pos f))
    (progn (arm-clear f base)
      (line f (cat4 "clear(s+" (decimal base) "," (cat (decimal (- (pos f) base)) ");"))))
    (progn0)))
(defun sequence ((f node) (x node) (start i64) (tail node)) node
  (require (< start (size x)) "missing body")
  (fold (i start (- (size x) 1)) (unused 0)
    (let* ((base (pos f))) (script-where (at f 0) x (at x i)) (expr f (at x i)) (release f base) 0))
  (expr-at f (at x (- (size x) 1)) tail))
(defun branch ((f node) (x node) (tail node)) node
  (arity x 3)
  (let* ((test (expr f (at x 1))))
    (expect test (node "bool"))
    (line f (cat3 "if(" (tag test) ".n){"))
    (let* ((count (size (oc-moves f))) (skip (arm-test f test false)) (yes (expr-at f (at x 2) tail)) (out (fresh f (at yes 0))))
      (store f out (tag yes)) (arm-copy f out yes) (line f "}else{")
      (let* ((done (arm-hole f)) (patched (arm-here f skip))
             (moved (if (= count (size (oc-moves f))) (oc-moves f) (oc-rewind f count)))
             (no (expr-at f (at x 3) tail)))
        (unless (same-node? moved (oc-moves f)) (oc-join f moved count))
        (oc-merge out yes no)
        (expect no (at yes 0)) (store f out (tag no)) (arm-copy f out no) (arm-here f done) (line f "}") out))))
(defun cond-tree ((x node) (i i64)) node
  (require (< i (size x)) "cond needs else")
  (let* ((clause (at x i)) (body (one "(" (node "progn"))))
    (require (and (group? clause) (>= (size clause) 2)) "bad cond clause")
    (fold (j 1 (size clause)) (dst (share body)) (add dst (at clause j)))
    (if (= (+ i 1) (size x))
      (progn (require (= (head clause) "else") "cond needs else") body)
      (add (add (two "(" (node "if") (at clause 0)) body) (cond-tree x (+ i 1))))))
(defun bind-form ((f node) (x node) (serial bool) (tail node)) node
  (let* ((outer (scope f)) (inner (copy outer)) (pairs (at x 1)) (seen (node ""))
         (dest (fresh f (missing))) (base (pos f)))
    (require (group? pairs) "expected bindings")
    (each pairs (lambda ((pair node)) unit
      (require (and (group? pair) (= (size pair) 2)) "expected binding")
      (let* ((key (get pair 0)) (v (expr f (at pair 1))))
        (name-ok key)
        (require (or serial (not (found (lookup seen key)))) "duplicate binding")
        (put seen key)
        (push! inner (one key (oc-bind f key v)))
        (if serial (set-at! f 2 (share inner)) (progn0)))))
    (set-at! f 2 inner)
    (let* ((out (sequence f x 2 tail)))
      (store f dest (tag out)) (arm-copy f dest out) (set-at! dest 0 (at out 0))
      (oc-forward dest out)
      (release f base) (set-at! f 2 outer) dest)))

; Parallel reduction analysis. Only total scalar operations can enter a
; worker. In particular, a call through a closure may allocate or fail.
(defun scalar-op? ((op str)) bool
  (or (= op "if") (= op "+") (= op "-") (= op "*") (= op "=") (= op "/=")
      (= op "<") (= op "<=") (= op ">") (= op ">=") (= op "and") (= op "or")
      (= op "not") (= op "logand") (= op "logior") (= op "logxor")
      (= op "shl") (= op "shr") (= op "root20")))
(defun independent? ((x node) (acc str)) bool
  (cond ((not (group? x))
         (not (or (= (tag x) acc) (= (tag x) "\"") (= (tag x) "nil"))))
        ((or (= (head x) "let") (= (head x) "let*"))
         (and (safe-bindings? x acc) (independent? (at x 2) acc)))
        (else (and (scalar-op? (head x))
          (fold (i 1 (size x)) (ok true) (and ok (independent? (at x i) acc)))))))
(defun safe-bindings? ((x node) (acc str)) bool
  (and (= (size x) 3) (group? (at x 1))
    (fold (i 0 (size (at x 1))) (ok true)
      (let* ((pair (at (at x 1) i)))
        (and ok (group? pair) (= (size pair) 2) (not (= (head pair) acc))
             (independent? (at pair 1) acc))))))
(defun reduction ((body node) (acc str)) str
  (let* ((op (head body)))
    (cond
      ((or (= op "let") (= op "let*"))
        (if (safe-bindings? body acc) (reduction (at body 2) acc) ""))
      ((and (= (size body) 3)
         (or (= op "+") (= op "*") (= op "logand") (= op "logior") (= op "logxor"))
         (or (and (= (get body 1) acc) (independent? (at body 2) acc))
             (and (= (get body 2) acc) (independent? (at body 1) acc)))) op)
      (else ""))))
(defun scalar-scope? ((f node) (body node)) bool
  (fold (i 0 (size (scope f))) (safe true)
    (let* ((b (at (scope f) i)) (ty (get (at b 0) 0)))
      (and safe (or (= ty "i64") (= ty "bool") (not (mentions? body (tag b))))))))
(defun worker-code ((f node) (x node) (body node) (op str) (captures node)) str
  (let* ((m (at f 0)) (w (add (two "0" m (node "")) (node "")))
         (small (and (> (size m) 6) (same-node? body (at m 6))))
         (name (cat "reduce" (decimal (size (at m 3)))))
         (decl (cat3 "static void *" name "(void *ptr)"))
         (id (cond ((= op "*") "1") ((= op "logand") "-1") (else "0"))))
    (set-tag! m "parallel")
    (each (scope f) (lambda ((b node)) unit
      (if (mentions? body (tag b))
        (progn
          (local w (tag b) (one (cat3 (if small "w_num(task->env[" "task->env[") (decimal (size captures)) (if small "].n)" "]")) (at (at b 0) 0)))
          (push! captures (at b 0)))
        (progn0))))
    (local w (head (at x 1)) (one "idx" (node "i64")))
    (local w (head (at x 2)) (one "sum" (node "i64")))
    (line w (cat3 "V sum=num(" id ");"))
    (line w "for(V idx=num(task->lo); idx.n<task->hi; ++idx.n){")
    (let* ((step (expr w body)))
      (expect step (node "i64"))
      (line w (cat3 "sum=" (tag step) ";}")))
    (line w "task->value=sum.n; return NULL;}")
    (if small
      (let* ((lines (at w 1)))
        (fold (i 0 (size lines)) (n 0)
          (set-at! lines i (node (word-line (get lines i)))) 0)
        (progn0))
      (progn0))
    (put (at m 3) (cat4 decl (if small "{Task *task=ptr; W s[" "{Task *task=ptr; V s[") (tag w) (cat "]={0};\n" (join (at w 1) "\n"))))
    name))
(defun parallel-fold ((f node) (x node) (body node) (op str) (lo node) (hi node) (acc node)) unit
  (let* ((m (at f 0)) (jobs (get m 5)) (captures (node ""))
         (worker (worker-code f x body op captures))
         (combine (get (lookup (at m 0) op) 0)))
    (line f (cat4 "if(" (tag lo) ".n<" (cat (tag hi) ".n){")))
    (line f (cat4 "uint64_t len=(uint64_t)" (tag hi) ".n-(uint64_t)" (cat (tag lo) ".n;")))
    (line f (cat3 "Task tasks[" jobs (if (mentions? body "root20")
      "]; uint64_t limit=len/16384;" "]; uint64_t limit=len/262144;")))
    (line f (cat4 "unsigned n=limit<" jobs " ? (limit?limit:1) : " (cat jobs ";")))
    (line f (cat3 "const V *env=" (c-array captures) ";"))
    (line f (cat3 "uint64_t stride=len/n, start=(uint64_t)" (tag lo) ".n;"))
    (line f "for(unsigned j=0;j<n;++j){tasks[j].env=env;tasks[j].lo=start;")
    (line f (cat3 "tasks[j].hi=(j+1==n)?" (tag hi) ".n:(int64_t)(start+=stride);}"))
    (line f (cat3 "dispatch(" worker ",tasks,n);"))
    (line f (cat4 "for(unsigned j=0;j<n;++j)" (tag acc) "="
      (cat4 combine "(" (tag acc) ",num(tasks[j].value));}")))))
; A single direct append is the only read of the accumulator. No
; reference can escape into the suffix, including through a capture.
; Macros can introduce implicit uses, so leave those modules alone.
(defun fold-step ((f node) (x node) (start i64) (lo node) (i node) (acc node)) node
  (let ((name (head (at x 2))))
    (if (and (= (get acc 0) "str") (= (size x) (+ start 1))
             (= (size (at (at f 0) 4)) 0)
             (iv-arity (at x start) "cat" 2) (= (get (at x start) 1) name)
             (not (mentions? (at (at x start) 2) name)))
      (let ((suffix (expr f (at (at x start) 2))))
        (expect suffix (node "str"))
        (arm-prim-value f "str" "p_append" (add (add (two "" acc suffix) i) lo)))
      (sequence f x start (missing)))))
(defun fold-form ((f node) (x node)) node
  (let* ((range (at x 1)) (seed (at x 2)) (outer (scope f)))
    (require (and (group? range) (= (size range) 3) (group? seed) (= (size seed) 2)) "bad fold")
    (name-ok (head range)) (name-ok (head seed))
    (require (not (= (head seed) (head range))) "fold name collision")
    (let* ((lo (expr f (at range 1))) (hi (expr f (at range 2)))
           (init (expr f (at seed 1))) (ty (at init 0))
           (i (scalar f "i64" (tag lo))) (acc (value f ty (tag init)))
           (has-inv (and (> (size x) 3) (= (head (at x 3)) "invariant")))
           (start (if has-inv 4 3))
           ; A single chunk uses the same private, allocation-free frame.
           ; Keeping these temporaries off the GC stack lets Clang promote them.
           (op (if (and (not (arm? f)) (= (tag ty) "i64")
                        (= (size x) (+ start 1)) (scalar-scope? f (at x start)))
                   (reduction (at x start) (head seed)) "")))
      (expect lo (node "i64")) (expect hi (node "i64"))
      (oc-take f init)
      (set-at! f 2 (copy outer))
      (arm-copy f i lo) (arm-copy f acc init)
      (local f (head range) i) (local f (head seed) (oc-bind f (head seed) acc))
      (if has-inv (obligation f (at x 3) "bool" false) (progn0))
      (if (= op "")
        (progn
          (line f (cat4 "for(;" (tag i) ".n<" (cat4 (tag hi) ".n;" (tag i) ".n++){")))
          (when (and (ao-enabled f) (= (tag ty) "str")) (ao-byte-fold f x start i hi acc))
          (let* ((before (size (oc-moves f))) (begin (arm-mark f)) (end (arm-loop f i hi)) (step (fold-step f x start lo i acc)))
            (oc-take f step) (oc-back-edge f outer before)
            (expect step ty) (store f acc (tag step)) (arm-copy f acc step) (arm-next f i begin end)
            (when (and (ao-enabled f) (= (tag ty) "i64") (= (size x) (+ start 1)))
              (ao-fold f (at x start) i hi acc begin)))
          (line f "}") (set-at! f 2 outer))
        (progn (set-at! f 2 outer) (parallel-fold f x (at x start) op lo hi acc)))
      acc)))

(defun bool-chain ((f node) (x node) (all bool) (tail node)) node
  (let* ((out (arm-number f "bool" (if all 1 0))))
    (fold (i 1 (size x)) (dst (share out))
      (line f (cat4 "if(" (if all "" "!") (tag dst) ".n){"))
      (let* ((skip (arm-test f dst (not all)))
             (v (expr-at f (at x i) (if (= (+ i 1) (size x)) tail (missing)))))
        (expect v (node "bool")) (store f dst (tag v)) (arm-copy f dst v) (arm-here f skip))
      (line f "}") dst)
    out))

; Closure conversion. Generate an ordinary function for each lambda, with a
; hidden environment. Values in a capture vector are traced by the collector.
(defun c-array ((vs node)) str
  (if (= (size vs) 0) "NULL" (cat3 "(V[]){" (join vs ",") "}")))
; Conservative syntactic use test. A shadowed occurrence can keep an extra
; binding alive but an unused variable never needs a capture slot.
(defun mentions? ((x node) (key str)) bool
  (if (group? x)
    (fold (i 0 (size x)) (yes false) (or yes (mentions? (at x i) key)))
    (= (tag x) key)))
; A complete expression is a release point. A conditional or a loop
; counts as one use, including every arm and the back edge. A template
; can introduce a use not visible in the caller, so it keeps the scope.
; An unused explicit loan still locks its place for the entire body.
(defun oc-last-use ((m node) (x node) (loan bool)) i64
  (if (or (< (size x) 4) (> (size (at m 4)) 0)) 0
    (let* ((b (at x 1))
           (binding (if loan (share b) (if (= (size b) 1) (at b 0) (missing)))))
      (if (and (group? b) (group? binding) (= (size binding) 2)
               (or loan (let ((op (head (at binding 1))))
                          (or (= op "node") (= op "list") (= op "cons")))))
        (let ((key (head binding)))
          (fold (j 2 (size x)) (last 0)
            (if (mentions? (at x j) key) j last)))
        0))))
(defun oc-scoped-form ((f node) (x node) (tail node) (loan bool)) node
  (let* ((last (oc-last-use (at f 0) x loan)) (stop (+ 1 last)))
    (if (and (> last 0) (< stop (size x)))
      (let* ((prefix (fold (i 0 stop) (part (node "(")) (add part (at x i))))
             (base (pos f)))
        (expr f prefix)
        (release f base)
        (sequence f x stop tail))
      (if loan (borrow-form f x) (bind-form f x (= (head x) "let*") tail)))))
(defun borrow-form ((f node) (x node)) node
  (let* ((outer (scope f)) (b (at x 1)) (mut (= (head x) "with-borrow-mut")))
    (require (and (group? b) (= (size b) 2) (> (size x) 2)) "E_SYNTAX: expected (view owner) and body")
    (name-ok (head b))
    (let* ((dest (fresh f (missing))) (base (pos f)) (owner (expr f (at b 1))))
      (expect owner (node "node"))
      (oc-access f owner mut)
      (let ((v (arm-prim-value f "node" (if mut "p_exclusive" "p_shared") (one "" owner)))
            (previous (oc-loans f)))
        (push! v (oc-origin owner))
        (set-at! (oc-state f) 1 (add (copy previous)
          (two (if mut "write" "read") v (at b 0))))
        (set-at! f 2 (add (copy outer) (two (head b) v (node (if mut "write" "read")))))
        ; No tail transfer may skip the release. Copy the result out of
        ; the scratch interval before clearing the owner's root.
        (let ((returned (sequence f x 2 (missing))))
          (set-at! dest 0 (at returned 0))
          (store f dest (tag returned)) (arm-copy f dest returned)
          (arm-prim-value f "unit" "p_unborrow" (one "" v))
          (set-at! (oc-state f) 1 previous)
          (oc-forward dest returned)
          (release f base) (set-at! f 2 outer) dest)))))
(defun lambda-form ((f node) (x node)) node
  (let* ((m (at f 0)) (ps (at x 1)) (sig (signature ps (at x 2)))
         (name (cat "lambda" (decimal (size (at m 2))))) (captures (node "")) (bindings (node "")))
    (check-type sig)
    (each (scope f) (lambda ((b node)) unit
      (if (or (> (size (at m 4)) 0) (mentions? x (tag b)))
        (progn (require (= (size b) 1) "E_BORROW: closure cannot capture a view")
               (oc-live f (at b 0)) (oc-access f (at b 0) true)
               (push! bindings (share b)) (push! captures (at b 0)))
        (progn0))))
    (emit-function m name ps (at x 2) x 3 bindings)
    ; A stored closure takes its lexical captures. A directly invoked
    ; callback borrows them for the call. The environment remains rooted.
    (let ((out (arm-call f (value f sig (cat4 "closure(" name "," (cat4 (decimal (size captures)) "," (c-array captures) ")")))
                        "closure" name captures)))
      (push! out (node "closure"))
      (each captures (lambda ((v node)) unit
        (fold (i 2 (size v)) (k 0) (push! out (at v i)) 0) (progn0)))
      out)))
(defun node-writer? ((op str)) bool
  (or (= op "push!") (= op "set-at!") (= op "set-tag!")))
(defun node-reader? ((op str)) bool
  (or (= op "size") (= op "tag") (= op "at") (= op "join")))
; A view can only occupy the receiver position of a known primitive.
; It cannot be returned, stored, passed through user code or rebound.
(defun receiver ((f node) (write bool) (x node)) node
  (let ((b (if (group? x) (missing) (lookup (scope f) (tag x)))))
    (if (= (size b) 2)
      (progn
        (require (or (not write) (= (get b 1) "write"))
                 "E_BORROW: shared view cannot mutate its owner")
        (at b 0))
      (expr f x))))
; Module-local call summaries. An entry holds the possible result
; parameters and one access mask per formal. Recursion, open calls and
; templates cannot justify a shorter lifetime or fewer checks.
(defun oc-summary ((m node) (binding node)) node
  (let* ((key (tag binding)) (old (named-lookup (at m 13) key)))
    (if (found old) old
      (let* ((d (at binding 2)) (row (one key (missing))))
        (each (at d 2) (lambda ((p node)) unit (push! row (missing))))
        (name-insert (at m 13) (share row)) row))))
; Low bits read the label and child array respectively. Bits 2 and 3
; modify those places. Bit 4 means an unknown access or escaping use.
; An argument to an ordinary helper inherits the callee's footprint.
(defun oc-uses ((m node) (x node) (name str) (depth i64)) i64
  (let* ((op (head x)) (callee (if (group? x) (named-lookup (at m 7) op) (missing))))
    (cond
      ((not (group? x)) (if (= (tag x) name) 16 0))
      ((or (= op "lambda") (= op "funcall") (= op "at") (= op "join")
           (= op "run-process") (= op "with-borrow") (= op "with-borrow-mut")) 16)
      (else
        (fold (i 1 (size x)) (bits 0)
          (let ((arg (at x i)))
            (logior bits
              (cond
                ((and (not (group? arg)) (= (tag arg) name))
                 (cond
                   ((= (size callee) 3) (oc-parameter m callee (- i 1) (+ depth 1)))
                   ((or (/= i 1) (/= (size callee) 2)) 16)
                   ((= op "tag") 1) ((= op "size") 2)
                   ((= op "set-tag!") 4)
                   ((or (= op "push!") (= op "set-at!")) 8)
                   (else 16)))
                ; Binding lists contain names in operator position.
                ((and (or (= op "let") (= op "let*") (= op "fold"))
                      (or (= i 1) (and (= op "fold") (= i 2))) (mentions? arg name)) 16)
                (else (oc-uses m arg name depth))))))))))
(defun oc-parameter ((m node) (binding node) (i i64) (depth i64)) i64
  (if (or (> depth 16) (/= (size binding) 3) (> (size (at m 4)) 0)
          (found (lookup (at m 1) "size")) (>= i (size (at (at binding 2) 2)))) 16
    (let* ((slot (at (oc-summary m binding) (+ i 1))) (d (at binding 2)))
      (unless (found slot)
        (move slot 16)
        (let ((name (head (at (at d 2) i))))
          (move slot (fold (j 4 (size d)) (mask 0)
                        (logior mask (oc-uses m (at d j) name depth))))))
      (pos slot))))
(defun oc-mode ((f node) (binding node) (i i64)) i64
  (let ((mask (oc-parameter (at f 0) binding i 0)))
    (cond ((>= mask 16) 2) ((>= mask 4) 1) (else 0))))
(defun oc-conflict ((a i64) (b i64)) bool
  (if (or (>= a 16) (>= b 16))
    (or (and (>= a 4) (< a 16)) (and (>= b 4) (< b 16)))
    (let ((aw (shr a 2)) (bw (shr b 2)))
      (or (/= (logand aw (logior b bw)) 0)
          (/= (logand bw (logior a aw)) 0)))))
; A negative result means opaque. Zero denotes a fresh allocation.
; Multiple possible return parameters are a may-set, never a proof
; that only the branch taken by a particular caller can return.
(defun oc-result-sources ((m node) (binding node) (depth i64)) i64
  (if (or (> depth 16) (/= (size binding) 3) (> (size (at m 4)) 0)) -1
    (let* ((slot (at (oc-summary m binding) 0)) (d (at binding 2)))
      (unless (found slot)
        (move slot -1)
        (when (and (> (size d) 4) (<= (size (at d 2)) 62))
          (move slot (oc-result-expr m (at d 2) (at d (- (size d) 1)) depth))))
      (pos slot))))
(defun oc-result-expr ((m node) (ps node) (x node) (depth i64)) i64
  (let ((op (head x)))
    (cond
      ((not (group? x))
       (fold (i 0 (size ps)) (bits -1)
         (if (= (head (at ps i)) (tag x)) (shl 1 i) bits)))
      ((and (or (= op "share") (= op "move!")) (= (size x) 2))
       (oc-result-expr m ps (at x 1) depth))
      ((and (= op "if") (= (size x) 4))
       (logior (oc-result-expr m ps (at x 2) depth) (oc-result-expr m ps (at x 3) depth)))
      ((and (= op "progn") (> (size x) 1))
       (oc-result-expr m ps (at x (- (size x) 1)) depth))
      ((= op "node") 0)
      (else
        (let* ((fn (named-lookup (at m 7) op)) (sources (oc-result-sources m fn (+ depth 1))))
          (if (or (< sources 0) (/= (size x) (+ 1 (size (at (at fn 2) 2))))) -1
            (fold (i 1 (size x)) (bits 0)
              (if (= (logand sources (shl 1 (- i 1))) 0) bits
                (logior bits (oc-result-expr m ps (at x i) depth))))))))))
(defun oc-argument ((f node) (x node) (i i64) (arg0 node)) node
  (let* ((binding (named-lookup (at (at f 0) 7) (head x)))
         (mode (oc-mode f binding i)))
    (require (< mode 2) "E_BORROW: helper may store or forward a borrowed node")
    (let ((v (receiver f (= mode 1) arg0)))
      (oc-access f v (= mode 1)) v)))
(defun oc-check-call ((f node) (binding node) (args node)) unit
  (fold (i 0 (size args)) (n 0)
    (let ((v (at args i)))
      (oc-live f v)
      (when (and (> (size (oc-loans f)) 0) (fn? (at v 0)))
        (error "E_BORROW: callback may access a borrowed node"))
      (when (= (get v 0) "node")
        (fold (j 0 i) (k 0)
          (let ((u (at args j)))
            (when (and (= (get u 0) "node")
                       (oc-origin-pair (oc-origin u) (oc-origin v) false)
                       (oc-conflict (oc-parameter (at f 0) binding i 0)
                                    (oc-parameter (at f 0) binding j 0)))
              (error (cat "E_BORROW: aliased mutable arguments to " (tag binding)))) 0))
        (progn0)) 0))
  (progn0))
; A direct return of a formal transfers that argument's ownership to
; the destination. Explicit sharing on either side retains an alias.
(defun oc-return ((m node) (binding node) (args node) (dst node)) unit
  (when (= (get dst 0) "node")
    (let* ((d (at binding 2)) (last (get d (- (size d) 1))))
      (fold (i 0 (size args)) (n 0)
        (when (= (head (at (at d 2) i)) last) (oc-forward dst (at args i))) 0)
      ; A returned alias preserves identity but does not invent a move.
      (when (= (size dst) 1)
        (let ((bits (oc-result-sources m binding 0)))
          (cond ((= bits 0) (push! dst (node "fresh")))
                ((> bits 0)
                 (let ((sources (node "sources")))
                   (fold (i 0 (size args)) (n 0)
                     (unless (= (logand bits (shl 1 i)) 0)
                       (oc-add-source sources (oc-origin (at args i)))) 0)
                   (push! dst (if (= (size sources) 1) (at sources 0) sources))))
                (else (progn0))))))))
(defun call-args ((f node) (x node) (start i64) (types node) (prim bool)) node
  (let* ((vs (node "")))
    (unless (= (- (size x) start) (size types)) (error (cat "E_ARITY: wrong arity for " (head x))))
    (fold (i 0 (size types)) (dst (share vs))
      (let* ((a (at x (+ i start)))
             (v (cond ((and prim (= i 0) (or (node-writer? (head x)) (node-reader? (head x))))
                       (receiver f (node-writer? (head x)) a))
                      ((and (not prim) (= start 1) (> (size (oc-loans f)) 0) (= (get types i) "node"))
                       (oc-argument f x i a))
                      (else (expr f a)))))
        (expect v (at types i)) (add dst v))) vs))
(defun invoke ((f node) (x node)) node
  (let* ((fnval (expr f (at x 1))) (sig (at fnval 0)) (v (tag fnval)))
    (require (= (head sig) "fn") "funcall requires a closure")
    (require (= (size (oc-loans f)) 0) "E_BORROW: indirect call may access a borrowed node")
    (let* ((args (call-args f x 2 (at sig 1) false)))
      (arm-call f (value f (at sig 2) (cat4 v ".o->code(" v (cat3 "," (c-array args) ")")))
                "indirect" v args))))
(defun equal-form ((f node) (x node)) node
  (arity x 2)
  (let* ((a (expr f (at x 1))) (b (expr f (at x 2))) (ty (at a 0))
         (op (if (= (tag ty) "str") "p_streq(" "p_eq(")))
    (require (or (= (tag ty) "str") (= (tag ty) "bool") (= (tag ty) "i64")) "bad equality type")
    (expect b ty)
    (let* ((rhs (cat4 op (tag a) "," (cat (tag b) ")"))))
      (let ((dst (scalar f "bool" (if (= (head x) "=") rhs (cat3 "p_not(" rhs ")")))))
        (when (arm? f)
          (arm-primitive f dst (if (= (tag ty) "str") "p_streq" "p_eq") (two "" a b))
          (when (= (head x) "/=") (arm-primitive f dst "p_not" (one "" dst))))
        dst))))
(defun output ((f node) (v node)) node
  (oc-access f v false)
  (let* ((ty (tag (at v 0)))
         (op (cond ((= ty "str") "print") ((= ty "i64") "showint")
                   ((= ty "list") "showlist") ((= ty "bool") "showbool")
                   ((= ty "unit") "showunit") ((= ty "node") "shownode") (else "showfn"))))
    (arm-prim-value f "unit" (cat "p_" op) (one "" v))))
; Keep declaration order inside buckets. Hashes only select a bucket,
; never decide equality. Bound the index even for untrusted input.
(defun name-bucket ((table node) (key str)) node
  (let ((mask (- (size table) 1)))
    (at table (fold (i 0 (bytes key)) (h 0)
                (logand (+ (* h 65599) (byte-at key i)) mask)))))
; Size the bucket array for small function-local symbol sets. Hashes still
; select buckets only; name equality and insertion order remain unchanged.
(defun name-table ((n i64)) node
  (let ((capacity (cond ((<= n 4) 8) ((<= n 8) 16) ((<= n 16) 32)
                        ((<= n 32) 64) ((<= n 64) 128) ((<= n 256) 256)
                        ((<= n 2048) 1024) ((<= n 8192) 4096) (else 16384))))
    (fold (i 0 capacity) (t (node "")) (add t (node "")))))
(defun name-insert ((table node) (b node)) unit
  (push! (name-bucket table (tag b)) b))
(defun name-index ((keys node)) node
  (let ((table (name-table (size keys))))
    (each keys (lambda ((b node)) unit (name-insert table b)))
    table))
(defun named-lookup ((table node) (key str)) node (lookup (name-bucket table key) key))
; The caller's argument vector is neither owned nor traced by this frame.
; Stage all arguments before changing a, including bare parameter references.
; A private suffix of s holds the next iteration's roots across allocations.
(defun self-jump ((f node) (x node) (tail node)) node
  (let* ((binding (named-lookup (at (at f 0) 7) (head x))) (sig (at binding 1))
         (args (call-args f x 1 (at sig 1) false)) (staged (node "")))
    (oc-check-call f binding args)
    (each args (lambda ((v node)) unit
      (let ((tmp (value f (at v 0) (tag v))))
        (arm-copy f tmp v) (push! staged tmp))))
    (line f "a=next;")
    (put tail (decimal (arm-mark f)))
    (when (arm? f) (arm-word f 0) (arm-word f 0))
    (fold (i 0 (size staged)) (n 0)
      (let ((dst (node (cat3 "a[" (decimal i) "]"))) (v (at staged i)))
        (store f dst (tag v)) (arm-copy f dst v) 0))
    (release f 0)
    (line f "goto tail;") (arm-back f (pos (at tail 0)))
    ; Unreachable, but enclosing joins still need a typed location.
    (fresh f (at sig 2))))

(defun ordinary ((f node) (x node) (explicit bool)) node
  (let* ((m (at f 0)) (op (head x)) (binding (named-lookup (at m 7) op)))
    (require (/= op "\"") "E_SYNTAX: expected operator")
    (unless (found binding) (error (cat "E_NAME: unknown function " op)))
    ; Check the resolved operation after macro expansion, including in
    ; unused functions, lambdas and unreachable branches.
    (when (and (= (tag (at m 0)) "safe") (= (size binding) 2)
               (or (begins op "native-") (= op "run-process") (= op "console")
                   (= op "diagnostic-at") (= op "z3-query") (= op "probe-z3")))
      (error (cat "E_EFFECT: unavailable in --safe mode: " op)))
    ; Authority covers one resolved primitive. Arguments start fresh.
    (let ((raw (and (= (size binding) 2)
                   (or (= op "native-run") (= op "native-build")
                       (= op "native-assemble") (= op "native-step")))))
      (require (= explicit raw)
        (if raw (cat "E_EFFECT: use (unsafe ...) around " op)
                "E_EFFECT: unsafe expects a direct native operation")))
    (let* ((sig (at binding 1)) (prim (= (size binding) 2)) (args (call-args f x 1 (at sig 1) prim))
           (params (if prim (join args ",") (cat "num(0)," (c-array args)))))
      (unless prim (oc-check-call f binding args))
      (when (and prim (or (= op "push!") (= op "set-at!")))
        (oc-take f (at args (- (size args) 1)))
        (oc-live f (at args 0)))
      (when (> (size (oc-loans f)) 0)
        (cond ((and prim (node-writer? op)) (oc-access f (at args 0) true))
              ((and prim (or (node-reader? op) (= op "run-process")))
               (oc-access f (at args 0) false)
               (when (or (= op "join") (= op "run-process"))
                 (require (not (found (lookup (oc-loans f) "write"))) "E_BORROW: indirect child read during exclusive borrow")))
              (else (progn0))))
      (let ((dst (value f (at sig 2) (cat4 (get binding 0) "(" params ")"))))
        (when (and prim (= op "node")) (push! dst (node "fresh")))
        (if prim
          (progn (arm-primitive f dst (get binding 0) args) dst)
          (progn (oc-return m binding args dst) (arm-call f dst "direct" (get binding 0) args)))))))

(defun arithmetic ((f node) (x node)) node
  (let* ((mul (= (head x) "*")) (op (if mul "p_mul(" "p_add(")))
    ; Keep the canonical translation for validation. The native path
    ; can copy the first scalar instead of adding zero or multiplying by one.
    (fold (i 1 (size x)) (a (if (and (arm? f) (> (size x) 1))
                                (scalar f "i64" (if mul "num(1)" "num(0)"))
                                (arm-number f "i64" (if mul 1 0))))
      (let* ((b (expr f (at x i))))
        (expect b (node "i64"))
        (let ((dst (scalar f "i64" (cat4 op (tag a) "," (cat (tag b) ")")))))
          (when (arm? f)
            (if (= i 1) (arm-copy f dst b)
              (arm-primitive f dst (if mul "p_mul" "p_add") (two "" a b)))) dst)))))
(defun list-form ((f node) (x node) (start i64) (quoted bool)) node
  (let* ((elems (node "")))
    (require (group? x) "quote expects an integer list")
    (fold (i start (size x)) (vs (share elems))
      (require (or (not quoted) (integer? (get x i))) "quoted lists contain integers")
      (let* ((v (expr f (at x i)))) (expect v (node "i64")) (add vs v)))
    (fold (i 0 (size elems)) (xs (arm-number f "list" 0))
      (arm-prim-value f "list" "p_cons" (two "" (at elems (- (- (size elems) i) 1)) xs)))))
(defun guard-form ((f node) (x node) (tail node)) node
  (let* ((test (expr f (at x 1))))
    (expect test (node "bool"))
    (line f (cat4 "if(" (if (= (head x) "unless") "!" "") (tag test) ".n){"))
    (let ((skip (arm-test f test (= (head x) "unless")))) (sequence f x 2 tail) (arm-here f skip)) (line f "}") (arm-number f "unit" 0)))

; Contract expressions can read heap state. Safety of partial reads is a proof obligation.
(defun total ((x node) (callbacks bool)) unit
  (if (and (group? x) (> (size x) 0))
    (let* ((op (head x)))
      (cond ((or (= op "let") (= op "let*"))
             (each (at x 1) (lambda ((b node)) unit (total (at b 1) callbacks)))
             (fold (i 2 (size x)) (dummy 0) (total (at x i) callbacks) 0) (progn0))
            ((= op "cond") (total (cond-tree x 1) callbacks))
            (else
              (require (or (and callbacks (= op "funcall")) (scalar-op? op)
                           (= op "progn") (= op "length") (= op "endp") (= op "implies")
                           (= op "tag") (= op "size") (= op "at") (= op "same-node?") (= op "argc")
                           (= op "integer") (= op "integer?") (= op "bytes")
                           (= op "cat") (= op "decimal") (= op "slice") (= op "byte-at"))
                (cat "E_EFFECT: invalid contract operator " op))
              (fold (i 1 (size x)) (dummy 0) (total (at x i) callbacks) 0)
              (progn0))))
    (progn0)))
(defun check-observer ((f node) (x node) (callbacks bool)) unit
  (let* ((m (at f 0)))
    (require (not (and (mentions? x "size")
        (or (found (lookup (at m 1) "size")) (found (lookup (at m 4) "size")))))
      "E_EFFECT: shadowed size in observation"))
  (total x callbacks))
(defun obligation ((f node) (clause node) (ty str) (runtime bool)) unit
  (arity clause 1)
  (check-observer f (at clause 1) (= (head clause) "ensures"))
  ; Typecheck proof-only expressions in a detached statement buffer.
  (let* ((scratch (add (two (tag f) (at f 0) (node "")) (scope f))))
    (let* ((v (expr (if runtime f scratch) (at clause 1))))
    (expect v (node ty))
    (when runtime (arm-guard f v (= (head clause) "requires")))
    (if runtime (line f (cat4 "if(!" (tag v) ".n)LP_FAIL(" (cat (c-string (cat (head clause) " failed")) ");")))
      (progn0)))))
(defun clause? ((op str)) bool
  (or (= op "requires") (= op "ensures") (= op "decreases") (= op "emits")))
(defun body-value ((f node) (x node) (start i64) (tail node)) node
  (let* ((cursor (node (decimal start))) (seen (node "")))
    (while (and (< (pos cursor) (size x)) (clause? (head (at x (pos cursor)))))
      (let* ((c (at x (pos cursor))) (op (head c)))
        (require (not (found (lookup seen op))) "duplicate contract clause")
        (push! seen (one op c))
        (cond ((= op "requires") (obligation f c "bool" true))
              ((= op "decreases") (obligation f c "i64" false))
              ((= op "emits") (obligation f c "str" false))
              (else (progn0)))
        (move cursor (+ (pos cursor) 1))))
    (let* ((post (lookup seen "ensures"))
           (v (sequence f x (pos cursor) (if (found post) (missing) tail))))
      (if (found post)
        (progn (local f "result" v) (obligation f (at post 0) "bool" true))
        (progn0))
      v)))

; Templates are data. Replace unquoted formals with syntax, never by
; evaluating host code. Reserve '@' so generated names cannot collide.
(defun reserved? ((s str)) bool
  (or (= s "move!") (= s "share") (= s "with-borrow") (= s "with-borrow-mut") (= s "unsafe")
      (= s "defun") (= s "defthm") (= s "defmacro") (= s "defrewrite") (= s "if") (= s "let")
      (= s "let*") (= s "cond") (= s "when") (= s "unless") (= s "progn")
      (= s "fold") (= s "while") (= s "lambda") (= s "function") (= s "funcall") (= s "list")
      (= s "implies") (= s "and") (= s "or") (= s "requires") (= s "ensures")
      (= s "decreases") (= s "invariant") (= s "print") (= s "quote")
      (sx-form? s) (= s "unquote") (= s "unquote-splicing")))
(defun index-library ((m node) (n i64)) unit
  (let ((table (name-table n)))
    (each (at m 0) (lambda ((b node)) unit (name-insert table b)))
    (push! m table)))
(defun available ((m node) (key str)) unit
  (name-ok key)
  (require (not (or (reserved? key) (if (= key "size")
                  (found (lookup (at m 1) key))
                  (found (named-lookup (at m 7) key))) (found (lookup (at m 4) key))))
    (cat "duplicate or reserved definition " key)))
(defun sx-step ((budget node)) unit
  (move budget (+ (pos budget) 1))
  (require (< (pos budget) 100000) "E_LIMIT: macro expansion limit exceeded"))
(defun sx-fresh ((budget node)) node
  (sx-step budget) (node (cat "@syntax-" (tag budget))))
(defun sx-call ((op str) (x node)) node (two "(" (node op) x))
(defun sx-pair ((op str) (x node) (y node)) node (add (sx-call op x) y))
(defun sx-string ((s str)) node (one "\"" (node s)))
(defun sx-let ((name node) (value node)) node
  (sx-call "let" (one "(" (two "(" name value))))
(defun sx-depth ((op str) (depth i64)) i64
  (cond ((= op "quasiquote") (+ depth 1))
        ((or (= op "unquote") (= op "unquote-splicing")) (- depth 1))
        (else depth)))
(defun declare-macro ((m node) (x node)) unit
  (arity x 3)
  (let* ((key (get x 1)) (ps (at x 2)) (template (at x 3)) (env (node "")))
    (available m key)
    (require (and (group? ps) (= (head template) "quasiquote")) "expected a macro template")
    (arity template 1)
    (fold (i 0 (size ps)) (k 0)
      (let ((p (get ps i)))
        (if (= p "&rest")
          (require (and (= (+ i 2) (size ps)) (/= (get ps (+ i 1)) "&rest")) "invalid &rest parameter")
          (progn
            (name-ok p)
            (require (not (found (lookup env p))) "duplicate macro parameter")
            (push! env (one p (node "("))))) 0))
    (substitute (at template 1) env "@" (node "0") 1)
    (push! (at m 4) (two key ps (at template 1)))))
(defun sx-argument ((x node) (env node)) node
  (arity x 1)
  (let ((b (lookup env (get x 1))))
    (require (found b) "unknown macro parameter") (at b 0)))
(defun substitute ((x node) (env node) (prefix str) (budget node) (depth i64)) node
  (sx-step budget)
  (let ((op (head x)))
    (cond ((and (= depth 1) (= op "unquote")) (sx-argument x env))
          ((and (= depth 1) (= op "unquote-splicing")) (fail "splice needs a surrounding list"))
          ((group? x)
           (let ((out (node "(")) (level (sx-depth op depth)))
             (when (/= depth level) (arity x 1))
             (each x (lambda ((part node)) unit
               (if (and (= level 1) (= (head part) "unquote-splicing"))
                 (let ((items (sx-argument part env)))
                   (require (group? items) "splice needs a list")
                   (each items (lambda ((item node)) unit (sx-step budget) (push! out item))))
                 (push! out (substitute part env prefix budget level)))))
             out))
          ((and (> (bytes (tag x)) 2) (= (slice (tag x) 0 2) "#:"))
           (node (cat prefix (slice (tag x) 2 (bytes (tag x))))))
          (else x))))
(defun expand-form ((m node) (x node) (macro node)) node
  (let* ((ps (at macro 0)) (env (node "")) (n (size ps))
         (rest (and (>= n 2) (= (get ps (- n 2)) "&rest"))) (fixed (if rest (- n 2) n))
         (budget (at m 4)) (prefix (cat3 "@" (tag budget) "-")))
    (if rest (require (> (size x) fixed) "missing macro argument") (arity x fixed))
    (fold (i 0 fixed) (bindings (share env))
      (add bindings (one (get ps i) (at x (+ i 1)))))
    (when rest
      (push! env (one (get ps (- n 1))
        (fold (i (+ fixed 1) (size x)) (items (node "(")) (add items (at x i))))))
    (substitute (at macro 1) env prefix budget 1)))

; Lower syntax constructors to ordinary typed operations. Splices take
; one snapshot of their source length and share its children in order.
(defun sx-splice ((dst node) (value node) (budget node)) node
  (let* ((src (sx-fresh budget)) (idx (sx-fresh budget)) (acc (sx-fresh budget))
         (len (sx-fresh budget)) (base (sx-fresh budget))
         (range (add (two "(" idx (node "0")) len))
         (loop (sx-pair "fold" range (two "(" acc (node "0"))))
         (inv (sx-call "and" (sx-call "not" (sx-pair "same-node?" src dst)))))
    ; The prover forgets mutable node lengths across iterations. Establish
    ; them at entry and prove them again after every append.
    (push! inv (sx-pair "=" (sx-call "size" src) len))
    (push! inv (sx-pair "=" (sx-call "size" dst) (sx-pair "+" base idx)))
    (push! loop (sx-call "invariant" inv))
    (push! loop (sx-pair "push!" dst (sx-pair "at" src idx)))
    (add (sx-let src (sx-call "share" value))
         (add (sx-let len (sx-call "size" src))
              (add (sx-let base (sx-call "size" dst)) (add loop acc))))))
(defun sx-tree ((x node) (budget node) (depth i64)) node
  (sx-step budget)
  (let ((op (head x)))
    (cond
      ((and (= depth 1) (= op "unquote")) (arity x 1) (sx-call "share" (at x 1)))
      ((and (= depth 1) (= op "unquote-splicing")) (fail "splice needs a surrounding list"))
      ((or (group? x) (= (tag x) "\""))
       (let* ((dst (sx-fresh budget)) (body (sx-let dst (sx-call "node" (sx-string (tag x)))))
              (level (sx-depth op depth)))
         (when (/= depth level) (arity x 1))
         (each x (lambda ((part node)) unit
           (push! body
             (cond ((not (group? x)) (sx-pair "push!" dst (sx-call "node" x)))
                   ((and (= level 1) (= (head part) "unquote-splicing"))
                    (arity part 1) (sx-splice dst (at part 1) budget))
                   (else (sx-pair "push!" dst (sx-tree part budget level)))))))
         (add body dst)))
      (else (sx-call "node" (sx-string (tag x)))))))
(defun sx-box ((x node) (budget node)) node
  (arity x 2)
  (let ((ty (get x 1)) (v (at x 2)))
    (cond ((= ty "i64") (sx-call "node" (sx-call "decimal" v)))
          ((= ty "bool") (sx-call "node" (add (sx-pair "if" v (sx-string "true")) (sx-string "false"))))
          ((= ty "str")
           (let ((dst (sx-fresh budget)))
             (add (add (sx-let dst (sx-call "node" (sx-string "\"")))
                       (sx-pair "push!" dst (sx-call "node" v))) dst)))
          ((= ty "node") (sx-call "share" v))
          (else (fail (cat "unknown sexp type " ty))))))
; Tests run left to right. Check the parent before any child access,
; and delay decoding captures until every test in the clause succeeded.
(defun sx-shape ((tests node) (v node) (key str) (n i64)) unit
  (push! tests (sx-pair "=" (sx-call "tag" v) (sx-string key)))
  (push! tests (sx-pair "=" (sx-call "size" v) (iv-num n))))
(defun sx-capture ((p node) (v node) (tests node) (bindings node)) unit
  (arity p 2)
  (let ((name (get p 1)) (ty (get p 2)) (key (sx-call "tag" v)))
    (name-ok name)
    (require (not (fold (i 0 (size bindings)) (dup false)
                    (or dup (= (head (at bindings i)) name)))) "duplicate pattern variable")
    (push! bindings (two "(" (node name)
      (cond ((= ty "node") (sx-call "share" v))
            ((= ty "str")
             (sx-shape tests v "\"" 1)
             (let ((inner (sx-pair "at" v (node "0"))))
               (push! tests (sx-pair "=" (sx-call "size" inner) (node "0")))
               (sx-call "tag" inner)))
            ((= ty "i64")
             (push! tests (sx-pair "=" (sx-call "size" v) (node "0")))
             (push! tests (sx-call "integer?" key)) (sx-call "integer" key))
            ((= ty "bool")
             (push! tests (sx-pair "=" (sx-call "size" v) (node "0")))
             (let ((yes (sx-pair "=" key (sx-string "true"))))
               (push! tests (sx-pair "or" yes (sx-pair "=" key (sx-string "false")))) yes))
            (else (fail (cat "unknown pattern type " ty))))))))
(defun sx-pattern ((p node) (v node) (tests node) (bindings node) (budget node)) unit
  (sx-step budget)
  (cond ((= (tag p) "_") (progn0))
        ((= (tag p) "\"")
         (sx-shape tests v "\"" 1)
         (sx-shape tests (sx-pair "at" v (node "0")) (get p 0) 0))
        ((= (head p) "?") (sx-capture p v tests bindings))
        (else
         (sx-shape tests v (tag p) (size p))
         (fold (i 0 (size p)) (k 0)
           (sx-pattern (at p i) (sx-pair "at" v (iv-num i)) tests bindings budget) 0)
         (progn0))))
(defun sx-match ((x node) (budget node)) node
  (require (>= (size x) 3) "match-node needs a value and else")
  (let ((v (sx-fresh budget)) (cases (one "(" (node "cond"))))
    (fold (i 2 (size x)) (k 0)
      (let* ((cl (at x i)) (tests (sx-call "and" (node "true"))) (bindings (node "(")))
        (require (and (group? cl) (>= (size cl) 2)) "invalid match-node clause")
        (if (= (+ i 1) (size x))
          (progn (require (= (head cl) "else") "match-node needs final else") (push! cases cl))
          (progn
            (require (/= (head cl) "else") "else must be last")
            (sx-pattern (at cl 0) v tests bindings budget)
            (push! cases (two "(" tests
              (fold (j 1 (size cl)) (body (sx-call "let" bindings)) (add body (at cl j))))))) 0))
    (add (sx-let v (sx-call "share" (at x 1))) cases)))
(defun sx-form? ((op str)) bool
  (or (= op "match-node") (= op "sexp") (= op "quasiquote")))
(defun sx-expand ((m node) (x node)) node
  (let ((budget (at m 4)))
    (cond ((= (head x) "match-node") (sx-match x budget))
          ((= (head x) "sexp") (sx-box x budget))
          (else (arity x 1) (sx-tree (at x 1) budget 1)))))

; Keep the translation kernel on core syntax. Expand surface forms before
; optimization, then validate the exact serialized expansion on both targets.
(defun sx-needed? ((x node)) bool
  (and (group? x)
    (or (sx-form? (head x)) (= (head x) "unquote-splicing")
        (fold (i 0 (size x)) (yes false) (or yes (sx-needed? (at x i)))))))
; Fixed-arity templates still have independent expansion in the kernel.
(defun sx-surface? ((x node)) bool
  (if (and (= (head x) "defmacro") (= (size x) 4) (= (head (at x 3)) "quasiquote")
           (= (size (at x 3)) 2))
    (or (mentions? (at x 2) "&rest") (sx-needed? (at (at x 3) 1)))
    (sx-needed? x)))
(defun sx-body ((m node) (x node) (start i64)) node
  (require (group? x) "expected a list")
  (fold (i 0 (size x)) (out (node "("))
    (add out (if (< i start) (at x i) (sx-lower m (at x i))))))
(defun sx-lower ((m node) (x node)) node
  (let* ((op (head x)) (macro (lookup (at m 4) op)))
    (cond
      ((or (not (group? x)) (= op "quote") (= op "function") (= op "defmacro")) x)
      ((found macro) (sx-lower m (expand-form m x macro)))
      ((sx-form? op) (sx-lower m (sx-expand m x)))
      ((= op "defun") (sx-body m x 4))
      ((or (= op "defthm") (= op "lambda")) (sx-body m x 3))
      ((= op "cond")
       (fold (i 1 (size x)) (out (one "(" (node "cond"))) (add out (sx-body m (at x i) 0))))
      ((or (= op "let") (= op "let*"))
       (let ((out (sx-body m x 2)) (pairs (at x 1)))
         (require (group? pairs) "expected bindings")
         (set-at! out 1 (fold (i 0 (size pairs)) (bs (node "(")) (add bs (sx-body m (at pairs i) 1))))
         out))
      ((or (= op "fold") (= op "with-borrow") (= op "with-borrow-mut"))
       (let* ((start (if (= op "fold") 3 2)) (out (sx-body m x start)))
         (fold (i 1 start) (k 0) (set-at! out i (sx-body m (at x i) 1)) 0) out))
      (else (sx-body m x 1)))))
(defun sx-module ((forms node) (lines node)) node
  (let* ((m (add (add (two "" (library) (node "")) (node "")) (node "")))
         (prefix (node "syntax-local-")) (source (repl-source forms)))
    (while (repl-contains source (tag prefix)) (set-tag! prefix (cat (tag prefix) "x")))
    (push! m (node "0")) (push! m (missing)) (push! m (missing))
    (index-library m (size forms))
    (each-form forms lines (lambda ((x node)) unit
      (when (= (head x) "defmacro") (declare-macro m x))))
    (fold (i 0 (size forms)) (out (node "("))
      (let ((x (at forms i)))
        (form-where lines x i)
        (when (= (head x) "defun") (available m (get x 1)))
        (unless (= (head x) "defmacro")
          (let ((y (ri-expanded (sx-lower m x) (tag prefix))))
            (require (or (repl-definition? x) (not (repl-definition? y))) "macro expanded to definition")
            (when (> (size lines) 0) (set-at! (at lines i) 0 (share y)))
            (push! out y)))
        out))))

; Only the last value of a body can transfer control back to its entry.
; Conditions, operands, initializers, loops and nested lambdas start afresh.
(defun expr ((f node) (x node)) node (expr-at f x (missing)))
(defun expr-at ((f node) (x node) (tail node)) node
  (if (and (ao-enabled f) (= (size x) 3) (group? x)
           (or (group? (at x 1)) (group? (at x 2)))
           (/= (tag (at f 3)) "ao:checking") (ao-pure-tree f x 0))
    (ao-checked-expression f x tail) (expr-standard f x tail)))
(defun expr-standard ((f node) (x node) (tail node)) node
  (let* ((op (head x)) (macro (lookup (at (at f 0) 4) op)))
    (cond ((not (group? x)) (literal f x))
          ((= (size x) 0) (arm-number f "list" 0))
          ((found macro) (expr-at f (expand-form (at f 0) x macro) tail))
          ((= op "if") (branch f x tail))
          ((= op "implies") (arity x 2)
           (branch f (add (add (two "(" (node "if") (at x 1)) (at x 2)) (node "true")) tail))
          ((or (= op "when") (= op "unless")) (guard-form f x tail))
          ((or (= op "+") (= op "*")) (arithmetic f x))
          ((and (= op "-") (= (size x) 2)) (ordinary f (add (two "(" (node "-") (node "0")) (at x 1)) false))
          ((= op "list") (list-form f x 1 false))
          ((= op "quote") (arity x 1) (list-form f (at x 1) 0 true))
          ((= op "cond") (expr-at f (cond-tree x 1) tail))
          ((= op "progn") (if (= (size x) 1) (arm-number f "unit" 0) (sequence f x 1 tail)))
          ((or (= op "let*") (= op "let")) (oc-scoped-form f x tail false))
          ((or (= op "move!") (= op "share")) (oc-transfer f x))
          ((= op "fold") (fold-form f x))
          ((or (= op "with-borrow") (= op "with-borrow-mut")) (oc-scoped-form f x (missing) true))
          ((= op "while") (compile-while f x))
          ((or (= op "and") (= op "or")) (bool-chain f x (= op "and") tail))
          ((= op "lambda") (lambda-form f x))
          ((= op "funcall") (invoke f x))
          ((= op "function")
           (arity x 1)
           (let* ((fn (lookup (at (at f 0) 1) (get x 1))))
             (require (found fn) "function expects a defun name")
             (arm-call f (value f (at fn 1) (cat3 "closure(" (get fn 0) ",0,NULL)"))
                       "closure" (get fn 0) (node ""))))
          ((or (= op "=") (= op "/=")) (equal-form f x))
          ((= op "%echo") (arity x 1)
            (let* ((v (expr f (at x 1))))
              (if (= (get v 0) "unit") v (output f v))))
          ((= op "print") (arity x 1) (output f (expr f (at x 1))))
          ((and (found tail) (= op (tag tail))) (self-jump f x tail))
          ((= op "unsafe") (arity x 1) (ordinary f (at x 1) true))
          (else (ordinary f x false)))))

; Only first-order numeric leaves can omit the GC frame. Keep the bound
; small even when the caller is recursive. The checker re-derives purity.
(defun numeric-type? ((t str)) bool (or (= t "i64") (= t "bool")))
(defun stack-leaf? ((d node) (slots i64)) bool
  (and (= (head d) "defun") (<= slots 256) (numeric-type? (get d 3))
       (fold (i 0 (size (at d 2))) (ok true)
         (and ok (numeric-type? (get (at (at d 2) i) 1))))
       (fold (i 4 (size d)) (ok true)
         (let ((x (at d i)))
           (and ok (if (or (= (head x) "requires") (= (head x) "ensures"))
                     (independent? (at x 1) "") (independent? x "")))))))

(defun emit-function ((m node) (name str) (params node) (ret node)
                 (body node) (start i64) (captures node)) unit
  (while (<= (size m) 10) (push! m (node "")))
  (let* ((saved-flow (at m 10)) (f (add (two "0" m (node "")) (node "")))
         (decl (cat3 "static V " name "(V self,V *a)")))
    (set-at! m 10 (two name (node "") (node "")))
    (when (= (size m) 11)
      (push! m (if (and (= (tag m) "arm64") (= start 4))
                 (arm-service-index (at (at m 6) 0)) (missing)))
      (push! m (node "octal"))
      (push! m (name-table (size (at m 1)))))
    (when (= (tag m) "arm64")
      (arm-begin f name)
      (put f (if (arm-scalar-frame? f params ret body start captures) "scalar" "0")))
    (put (at m 2) (cat decl ";"))
    (fold (i 0 (size captures)) (dummy 0)
      (let* ((b (at captures i)) (ty (at (at b 0) 0)))
        (let ((v (one (cat3 "self.o->items[" (decimal i) "]") ty)))
          (when (or (= (tag ty) "node") (fn? ty))
            (push! v (node "unknown")) (push! v (one (tag b) (node "capture"))))
          (local f (tag b) v)) 0))
    (fold (i 0 (size params)) (dummy 0)
      (let* ((p (at params i)))
        (local f (get p 0) (oc-bind f (get p 0) (one (cat3 "a[" (decimal i) "]") (at p 1)))) 0))
    (let* ((tail (one (if (= start 4) (get body 1) "") (node (decimal (arm-mark f)))))
           (v (if (= name "entry") (sequence f body start (missing)) (body-value f body start tail)))
           (looping (> (size tail) 1))
           (prefix (if looping (cat3 "V *next=s+" (tag f) ";\ntail:;\n") "")))
      (when looping
        (arm-tail-patches f tail)
        (move f (+ (pos f) (size params))))
      (expect v ret)
      (let* ((stack (and (not looping) (= start 4) (stack-leaf? body (pos f))))
             (frame (if stack
                        (cat3 "{V s[" (if (= (pos f) 0) "1" (tag f)) "]={0};")
                        (cat3 "{V *s=enter(" (tag f) ");"))))
        (when (arm? f)
          (arm-end f v (or stack (and (not looping) (<= (pos f) 256) (arm-scalar-frame-marked? f))))
          (when (and (ao-enabled f) (= start 4)) (ao-recurrence f body)))
        (if (and (= start 4) (> (size (at m 5)) 0))
          (require stack (cat "E_UNSUPPORTED: not a bounded numeric leaf: " (get body 1))) (progn0))
        (line f (if stack (cat3 "return " (tag v) ";}") (cat3 "return leave(s," (tag v) ");}")))
        (set-at! m 10 saved-flow)
        (put (at m 3) (cat4 decl frame (cat "\n" prefix) (join (at f 1) "\n")))))))
; Only the opt-in C++ backend can target the optional MLX runtime.
(defun mlx-library () str
  "(mlx-configure mlx_configure unit i64 i64)
    (mx-load mx_load node str str)
    (mx-weight mx_weight node node str)
    (mx-dim mx_dim i64 node i64)
    (mx-reshape mx_reshape node node list)
    (mx-transpose mx_transpose node node list)
    (mx-broadcast mx_broadcast node node list)
    (mx-slice mx_slice node node i64 i64 i64)
    (mx-concat mx_concat node node i64)
    (mx-add mx_add node node node)
    (mx-addmm mx_addmm node node node node)
    (mx-layer-norm mx_layer_norm node node node node i64)
    (mx-gelu mx_gelu node node)
    (mx-compiled mx_compiled node (fn (node) node) node)
    (mx-conv2d mx_conv2d node node node i64 i64)
    (mx-sdpa mx_sdpa node node node node i64)
    (mx-masked-sdpa mx_masked_sdpa node node node node i64 node)
    (mx-window-mask mx_window_mask node i64 i64 i64 list)
    (mx-window-sdpa-f32 mx_window_sdpa_f32 node node node node i64 i64 list str)
    (mx-contiguous mx_contiguous node node)
    (mx-take mx_take node node node i64)
    (mx-argmax mx_argmax node node i64)
    (mx-is-zero mx_is_zero node node)
    (mx-cumsum mx_cumsum node node i64)
    (mx-mask-and mx_mask_and node node node)
    (mx-ones-bool mx_ones_bool node list)
    (mx-eye-mask mx_eye_mask node i64 i64)
    (mx-cast mx_cast node node str)
    (mx-offset mx_offset node node i64 i64)
    (mx-divide mx_divide node node i64 i64)
    (mx-submit mx_submit unit node)
    (mx-eval mx_eval unit node)
    (mx-item mx_item i64 node i64)
    (mx-float-bits mx_float_bits i64 node i64)
    (mx-active-bytes mx_active_bytes i64)
    (mx-peak-bytes mx_peak_bytes i64)
    (mx-reset-peak! mx_reset_peak_mut unit)
    (mx-buffer mx_buffer node str i64)
    (mx-store! mx_store_mut unit node i64 i64 i64)
    (mx-copy! mx_copy_mut unit node i64 node i64 i64)
    (mx-array mx_array node node list)
    (jpeg-gray jpeg_gray node str str)
    (jpeg-width jpeg_width i64 node)
    (jpeg-height jpeg_height i64 node)
    (jpeg-blit! jpeg_blit_mut unit node node i64 i64 i64 i64 i64 bool i64 i64)
    (jpeg-blit-batch! jpeg_blit_batch_mut unit node node node i64 i64)
    (json-read json_read node str str)
    (json-get json_get node node str)
    (json-at json_at node node i64)
    (json-size json_size i64 node)
    (json-text json_text str node)
    (json-int json_int i64 node)
    (json-int-at json_int_at i64 node i64)
    (json-int-at2 json_int_at2 i64 node i64 i64)
    (json-text-at json_text_at str node i64)
    (json-set-text! json_set_text_mut unit node str str)
    (json-merged json_merged str node node)
    (text-replace text_replace str str str str)
    (text-contains text_contains bool str str)
    (read-line read_line str)
    (write-err write_err unit str)
    (clock-us clock_us i64)")
(defun library () node
  (let* ((table (node "")))
    (each (read-all (if (mlx-command?) (cat (builtins) (mlx-library)) (builtins))) (lambda ((row node)) unit
      (let* ((ps (node "(")))
        (fold (i 3 (size row)) (dst (share ps)) (add dst (at row i)))
        (push! table (two (head row) (node (cat "p_" (get row 1)))
          (add (two "(" (node "fn") ps) (at row 2)))))))
    table))
(defun declare-fn ((m node) (x node)) unit
  (let* ((name (get x 1)) (table (at m 1)) (sig (signature (at x 2) (at x 3))))
    (available m name) (check-type sig)
    (let ((binding (add (two name (node (cat "f" (decimal (size table)))) sig) x)))
      (push! table (share binding))
      (name-insert (at m 7) binding))))

; Symbolic execution. A proof owns a private SMT context, numbered symbols,
; diagnostics, interned strings, a shared obligation counter and a visit budget.
; A path pairs a guard with that proof, lexical values and active calls.
(defun proof ((c node)) node (at c 0))
(defun module ((c node)) node (at (proof c) 0))
(defun vars ((c node)) node (at c 1))
(defun active ((c node)) node (at c 2))
(defun inputs ((c node)) node (at (proof c) 2))
(defun with-vars ((c node) (e node)) node
  (let ((inner (copy c))) (set-at! inner 1 e) inner))
(defun issue ((c node) (code str) (msg str)) unit
  (error (cat4 code ": " (get (proof c) 6) (cat ": " msg))))
(defun unsupported ((c node) (msg str)) node
  (issue c "E_UNSUPPORTED" msg) (missing))
(defun concat ((xs node)) str (join xs ""))
(defun smt1 ((op str) (a str)) str (cat4 "(" op " " (cat a ")")))
(defun smt2 ((op str) (a str) (b str)) str (smt1 op (cat3 a " " b)))
(defun smt3 ((op str) (a str) (b str) (d str)) str (smt2 op a (cat3 b " " d)))
(defun bv ((n i64)) str
  (cond ((= n -9223372036854775808) "#x8000000000000000")
        ((< n 0) (smt1 "bvneg" (bv (- 0 n))))
        (else (cat3 "(_ bv" (decimal n) " 64)"))))
(defun sort-of ((ty node)) str
  (cond ((or (= (tag ty) "bool") (= (tag ty) "unit")) "Bool")
        ((= (tag ty) "node") "Int")
        ((= (tag ty) "str") "String")
        ((or (= (tag ty) "i64") (= (tag ty) "list")) "(_ BitVec 64)")
        (else (error (cat "E_UNSUPPORTED: symbolic type " (type-name ty))) "")))
(defun emit-smt ((c node) (s str)) unit (put (at (proof c) 1) s))
(defun assume ((c node) (s str)) unit (emit-smt c (smt1 "assert" s)))
(defun unique ((c node)) str
  (let* ((q (proof c))) (move q (+ 1 (pos q))) (cat "v" (tag q))))
(defun scalar-val ((ty str) (term str)) node (one term (node ty)))
(defun truth ((s str)) node (scalar-val "bool" s))
(defun integer-val ((s str)) node (scalar-val "i64" s))
(defun void-val () node (scalar-val "unit" "true"))
(defun ty-of ((v node)) node (at v 0))
(defun fn? ((ty node)) bool (= (head ty) "fn"))
(defun declare-value ((c node) (ty node)) node
  (let* ((id (unique c)))
    (emit-smt c (smt2 "declare-const" id (sort-of ty))) (one id ty)))
(defun term ((c node) (ty node) (rhs str)) node
  (if (= (tag (active c)) "inline") (one rhs ty)
    (let* ((v (declare-value c ty)))
      (assume c (smt2 "=" (tag v) rhs)) v)))
(defun condition ((c node) (s str)) node (term c (node "bool") s))
(defun under ((c node) (guard str)) node
  (let* ((branch (copy c)))
    (set-tag! branch (tag (condition c (smt2 "and" (tag c) guard)))) branch))
(defun callback-range ((ty node) (sorts node)) node
  ; Flatten curried calls into a single uninterpreted function of all
  ; arguments. Partial applications retain the prefix until the final call.
  (if (fn? ty)
    (progn
      (each (at ty 1) (lambda ((t node)) unit
        (require (not (or (= (tag t) "list") (= (tag t) "node"))) "E_UNSUPPORTED: abstract callback over lists")
        (put sorts (if (fn? t) (sort-of (node "i64")) (sort-of t)))))
      (callback-range (at ty 2) sorts))
    ty))
(defun arbitrary ((c node) (ty node)) node
  (cond ((= (tag ty) "unit") (void-val))
        ((fn? ty)
         ; Symbolic callbacks are total, pure mathematical functions.
         ; Scalar arguments use congruence. List lengths are
         ; insufficient to identify a list's contents.
         (let* ((id (unique c)) (sorts (node "")) (ret (callback-range ty sorts)))
           (require (not (= (tag ret) "node")) "E_UNSUPPORTED: abstract graph callback")
           (emit-smt c (smt3 "declare-fun" id (cat3 "(" (join sorts " ") ")") (sort-of ret)))
           (one id ty)))
        ((= (tag ty) "node")
         (require (not (= (tag (active c)) "pure")) "E_UNSUPPORTED: abstract graph parameters")
         (let* ((v (declare-value c ty)))
           (assume c (node-domain c (tag v))) v))
        (else (let* ((v (declare-value c ty)))
          (if (= (tag ty) "list") (assume c (smt2 "bvsge" (tag v) (bv 0))) (progn0))
          v))))
(defun witness ((c node) (key str) (v node)) unit
  (if (or (fn? (ty-of v)) (= (get v 0) "unit")) (progn0)
    (push! (inputs c) (one (if (= (get v 0) "list") (cat3 "length(" key ")") key) v))))
(defun hex-number ((s str)) i64
  (fold (i 2 (bytes s)) (n 0)
    (let* ((b (byte-at s i))) (+ (* n 16) (- b (if (>= b 97) 87 48))))))
(defun display-model ((c node) (item node) (raw str)) str
  (if (and (= (peek raw 0) 35) (= (peek raw 1) 120))
    (let* ((n (hex-number raw)) (strings (at (proof c) 3)))
      (if (and (= (get (at item 0) 0) "str") (>= n 0) (< n (size strings)))
        (cat3 "\"" (get strings n) "\"") (if (= (get (at item 0) 0) "str") "<other string>" (decimal n)))) raw))
(defun counterexample ((c node) (query str)) str
  (let* ((items (inputs c)) (keys (node "")) (parts (node "")) (aliases (node "")))
    ; Render string witnesses via literal indices, never by parsing arbitrary
    ; model bytes as Lispect syntax.
    (each items (lambda ((v node)) unit
      (let* ((value (at v 0)) (lits (at (proof c) 3)))
        (if (= (get value 0) "str")
          (let* ((key (unique c))
                 (code (fold (i 0 (size lits)) (id (bv -1))
                   (smt3 "ite" (smt2 "=" (tag value) (quoted-bytes (get lits i))) (bv i) id))))
            (put aliases (cat4 "(define-fun " key " () (_ BitVec 64) " (cat code ")")))
            (put keys key))
          (put keys (tag value))))))
    (if (= (size keys) 0) ""
      (let* ((prefix (slice query 0 (- (bytes query) (bytes (solve-command)))))
             (full (cat4 prefix "\n" (join aliases "\n") (solve-command)))
             (request (cat4 full "\n(get-value (" (join keys " ") "))\n"))
             (answer (read-all (z3-query request))) (model (at answer 1)))
        (require (and (= (get answer 0) "sat") (= (size model) (size items)))
          "E_SOLVER: unexpected model")
        (fold (i 0 (size items)) (dummy 0)
          (let* ((binding (at items i)) (raw (get (at model i) 1)))
            (put parts (cat3 (tag binding) "=" (display-model c binding raw))) 0))
        (cat3 " (counterexample to obligation: " (join parts ", ") ")")))))
(defun solve-command () str
  "\n(check-sat-using (then simplify solve-eqs (using-params simplify :som true) smt))\n")
(defun query ((c node) (extra str)) str
  (cat4 (join (at (proof c) 1) "\n") "\n" extra (solve-command)))
(defun sat? ((c node) (request str)) bool
  (let* ((answer (z3-query request)))
    (require (or (= answer "sat\n") (= answer "unsat\n"))
      (cat "E_SOLVER: inconclusive or invalid response " answer))
    (= answer "sat\n")))
(defun counted ((c node)) unit
  (let* ((n (at (proof c) 4))) (move n (+ 1 (pos n)))))
(defun prove ((c node) (goal str) (msg str)) unit
  (let* ((neg (smt2 "and" (tag c) (smt1 "not" goal)))
         (request (query c (smt1 "assert" neg))))
    (if (sat? c request) (issue c "E_PROOF" (cat msg (counterexample c request)))
      (counted c))))
(defun consistent ((c node) (pre str)) unit
  (if (sat? c (query c (smt1 "assert" (smt2 "and" (tag c) pre))))
    (counted c)
    (if (sat? c (query c (smt1 "assert" (tag c))))
      (issue c "E_CONTRADICTION" "unsatisfiable precondition") (progn0))))
(defun context ((m node) (label str) (count node) (mode str)) node
  (let* ((q (node "0")) (c (add (two "true" q (node "")) (node ""))))
    (push! q m) (push! q (node "")) (push! q (node "")) (push! q (node ""))
    (push! q count) (put q "0") (put q label) (push! q (node "")) (set-tag! (active c) mode)
    (emit-smt c "(set-logic ALL)\n(set-option :timeout 5000)")
    (emit-smt c "(declare-const argc (_ BitVec 64))")
    (assume c (smt2 "bvsge" "argc" (bv 0))) (begin-state c) c))
; A rule is a total function over pure i64 trees. Build the matcher and
; the proof term in the same traversal. Only fixed SMT operators, generated
; symbols and parsed integer values enter the solver.
(defun rw-op ((op str)) str
  (cond ((= op "add") "bvadd") ((= op "sub") "bvsub") ((= op "mul") "bvmul")
        ((= op "and") "bvand") ((= op "or") "bvor") ((= op "xor") "bvxor")
        ((= op "shl") "bvshl") ((= op "lshr") "bvlshr") ((= op "ashr") "bvashr")
        (else (error (cat "E_UNSUPPORTED: rewrite operation " op)) "")))
; Repeated captures must agree before the replacement may use the
; solver's single value. Equal spellings suffice only for leaves.
(defun rw-same ((a node) (b node)) node
  (let ((tests (sx-call "and" (sx-pair "=" (sx-call "size" a) (node "0")))))
    (push! tests (sx-pair "=" (sx-call "size" b) (node "0")))
    (push! tests (sx-pair "=" (sx-call "tag" a) (sx-call "tag" b)))
    (sx-pair "or" (sx-pair "same-node?" a b) tests)))
(defun rw-variable ((c node) (key str) (left bool) (guards node)) node
  (let ((env (vars c)) (prior (lookup (vars c) key)))
    (if left
      (let ((v (if (found prior) (at prior 1) (arbitrary c (node "i64"))))
            (id (node (cat "rw-arg-" (decimal (+ (size env) (size guards)))))))
        (if (found prior)
          (push! guards (rw-same (at prior 0) id))
          (progn (witness c key v) (push! env (two key id v))))
        (one (tag v) (sx-pair "?" id (node "node"))))
      (progn
        (require (found prior) (cat "E_NAME: unbound rewrite variable " key))
        (one (get prior 1) (sx-call "unquote" (at prior 0)))))))
(defun rw-term ((c node) (x node) (left bool) (guards node)) node
  (let ((key (tag x)))
    (cond
      ((group? x)
       (require (and (= (size x) 4) (= (get x 1) "i64")) "E_TYPE: expected (operation i64 a b)")
       (let ((op (rw-op (head x))) (a (at x 2)) (b (at x 3)))
         ; LLVM shifts are partial outside this range. Do not mask counts.
         (when (or (= op "bvshl") (= op "bvlshr") (= op "bvashr"))
           (require (and (integer? (tag b)) (>= (pos b) 0) (< (pos b) 64))
                    "E_UNSUPPORTED: rewrite shift requires a constant from 0 to 63"))
         (let* ((u (rw-term c a left guards)) (v (rw-term c b left guards)))
           (one (smt2 op (tag u) (tag v))
                (add (sx-pair (head x) (node "i64") (at u 0)) (at v 0))))))
      ((integer? key) (one (bv (pos x)) (iv-num (pos x))))
      ((and (begins key "?") (symbol? (slice key 1 (bytes key)))) (rw-variable c key left guards))
      (else (fail (cat "E_SYNTAX: invalid rewrite operand " key))))))
(defun rw-definition ((x node) (count node)) node
  (arity x 3)
  (name-ok (get x 1))
  (require (group? (at x 2)) "E_SYNTAX: rewrite needs an operation on the left")
  (let* ((c (context (node "") (get x 1) count "claim"))
         (guards (sx-call "and" (node "true")))
         (lhs (rw-term c (at x 2) true guards)) (rhs (rw-term c (at x 3) false guards))
         (input (node "rw-input")) (params (one "(" (two "(" input (node "node"))))
         (value (sx-call "quasiquote" (at rhs 0)))
         (body (if (= (size guards) 2) value (add (sx-pair "if" guards value) input))))
    (prove c (smt2 "=" (tag lhs) (tag rhs)) "rewrite changes the i64 value")
    (add (add (sx-pair "defun" (at x 1) params) (node "node"))
         (add (sx-pair "match-node" input (two "(" (at lhs 0) body))
              (sx-call "else" input)))))
; Run even for check, unused definitions and unverified builds. A failed
; proof cannot publish a function or replace the previous executable.
(defun rw-prepare ((forms node) (lines node)) i64
  (let ((count (node "0")))
    (fold (i 0 (size forms)) (k 0)
      (let ((x (at forms i)))
        (when (= (head x) "defrewrite")
          (form-where lines x i)
          (let ((d (rw-definition x count)))
            (set-at! forms i (share d))
            (when (> (size lines) 0) (set-at! (at lines i) 0 d)))) 0))
    (when (> (pos count) 0)
      (each forms (lambda ((x node)) unit
        (when (and (or (= (head x) "defun") (= (head x) "defmacro")) (= (get x 1) "size"))
          (error "E_NAME: rewrite guards require the built-in size")))))
    (pos count)))

(defun merge-values ((c node) (test str) (yes node) (no node)) node
  (if (fn? (ty-of yes))
    (add (add (two "choice" (ty-of yes) (node test)) yes) no)
    (term c (ty-of yes) (smt3 "ite" test (tag yes) (tag no)))))
(defun read-symbol ((c node) (x node)) node
  (let* ((s (tag x)))
    (cond ((= s "\"")
           (let* ((strings (at (proof c) 3)) (v (get x 0))
                  (id (fold (i 0 (size strings)) (n (size strings)) (if (= v (get strings i)) i n))))
             (if (= id (size strings)) (put strings v) (progn0))
             (known-string c v)))
          ((integer? s) (integer-val (bv (integer s))))
          ((or (= s "true") (= s "false")) (truth s))
          ((= s "nil") (scalar-val "list" (bv 0)))
          (else (at (lookup (vars c) s) 0)))))
(defun symbolic-seq ((c node) (x node) (start i64)) node
  (fold (i start (size x)) (v (void-val)) (script-where (module c) x (at x i)) (symbolic c (at x i))))
(defun symbolic-args ((c node) (x node) (start i64)) node
  (fold (i start (size x)) (args (node "")) (add args (symbolic c (at x i)))))
(defun symbolic-bind ((c node) (x node)) node
  (let* ((e (copy (vars c))) (inner (with-vars c e)) (serial (= (head x) "let*")))
    (each (at x 1) (lambda ((pair node)) unit
      (push! e (one (head pair) (symbolic (if serial inner c) (at pair 1))))))
    (symbolic-seq inner x 2)))
(defun symbolic-bool ((c node) (x node)) node
  (let* ((all (= (head x) "and")) (op (head x)))
    (fold (i 1 (size x)) (v (truth (if all "true" "false")))
      (let* ((guard (if all (tag v) (smt1 "not" (tag v))))
             (next (symbolic (under c guard) (at x i))))
        (condition c (smt2 op (tag v) (tag next)))))))

; A concrete function keeps its syntax and lexical environment. Applications
; are beta-reduced at the call site, including applications in postconditions.
(defun named-value ((c node) (name str)) node
  (let* ((binding (lookup (at (module c) 1) name)))
    (add (two name (at binding 1) (at binding 2)) (node ""))))
(defun fresh-params ((c node) (ps node)) node
  (fold (i 0 (size ps)) (vs (node ""))
    (let* ((p (at ps i)) (v (arbitrary c (at p 1))))
      (witness c (get p 0) v) (add vs v))))
; A function that escapes into an unknown consumer can be called on any
; input. Check concrete arguments for totality, including curried results.
(defun check-total ((c node) (v node)) unit
  (if (and (fn? (ty-of v)) (> (size v) 2))
    (let* ((ps (at (ty-of v) 1))
           (args (fold (i 0 (size ps)) (vs (node "")) (add vs (arbitrary c (at ps i))))))
      (check-total c (apply-symbolic c v args)))
    (progn0)))

; Give the same opaque token to a reused symbol or concrete closure. A
; partial application may have different argument prefixes, so give it
; a fresh token. No extensional equality is assumed between distinct tokens.
(defun callback-key ((c node) (v node)) node
  (let* ((keys (at (proof c) 7))
         (key (cond ((= (size v) 1) (cat "symbol-" (tag v)))
                    ((= (size v) 3) (cat "closure-" (tag v)))
                    (else (unique c))))
         (existing (lookup keys key)))
    (if (found existing) (at existing 0)
      (let* ((id (integer-val (bv (size keys)))))
        (push! keys (one key id)) id))))
(defun abstract-call ((c node) (fnval node) (args node)) node
  (let* ((ty (at (ty-of fnval) 2))
         (all (if (= (size fnval) 2) (copy (at fnval 1)) (node ""))))
    (each args (lambda ((argval node)) unit
      (if (fn? (ty-of argval))
        (progn (check-total c argval) (push! all (callback-key c argval)))
        (push! all argval))))
    (cond ((fn? ty) (two (tag fnval) ty all))
          ((= (tag ty) "unit") (void-val))
          (else
            (let* ((rhs (if (= (size all) 0) (tag fnval) (smt1 (tag fnval) (join all " "))))
                   (v (term c ty rhs)))
              (if (= (tag ty) "list") (assume c (smt2 "bvsge" (tag v) (bv 0))) (progn0))
              (witness c (cat "callback " rhs) v)
              v)))))

; For every reachable capture environment, there must be some admissible
; argument tuple. Bind just the lambda's inputs. The precondition is inlined
; so its temporaries cannot escape the existential quantifier.
(defun closure-domain ((c node) (args node) (pre node)) unit
  (let* ((names (node "")) (bounds (node "")) (inline (copy c)))
    (set-at! inline 2 (node "inline"))
    (each args (lambda ((v node)) unit
      (let* ((ty (ty-of v)))
        (if (or (fn? ty) (= (tag ty) "unit")) (progn0)
          (put names (smt1 (tag v) (sort-of ty))))
        (if (= (tag ty) "list") (put bounds (smt2 "bvsge" (tag v) (bv 0))) (progn0)))))
    (put bounds (tag (symbolic inline pre)))
    (let* ((pred (smt1 "and" (join bounds " ")))
           (goal (if (= (size names) 0) pred
              (smt2 "exists" (cat3 "(" (join names " ") ")") pred)))
           (test (smt2 "and" (tag c) (smt1 "not" goal)))
           (request (query c (smt1 "assert" test))))
      (if (sat? c request)
        (issue c "E_CONTRADICTION" (cat "empty closure domain" (counterexample c request)))
        (counted c)))))
(defun check-call ((c node) (fnval node) (args node) (root bool)) node
  (let* ((form (at fnval 1)) (name (tag fnval)) (named (= (head form) "defun"))
         (ps (at form (if named 2 1))) (e (copy (at fnval 2)))
         (inner (with-vars c e)) (start (node (if named "4" "3")))
         (contracts (node "")) (stack (active c)))
    (fold (i 0 (size ps)) (dummy 0)
      (push! e (one (get (at ps i) 0) (at args i))) 0)
    (while (and (< (pos start) (size form)) (clause? (head (at form (pos start)))))
      (let* ((cl (at form (pos start))))
        (push! contracts (one (head cl) (at cl 1))) (move start (+ (pos start) 1))))
    (let* ((pre (lookup contracts "requires")) (post (lookup contracts "ensures"))
           (dec (lookup contracts "decreases"))
           (condition-v (if (found pre) (tag (symbolic inner (at pre 0))) "true"))
           (body (under inner condition-v))
           (measure (if (found dec) (symbolic body (at dec 0)) (missing)))
           (emits (lookup contracts "emits")) (before (state-at c 4))
           (previous (lookup stack name)))
      (if (found emits) (mark-state c "effects") (progn0))
      (if (found pre)
        (if root
          (if named (consistent c condition-v) (closure-domain inner args (at pre 0)))
          (prove c condition-v (cat "precondition of " name)))
        (progn0))
      (if (found measure)
        (prove body (smt2 "bvsge" (tag measure) (bv 0)) "nonnegative measure") (progn0))
      (if (found previous)
        (progn
          (mark-state c "recursion")
          (require (and named (= (get stack (- (size stack) 1)) name) (found measure))
            "E_TERMINATION: recursion needs a strictly decreasing self-call")
          (each args (lambda ((v node)) unit (check-total body v)))
          (require (not (fn? (at (ty-of fnval) 2))) "E_UNSUPPORTED: recursive closure result")
          (prove body (smt2 "bvslt" (tag measure) (get previous 0)) "strictly decreasing measure")
          (let* ((v (arbitrary body (at (ty-of fnval) 2))))
            (push! e (one "result" v))
            (if (found post)
              (assume c (smt2 "=>" (tag body) (tag (symbolic body (at post 0)))))
              (progn0)) v))
        (progn
          (set-at! body 2 (add (copy stack) (one name measure)))
          (let* ((v (symbolic-seq body form (pos start))))
            (push! e (one "result" v))
            (if (found emits)
              (let* ((payload (symbolic body (at emits 0))))
                (prove body (smt2 "=" (state-at c 4) (smt2 "str.++" before (tag payload))) "output transcript"))
              (progn0))
            (if (found post)
              (prove body (tag (symbolic body (at post 0))) (cat "postcondition of " name))
              (progn0))
            v))))))
(defun apply-symbolic ((c node) (fnval node) (args node)) node
  (let* ((inner (copy c)) (stack (copy (active c))))
    (set-tag! stack "pure") (set-at! inner 2 stack)
    (cond ((<= (size fnval) 2) (abstract-call inner fnval args))
          ((= (size fnval) 4)
           (let* ((test (get fnval 1))
                  (yes (apply-symbolic (under inner test) (at fnval 2) args))
                  (no (apply-symbolic (under inner (smt1 "not" test)) (at fnval 3) args)))
             (merge-values c test yes no)))
          (else (check-call inner fnval args false)))))
(defun symbolic-lambda ((c node) (x node)) node
  (let* ((ps (at x 1)) (sig (signature ps (at x 2)))
         (fnval (add (two (cat "@lambda" (unique c)) sig x) (copy (vars c))))
         (inner (copy c)) (stack (copy (active c))))
    (set-tag! stack "pure") (set-at! inner 2 stack)
    ; Even a returned or unused lambda must be safe for admissible inputs.
    (check-call inner fnval (fresh-params c ps) true) fnval))

(defun fold-env ((c node) (x node) (i node) (acc node)) node
  (with-vars c (add (add (copy (vars c)) (one (head (at x 1)) i)) (one (head (at x 2)) acc))))
(defun invariant-at ((c node) (x node) (inv node) (i node) (acc node)) str
  (if (found inv) (tag (symbolic (fold-env c x i acc) inv)) "true"))
(defun symbolic-fold ((c node) (x node)) node
  (let* ((range (at x 1)) (lo (symbolic c (at range 1))) (hi (symbolic c (at range 2)))
         (seed (symbolic c (at (at x 2) 1))) (ty (ty-of seed))
         (inv (if (= (head (at x 3)) "invariant") (at (at x 3) 1) (missing))))
    (check-total c seed)
    (if (found inv) (prove c (invariant-at c x inv lo seed) "initial fold invariant") (progn0))
    (let* ((entry-state (copy (world c))) (reset (havoc c)) (head-state (copy (world c)))
           (i (arbitrary c (node "i64"))) (a (arbitrary c ty))
           (bounds (smt2 "and" (smt2 "bvsle" (tag lo) (tag i)) (smt2 "bvslt" (tag i) (tag hi))))
           (step (under c (smt2 "and" bounds (invariant-at c x inv i a)))))
      (witness c (cat "fold." (head range)) i)
      (witness c (cat "fold." (head (at x 2))) a)
      (let* ((updated (symbolic-seq (fold-env step x i a) x (if (found inv) 4 3)))
             (next (integer-val (smt2 "bvadd" (tag i) (bv 1))))
             (nonempty (smt2 "bvslt" (tag lo) (tag hi))))
        (check-total step updated)
        (if (found inv) (prove step (invariant-at step x inv next updated) "fold invariant preservation") (progn0))
        (let* ((stable (unchanged? c head-state)))
          (set-at! (proof c) 8 entry-state)
          (if stable (progn0) (havoc (under c nonempty))))
        (let* ((out (arbitrary c ty)))
          (if (found inv)
          (progn
            (assume c (smt2 "=>" (smt2 "and" (tag c) nonempty) (invariant-at c x inv hi out))))
          (progn0))
        (merge-values c nonempty out seed))))))

(defun binary-op ((op str)) str
  (cond ((= op "-") "bvsub") ((= op "/") "bvsdiv") ((= op "rem") "bvsrem")
        ((= op "<") "bvslt") ((= op ">") "bvsgt") ((= op "<=") "bvsle") ((= op ">=") "bvsge")
        ((= op "=") "=") ((= op "/=") "distinct")
        ((= op "logand") "bvand") ((= op "logior") "bvor") ((= op "logxor") "bvxor")
        ((= op "shr") "bvashr") ((= op "shl") "bvshl")
        (else "")))

; SMT strings represent bytes, one code point per byte. Only generated
; escapes enter the solver, even for quotes, control characters and UTF-8.
(defun hex-digit ((i i64)) str (slice "0123456789abcdef" i (+ i 1)))
(defun quoted-bytes ((s str)) str
  (let* ((pieces (node "")))
    (fold (i 0 (bytes s)) (unused 0)
      (let* ((b (byte-at s i)))
        (put pieces (cat4 "\\u{" (hex-digit (shr b 4)) (hex-digit (logand b 15)) "}")) 0))
    (cat3 "\"" (join pieces "") "\"")))
(defun byte-string ((c node) (rhs str)) node (term c (node "str") rhs))
(defun natural ((x str)) str (smt1 "ubv_to_int" x))
(defun bits ((x str)) str (smt1 "(_ int_to_bv 64)" x))
(defun byte-length ((x str)) str (smt1 "str.len" x))
(defun byte-size ((x str)) str (smt2 "bvand" (bits (byte-length x)) (bv 9223372036854775807)))
(defun decimal-term ((x str)) str (smt1 "format64" x))
(defun decimal-parts ((s str)) node
  (two "" (node (smt1 "valid64" s)) (node (smt1 "parse64" s))))
; Trust the runtime's signed decimal round trip, not arbitrary concatenated
; strings. Supply ground facts for every literal and formatter application.
(defun known-string ((c node) (s str)) node
  (let* ((v (quoted-bytes s)) (parts (decimal-parts v)))
    (if (integer? s)
      (let* ((n (integer s)))
        (assume c (get parts 0))
        (assume c (smt2 "=" (get parts 1) (bv n)))
        (if (= s (decimal n)) (assume c (smt2 "=" (decimal-term (bv n)) v)) (progn0)))
      (assume c (smt1 "not" (get parts 0))))
    (fold (i 0 (bytes s)) (unused 0)
      (assume c (smt2 "=" (smt2 "byteFrom" v (bv i)) (bv (byte-at s i)))) 0)
    (scalar-val "str" v)))
(defun format-term ((c node) (a str)) node
  (let* ((v (decimal-term a)) (parts (decimal-parts v)))
    (if (= (tag (active c)) "inline") (progn0)
      (progn (assume c (get parts 0)) (assume c (smt2 "=" (get parts 1) a))
             (assume c (smt2 ">" (byte-length v) "0"))))
    (byte-string c v)))
(defun check-index ((c node) (i str) (n str) (msg str)) unit
  (prove c (smt2 "bvult" i n) msg))
(defun symbolic-text ((c node) (op str) (args node)) node
  (let* ((a (get args 0)))
    (cond ((= op "cat") (byte-string c (smt2 "str.++" a (get args 1))))
          ((= op "lower") (byte-string c (smt1 "asciiLower" a)))
          ((= op "bytes") (integer-val (byte-size a)))
          ((= op "decimal") (format-term c a))
          ((= op "integer?") (condition c (get (decimal-parts a) 0)))
          ((= op "integer")
           (let* ((parts (decimal-parts a)))
             (prove c (get parts 0) "valid decimal i64")
             (term c (node "i64") (get parts 1))))
          ((= op "byte-at")
           (let* ((i (get args 1)))
             (check-index c i (byte-size a) "byte index in bounds")
             (let* ((v (term c (node "i64") (smt2 "byteFrom" a i))))
               (assume c (smt2 "=>" (tag c) (smt2 "bvult" (tag v) (bv 256)))) v)))
          (else
           (let* ((lo (get args 1)) (hi (get args 2)))
             (prove c (smt2 "and" (smt2 "bvule" lo hi) (smt2 "bvule" hi (byte-size a))) "slice in bounds")
             (byte-string c (smt3 "str.substr" a (natural lo) (natural (smt2 "bvsub" hi lo)))))))))

; Shared SSA state for each proof. Fields are the next unused identity,
; child counts, labels, adjacency rows and the abstract stdout transcript.
(defun world ((c node)) node (at (proof c) 8))
(defun field ((i i64)) str
  (cond ((= i 0) "Int")
        ((= i 1) "(Array Int (_ BitVec 64))")
        ((= i 2) "(Array Int String)")
        ((= i 3) "(Array Int (Array (_ BitVec 64) Int))")
        (else "String")))
(defun unknown-field ((c node) (i i64)) str
  (let* ((id (unique c))) (emit-smt c (smt2 "declare-const" id (field i))) id))
(defun state-at ((c node) (i i64)) str (get (world c) i))
(defun set-field ((c node) (i i64) (rhs str)) unit
  (let* ((id (unknown-field c i)) (old (state-at c i)))
    (assume c (smt2 "=" id (smt3 "ite" (tag c) rhs old)))
    (put-state c i id)))
(defun put-state ((c node) (i i64) (id str)) unit (set-at! (world c) i (node id)))
(defun begin-state ((c node)) unit
  (push! (proof c) (node ""))
  (push! (proof c) (node ""))
  (push! (proof c) (node ""))
  (fold (i 0 5) (unused 0) (put (world c) (unknown-field c i)) 0)
  (assume c (smt2 ">=" (state-at c 0) "1"))
  (assume c (smt2 "=" (state-at c 4) "\"\""))
  (emit-smt c "(declare-fun valid64 (String) Bool)")
  (emit-smt c "(declare-fun parse64 (String) (_ BitVec 64))")
  (emit-smt c "(declare-fun format64 ((_ BitVec 64)) String)")
  (emit-smt c "(declare-fun byteFrom (String (_ BitVec 64)) (_ BitVec 64))")
  (emit-smt c "(declare-fun asciiLower (String) String)")
  (emit-smt c "(declare-fun argv ((_ BitVec 64)) String)"))
(defun mark-state ((c node) (kind str)) unit
  (let* ((flag (at (proof c) 9)))
    (if (and (found flag) (not (= (tag flag) kind)))
      (issue c "E_UNSUPPORTED" "recursion combined with mutable state or I/O") (set-tag! flag kind))))
(defun node-domain ((c node) (id str)) str
  (smt2 "and" (smt2 ">=" id "0") (smt2 "<" id (state-at c 0))))
(defun select-at ((c node) (i i64) (a str)) str (smt2 "select" (state-at c i) a))
(defun store-at ((c node) (i i64) (a str) (v str)) unit
  (set-field c i (smt3 "store" (state-at c i) a v)))
; Each active loan has a distinct descriptor for the same symbolic
; identity. Non-view accesses must prove separation whenever either
; party writes. Keep loans across calls, even when lexical scope changes.
(defun prove-access ((c node) (v node) (write bool)) unit
  (fold (j 3 (size c)) (k 0)
    (let ((loan (at c j)))
      (when (and (not (same-node? (at loan 0) v)) (or write (= (tag loan) "write")))
        (prove c (smt2 "distinct" (tag v) (get loan 0)) "conflicting node borrow")) 0))
  (progn0))
(defun symbolic-borrow ((c node) (x node)) node
  (let* ((b (at x 1)) (v (symbolic c (at b 1))) (view (copy v))
         (mut (= (head x) "with-borrow-mut"))
         (inner (with-vars c (add (copy (vars c)) (one (head b) view)))))
    (mark-state c "effects")
    (prove-access c v mut)
    (push! inner (one (if mut "write" "read") view))
    (let* ((last (oc-last-use (module c) x true)) (stop (+ last 1)))
      (if (and (> last 0) (< stop (size x)))
        (progn
          (fold (i 2 stop) (k 0) (symbolic inner (at x i)) 0)
          (symbolic-seq c x stop))
        (symbolic-seq inner x 2)))))
(defun symbolic-graph ((c node) (op str) (args node)) node
  (require (not (= (tag (active c)) "pure")) "E_EFFECT: heap access in abstract callback")
  (mark-state c "effects")
  (when (or (node-reader? op) (node-writer? op))
    (prove-access c (at args 0) (node-writer? op))
    (when (= op "join")
      (fold (j 3 (size c)) (k 0)
        (when (= (get c j) "write") (issue c "E_UNSUPPORTED" "join may read an exclusively borrowed child")) 0)
      (progn0)))
  (let* ((a (get args 0)) (n (smt2 "bvand" (select-at c 1 a) (bv 9223372036854775807))))
    (cond
      ((= op "node")
       (let* ((id (state-at c 0)))
         (store-at c 1 id (bv 0)) (store-at c 2 id a)
         (set-field c 0 (smt2 "+" id "1")) (scalar-val "node" id)))
      ((= op "same-node?") (condition c (smt2 "=" a (get args 1))))
      ((= op "size") (term c (node "i64") n))
      ((= op "tag") (byte-string c (select-at c 2 a)))
      ((= op "set-tag!") (store-at c 2 a (get args 1)) (void-val))
      ((= op "join") (arbitrary c (node "str")))
      (else
       (let* ((append? (= op "push!")) (i (if append? n (get args 1)))
              (row (select-at c 3 a)))
         (if append?
           (prove c (smt2 "bvult" n (bv 9223372036854775807)) "child count fits i64")
           (check-index c i n "child index in bounds"))
         (if (= op "at")
           (let* ((v (term c (node "node") (smt2 "select" row i))))
             (assume c (smt2 "=>" (tag c) (node-domain c (tag v)))) v)
           (progn
             (store-at c 3 a (smt3 "store" row i (get args (if append? 1 2))))
             (if append? (store-at c 1 a (smt2 "bvadd" n (bv 1))) (progn0))
             (void-val))))))))

; I/O is modeled as requests and successful replies. Verification never
; executes program-supplied files, C or solver requests.
(defun stdout-text ((c node) (v node)) str
  (let* ((ty (get v 0)) (s (tag v)))
    (cond ((= ty "str") s)
          ((= ty "bool") (smt3 "ite" s "\"true\"" "\"false\""))
          ((= ty "i64") (decimal-term s))
          ((= ty "unit") "\"()\"")
          (else (tag (arbitrary c (node "str")))))))
(defun symbolic-io ((c node) (op str) (args node)) node
  (require (= (tag (active c)) "normal") "E_EFFECT: I/O in abstract callback or theorem")
  (let* ((a (get args 0)))
    (cond
      ((= op "arg")
       (check-index c a "argc" "argument index in bounds")
       (byte-string c (smt1 "argv" a)))
      ((or (= op "read-file") (= op "z3-query"))
       (prove c (smt2 "distinct" a "\"\"") (cat op " nonempty request"))
       (arbitrary c (node "str")))
      ((= op "native-build")
       (let* ((src (get args 1)) (dest (get args 2)))
         (prove c (smt2 "distinct" a "\"\"") "nonempty C source")
         (prove c (smt2 "distinct" src "\"\"") "nonempty source path")
         (prove c (smt2 "distinct" dest "\"\"") "nonempty output path")
         (prove c (smt2 "distinct" dest src) "output would overwrite source")
         (void-val)))
      ((= op "native-run")
       (prove c (smt2 "distinct" a "\"\"") "nonempty C source")
       (prove c (smt2 "bvule" (get args 1) "argc") "argument offset in bounds")
       (set-field c 4 (tag (arbitrary c (node "str")))) (void-val))
      (else
       (let* ((chunk (if (= op "write") a
                       (smt2 "str.++" (stdout-text c (at args 0)) (quoted-bytes "\n")))))
         (set-field c 4 (smt2 "str.++" (state-at c 4) chunk)) (void-val))))))


; General loop cutpoint. Forget the heap, retaining only object validity,
; the invariant and the path condition. No loop is proved by finite unrolling.
(defun havoc ((c node)) unit
  (let* ((before (state-at c 0)))
    (fold (i 0 5) (dummy 0) (set-field c i (unknown-field c i)) 0)
    (assume c (smt2 ">=" (state-at c 0) before))))
(defun unchanged? ((c node) (snapshot node)) bool
  (fold (i 0 5) (ok true) (and ok (= (get snapshot i) (state-at c i)))))
(defun guard-value ((c node) (guard node)) str
  (let* ((flag (at (proof c) 10)))
    (set-tag! flag "reading")
    (let* ((test (symbolic c guard)))
      (set-tag! flag "") (tag test))))
(defun symbolic-while ((c node) (x node)) node
  (require (and (> (size x) 4) (= (head (at x 2)) "invariant")
                (= (head (at x 3)) "decreases"))
    "E_TERMINATION: while requires invariant and decreases")
  (mark-state c "effects")
  (let* ((guard (at x 1)) (inv (at (at x 2) 1)) (rank (at (at x 3) 1)))
    (prove c (tag (symbolic c inv)) "initial while invariant")
    (havoc c)
    (let* ((head-state (copy (world c))) (ok (tag (symbolic c inv)))
           (head-path (under c ok)) (go (guard-value head-path guard))
           (step (under head-path go)) (old (tag (symbolic step rank))))
      (prove step (smt2 "bvsge" old (bv 0)) "nonnegative while measure")
      (symbolic-seq step x 4)
      (prove step (tag (symbolic step inv)) "while invariant preservation")
      (let* ((again (under step (guard-value step guard))))
        (prove again (smt2 "bvslt" (tag (symbolic again rank)) old) "strictly decreasing while measure"))
      (set-at! (proof c) 8 head-state)
      (assume c (smt2 "=>" (tag c) (smt2 "and" ok (smt1 "not" go))))
      (void-val))))

(defun compile-while ((f node) (x node)) node
  (let* ((annotated (and (> (size x) 2) (= (head (at x 2)) "invariant"))))
    (if annotated
      (progn
        (require (and (> (size x) 4) (= (head (at x 3)) "decreases"))
          "E_TERMINATION: expected decreases after invariant")
        (obligation f (at x 2) "bool" false)
        (obligation f (at x 3) "i64" false))
      (progn0))
    (line f "for(;;){")
    (let* ((before (size (oc-moves f))) (begin (arm-mark f)) (test (expr f (at x 1))) (skip (arm-test f test false)))
      (expect test (node "bool"))
      (line f (cat3 "if(!" (tag test) ".n)break;"))
      (sequence f x (if annotated 4 2) (missing))
      (oc-back-edge f (scope f) before)
      (arm-back f begin) (arm-here f skip))
    (line f "}") (arm-number f "unit" 0)))


(defun symbolic-primitive ((c node) (op str) (args node) (ty node)) node
  (let* ((a (if (> (size args) 0) (get args 0) ""))
         (b (if (> (size args) 1) (get args 1) "")) (pure (not (= (tag (active c)) "normal"))))
    (cond
      ((and pure (or (= op "print") (= op "argc") (= op "arg-int-or") (= op "gc")))
       (issue c "E_EFFECT" (cat "effect in proof or callback: " op)) (missing))
      ((= op "gc") (void-val))
      ((= op "print")
       (when (= (get (at args 0) 0) "node") (prove-access c (at args 0) false))
       (symbolic-io c op args))
      ((= op "assert") (prove c a "assertion") (void-val))
      ((= op "argc") (integer-val "argc"))
      ((= op "arg-int-or")
       (let* ((test (smt2 "and" (smt2 "bvsge" a (bv 0)) (smt2 "bvslt" a "argc")))
              (v (merge-values c test (arbitrary c ty) (at args 1))))
         (witness c "arg-int-or" v) v))
      ((= op "length") (integer-val a))
      ((= op "endp") (condition c (smt2 "=" a (bv 0))))
      ((= op "cons")
       (prove c (smt2 "bvslt" b (bv 9223372036854775807)) "list length fits i64")
       (term c ty (smt2 "bvadd" b (bv 1))))
      ((or (= op "car") (= op "cdr"))
       (prove c (smt2 "bvsgt" a (bv 0)) "nonempty list")
       (if (= op "car") (arbitrary c ty) (term c ty (smt2 "bvsub" a (bv 1)))))
      ((= op "not") (condition c (smt1 "not" a)))
      ((and (= op "-") (= (size args) 1)) (term c ty (smt1 "bvneg" a)))
      ((or (= op "+") (= op "*"))
       (let* ((plus (= op "+")))
         (fold (i 0 (size args)) (v (integer-val (bv (if plus 0 1))))
           (term c ty (smt2 (if plus "bvadd" "bvmul") (tag v) (get args i))))))
      ((not (= (binary-op op) ""))
       (if (or (= op "/") (= op "rem"))
         (prove c (smt2 "distinct" b (bv 0)) "nonzero divisor") (progn0))
       (term c ty (smt2 (binary-op op) a
         (if (or (= op "shl") (= op "shr")) (smt2 "bvand" b (bv 63)) b))))
      ((or (= op "cat") (= op "slice") (= op "byte-at") (= op "bytes")
           (= op "lower") (= op "integer") (= op "integer?") (= op "decimal"))
       (symbolic-text c op args))
      ((or (= op "node") (= op "size") (= op "push!") (= op "set-at!")
           (= op "tag") (= op "set-tag!") (= op "same-node?") (= op "at") (= op "join"))
       (symbolic-graph c op args))
      ((or (= op "read-file") (= op "native-run") (= op "native-build")
           (= op "write") (= op "arg") (= op "z3-query"))
       (symbolic-io c op args))
      ((= op "error") (prove c "false" "explicit error reachable") (void-val))
      (else (unsupported c (cat "cannot verify " op))))))
(defun symbolic ((c node) (x node)) node
  (let* ((steps (at (proof c) 5)) (op (head x)) (m (module c))
         (macro (lookup (at m 4) op)) (fn (lookup (at m 1) op)))
    ; A repeated guard may call ordinary helpers. Check the expanded
    ; computation for effects, even in a short-circuited subexpression.
    (if (and (found (at (proof c) 10)) (group? x)
             (or (= op "while") (= op "fold") (= op "node") (= op "set-tag!")
                 (= op "set-at!") (= op "push!") (= op "join") (= op "gc")
                 (= op "print") (= op "write") (= op "arg-int-or") (= op "arg")
                 (= op "read-file") (= op "native-build") (= op "native-run")
                 (= op "native-assemble") (= op "native-step")
                 (= op "z3-query")))
      (issue c "E_EFFECT" (cat "effect in while guard: " op)) (progn0))
    (move steps (+ 1 (pos steps)))
    (require (< (pos steps) 100000) "E_UNSUPPORTED: proof expansion limit")
    (cond ((not (group? x)) (read-symbol c x))
          ((= (size x) 0) (scalar-val "list" (bv 0)))
          ((found macro) (symbolic c (expand-form m x macro)))
          ((or (= op "move!") (= op "share") (= op "unsafe")) (symbolic c (at x 1)))
          ((or (= op "with-borrow") (= op "with-borrow-mut")) (symbolic-borrow c x))
          ((= op "lambda") (symbolic-lambda c x))
          ((= op "function") (named-value c (get x 1)))
          ((= op "funcall")
           (apply-symbolic c (symbolic c (at x 1)) (symbolic-args c x 2)))
          ((found fn) (check-call c (named-value c op) (symbolic-args c x 1) false))
          ((= op "if")
           (let* ((test (tag (symbolic c (at x 1))))
                  (yes (symbolic (under c test) (at x 2)))
                  (no (symbolic (under c (smt1 "not" test)) (at x 3))))
             (merge-values c test yes no)))
          ((= op "implies")
           (symbolic c (add (add (two "(" (node "if") (at x 1)) (at x 2)) (node "true"))))
          ((= op "cond") (symbolic c (cond-tree x 1)))
          ((or (= op "when") (= op "unless"))
           (let* ((test (tag (symbolic c (at x 1)))))
             (symbolic-seq (under c (if (= op "when") test (smt1 "not" test))) x 2) (void-val)))
          ((or (= op "let") (= op "let*")) (symbolic-bind c x))
          ((or (= op "and") (= op "or")) (symbolic-bool c x))
          ((= op "progn") (symbolic-seq c x 1))
          ((= op "%echo") (symbolic c (at x 1)) (void-val))
          ((= op "while") (symbolic-while c x))
          ((= op "fold") (symbolic-fold c x))
          ((= op "list") (symbolic-args c x 1) (scalar-val "list" (bv (- (size x) 1))))
          ((= op "quote") (scalar-val "list" (bv (size (at x 1)))))
          (else (let* ((binding (lookup (at m 0) op)))
            (symbolic-primitive c op (symbolic-args c x 1)
              (if (found binding) (at (at binding 1) 2) (node "bool"))))))))
(defun verify-all ((m node) (claims node) (script node)) i64
  (let* ((count (node "0")))
    ; Check solver availability even for a source with no obligations.
    (require (= (z3-query "(check-sat)\n") "sat\n") "E_SOLVER: solver unavailable")
    (each (at m 1) (lambda ((fn node)) unit
      (compiler-where (at m 8) (at fn 2))
      (let* ((c (context m (tag fn) count "normal")) (ps (at (at fn 2) 2)))
        (check-call c (named-value c (tag fn)) (fresh-params c ps) true)
        (progn0))))
    (each claims (lambda ((x node)) unit
      (compiler-where (at m 8) x)
      (let* ((c (context m (get x 1) count "claim")) (ps (at x 2)) (args (fresh-params c ps)))
        (fold (i 0 (size args)) (dummy 0)
          (push! (vars c) (one (get (at ps i) 0) (at args i))) 0)
        (if (= (size x) 5)
          (let* ((pre (tag (symbolic c (at (at x 3) 1)))))
            (consistent c pre) (assume c pre))
          (progn0))
        (prove c (tag (symbolic c (at x (- (size x) 1)))) "theorem"))))
    (symbolic-seq (context m "script" count "normal") script 0)
    (pos count)))

(defun theorem ((m node) (x node) (claims node)) unit
  (let* ((n (size x)) (ps (at x 2)) (id (get x 1)))
    (available m id)
    (each claims (lambda ((other node)) unit
      (require (not (= (get other 1) id)) "duplicate theorem")))
    (require (or (= n 4) (and (= n 5) (= (head (at x 3)) "requires"))) "bad theorem")
    (require (not (clause? (head (at x (- n 1))))) "missing claim")
    (check-type (signature ps (node "bool")))
    (emit-function m (cat "thm" (decimal (size claims))) ps (node "bool") x 3 (node ""))
    (push! claims x)))

; Shared builds expose only checked numeric leaves. Batch layouts are data,
; never raw C. All offsets, element sizes and names are regenerated here.
(defun ffi-name ((name str)) str
  (let ((parts (node "")))
    (fold (i 0 (bytes name)) (n 0)
      (let ((b (byte-at name i)))
        (require (or (and (>= b 97) (<= b 122)) (and (>= b 48) (<= b 57))
                     (= b 95) (= b 45)) (cat "unsupported export name " name))
        (put parts (if (= b 45) "_" (slice name i (+ i 1)))) 0))
    (join parts "")))
(defun ffi-call ((fn node) (args node)) str
  (cat4 "V v=" (get fn 0) "(num(0)," (cat (c-array args) ");if(v.literal)return 2;")))
(defun ffi-params ((fn node)) node (at (at fn 2) 2))
(defun ffi-scalar ((fn node) (name str)) str
  (let* ((params (node "")) (args (node "")) (ps (ffi-params fn)))
    (fold (i 0 (size ps)) (n 0)
      (let ((id (cat "x" (decimal i))))
        (put params (cat "int64_t " id))
        (put args (cat3 "num(" (if (= (get (at ps i) 1) "bool") (cat "!!" id) id) ")")) 0))
    (put params "int64_t *out")
    (cat4 "int lispect_call_" name (cat3 "(" (join params ",") "){if(!out)return 1;")
          (cat (ffi-call fn args) "*out=v.n;return 0;}"))))
(defun ffi-number ((s str) (limit i64)) i64
  (require (integer? s) "expected integer in batch layout")
  (let ((i (integer s)))
    (require (and (>= i 0) (< i limit)) "batch layout out of range") i))
(defun ffi-input ((spec node) (id str) (args node) (loads node) (checks node)) unit
  (require (and (group? spec) (>= (size spec) 3)) "expected (word stride lane ...)")
  (let* ((kind (head spec))
         (width (cond ((= kind "u16") 2) ((= kind "u32") 4) ((= kind "i64") 8) (else 0)))
         (ty (cond ((= width 2) "uint16_t") ((= width 4) "uint32_t") (else "int64_t")))
         (stride (ffi-number (get spec 1) 65537))
         (step (decimal (* stride width))))
    (require (and (> width 0) (> stride 0)) "expected u16/u32/i64 and a positive stride")
    (put checks (cat4 "if((n&&!b" id (cat3 ")||n>z" id "/") (cat step ")return 1;")))
    (fold (i 2 (size spec)) (unused 0)
      (let* ((offset (decimal (* width (ffi-number (get spec i) stride))))
             (x (cat "v" (decimal (size args)))))
        (put loads (cat4 ty " " x (cat3 ";memcpy(&" x ",buffers[")))
        (put loads (cat4 id "]+i*" step (cat4 "+" offset ",sizeof " (cat x ");"))))
        (put args (cat3 "num(" x ")")) 0))
    (progn0)))
(defun ffi-batch ((table node) (spec node) (jobs str)) str
  (require (and (group? spec) (>= (size spec) 3) (<= (size spec) 34)
                (or (= (head spec) "sum") (= (head spec) "any"))) "invalid batch operation")
  (let* ((fn (lookup table (get spec 1))) (any (= (head spec) "any"))
         (name (cat4 "lispect_" (head spec) "_" (ffi-name (get spec 1))))
         (params (node "")) (pointers (node "")) (args (node "")) (loads (node "")) (checks (node "")))
    (require (found fn) "unknown batch function")
    (require (= (get (at fn 2) 3) (if any "bool" "i64")) "wrong batch result type")
    (each (ffi-params fn) (lambda ((p node)) unit (require (= (get p 1) "i64") "expected i64 batch argument")))
    (fold (i 2 (size spec)) (n 0)
      (let ((id (decimal (- i 2))))
        (put params (cat4 "const unsigned char *b" id ",size_t z" id))
        (put pointers (cat "b" id))
        (ffi-input (at spec i) id args loads checks) 0))
    (require (= (size args) (size (ffi-params fn))) "wrong batch argument count")
    (let ((out (node "")))
      (put out (cat3 "static int " name "_range(const unsigned char *const *buffers,size_t lo,size_t hi,uint64_t *out){"))
      (put out "uint64_t total=0;for(size_t i=lo;i<hi;++i){")
      (put out (join loads "")) (put out (ffi-call fn args))
      (put out (if any "if(v.n){total=1;break;}" "total+=(uint64_t)v.n;"))
      (put out "}*out=total;return 0;}")
      (put out (cat4 "int " name "(size_t n," (cat (join params ",") ",uint64_t *out){")))
      (put out "if(!out)return 1;")
      (put out (join checks "\n"))
      (put out (cat3 "const unsigned char *buffers[]={" (join pointers ",") "};"))
      (put out (if (or any (= jobs "1"))
                  (cat3 "return " name "_range(buffers,0,n,out);}")
                  (cat4 "return lp_sum_ranges(" name "_range,buffers,n,out," (cat jobs ");}"))))
      (join out "\n"))))
(defun shared-source ((m node) (code str) (opts node)) str
  (let* ((table (at m 1)) (names (node "")) (out (node "")))
    (require (> (size table) 0) "no functions to export")
    (put out "#define LISPECT_SHARED") (put out code)
    (each table (lambda ((fn node)) unit
      (let ((name (ffi-name (tag fn))))
        (require (not (found (lookup names name))) "duplicate export name")
        (put names name) (put out (ffi-scalar fn name)))))
    (each (read-all (get (at opts 0) 0)) (lambda ((spec node)) unit
      (put out (ffi-batch table spec (get opts 0)))))
    (join out "\n")))

; Keep diagnostic locations separate from the syntax checked by both backends.
(defun compiler-where ((lines node) (x node)) unit
  (when (= (tag lines) "json")
    (fold (i 0 (size lines)) (n 0)
      (let ((entry (at lines i)))
        (when (same-node? x (at entry 0)) (diagnostic-at "" (pos entry) true)) 0))
    (progn0)))
; The reader keeps lines in source order. Rewritten forms may no longer
; match the ordinal, so retain the identity search for that case.
(defun form-where ((lines node) (x node) (i i64)) unit
  (when (= (tag lines) "json")
    (if (and (< i (size lines)) (same-node? x (at (at lines i) 0)))
      (diagnostic-at "" (pos (at lines i)) true)
      (compiler-where lines x))))
(defun each-form ((forms node) (lines node) (visit (fn (node) unit))) unit
  (fold (i 0 (size forms)) (n 0)
    (let ((x (at forms i))) (form-where lines x i) (funcall visit x) 0))
  (progn0))
(defun script-where ((m node) (body node) (x node)) unit
  (when (and (> (size m) 9) (same-node? body (at m 9)))
    (compiler-where (at m 8) (if (= (head x) "%echo") (at x 1) x))))

(defun compile-file ((src str) (forms node) (op str) (opts node)) str
  (let* ((m (add (add (two "" (library) (node "")) (node "")) (node "")))
         (script (node "(")) (claims (node "")))
    (when (= (get opts 1) "safe") (set-tag! (at m 0) "safe"))
    (push! m (node "0"))
    (push! m (at opts 0))
    (when (begins (get opts 6) "arm64")
      (set-tag! m "arm64") (push! m (arm-unit))
      (when (/= (get opts 6) "arm64") (push! (at m 6) (at opts 6))))
    (if (> (size opts) 7) (push! m (at opts 7)) (progn0))
    (when (= (size m) 6) (push! m (missing)))
    (index-library m (size forms))
    (each-form forms (at opts 5) (lambda ((x node)) unit
      (cond ((= (head x) "defmacro") (declare-macro m x))
            ((= (head x) "defun") (declare-fn m x))
            ((= (head x) "defthm") (progn0))
            ((= op "emit-eval") (push! script (two "(" (node "%echo") x)))
            (else (push! script x)))))
    (push! m (at opts 5)) (push! m (share script))
    (each-form forms (at opts 5) (lambda ((x node)) unit
      (cond ((= (head x) "defun")
             (emit-function m (get (named-lookup (at m 7) (get x 1)) 0) (at x 2) (at x 3) x 4 (node "")))
            ((= (head x) "defthm") (theorem m x claims))
            (else (progn0)))))
    (push! script (one "(" (node "progn")))
    (emit-function m "entry" (node "(") (node "unit") script 0 (node ""))
    (if (or (= op "verify") (= (get opts 1) "yes") (= (get opts 1) "safe")
            (and (> (size claims) 0) (not (= op "check"))))
      (move opts (verify-all m claims script)) (progn0))
    (move (at opts 2) (size (at m 1))) (move (at opts 3) (size claims))
    (move (at opts 4) (- (size script) 1))
    (let* ((code (cat4 (if (= (tag m) "parallel") "#define LISPECT_PARALLEL\n" "")
      "#include \"lispect.h\"\n" (join (at m 2) "\n") (cat "\n" (join (at m 3) "\n")))))
      (validate-mode src (cat code "\n") (get opts 0) (= op "emit-eval") (> (size opts) 7))
      (cond ((= (tag m) "arm64") (ao-promote-lists m forms) (arm-link (at m 6)))
            ((> (size (at opts 0)) 0)
             (require (= (size script) 1) "scripts cannot be exported")
             (shared-source m code opts))
            (else code)))))

; BEGIN PACKED FRONTEND
; Streaming typed lowering. Token indices name subtrees, locations include
; both the type and the frame offset. The runtime checks every operand and
; emits the same words as arm64.lisp. A rejected operation restarts using
; the general translator. See the numeric service table in arm64-packed.h.
(defun pack-step ((op i64) (x i64) (y i64)) i64 (unsafe (native-step op x y)))
(defun pack-child ((x i64) (i i64)) i64 (pack-step 1 x i))
(defun pack-end ((x i64)) i64 (pack-step 2 x 0))
(defun pack-count ((x i64)) i64 (pack-step 3 x 0))
(defun pack-check ((ok bool)) i64 (if ok 0 (pack-step 99 0 0)))
(defun pack-sequence ((start i64) (end i64) (tail bool)) i64
  (pack-check (< start end))
  (let ((next (pack-end start)))
    (if (= next end) (pack-at start tail)
      (let ((base (pack-step 9 0 0)))
        (pack-expr start)
        (pack-step 10 base 0)
        (pack-sequence next end tail)))))
(defun pack-args ((x i64) (start i64)) i64
  (fold (i start (pack-count x)) (arg (pack-child x start))
    (pack-step 5 (pack-expr arg) 0) (pack-end arg)))
(defun pack-branch ((x i64) (end i64) (multi bool) (tail bool)) i64
  (pack-check (if multi (>= (pack-count x) 2) (= (pack-count x) 4)))
  (if (and multi (= (pack-end x) end))
    (progn (pack-step 20 x 0) (pack-sequence (pack-child x 1) end tail))
    (let* ((test (pack-expr (pack-child x (if multi 0 1))))
           (skip (pack-step 11 test 0))
           (yes (if multi (pack-sequence (pack-child x 1) (pack-end x) tail)
                          (pack-at (pack-child x 2) tail)))
           (slot (pack-step 12 0 0))
           (dst (pack-step 13 slot yes))
           (done (pack-step 14 skip 0))
           (no (if multi (pack-branch (pack-end x) end true tail)
                         (pack-at (pack-child x 3) tail))))
      (pack-step 13 dst no)
      (pack-step 15 done 0)
      dst)))
(defun pack-bind ((x i64) (serial bool) (tail bool)) i64
  (let* ((pairs (pack-child x 1)) (saved (pack-step 16 0 0))
         (slot (pack-step 12 0 0)) (base (pack-step 9 0 0)))
    (fold (i 0 (pack-count pairs)) (pair (+ pairs 1))
      (pack-check (= (pack-count pair) 2))
      (pack-step 17 (+ pair 1) (pack-expr (pack-child pair 1)))
      (when serial (pack-step 18 0 0))
      (pack-end pair))
    (pack-step 18 0 0)
    (let ((dst (pack-step 13 slot (pack-sequence (pack-end pairs) (pack-end x) tail))))
      (pack-step 10 base 0) (pack-step 19 saved 0) dst)))
(defun pack-fold ((x i64)) i64
  (let* ((r (pack-child x 1)) (a (pack-child x 2)))
    (pack-check (and (= (pack-count r) 3) (= (pack-count a) 2)))
    (let* ((lo (pack-expr (pack-child r 1))) (hi (pack-expr (pack-child r 2)))
           (init (pack-expr (pack-child a 1))) (saved (pack-step 16 0 0))
           (idx (pack-step 13 (pack-step 12 0 0) lo))
           (acc (pack-step 13 (pack-step 12 0 0) init)))
      (pack-step 17 (+ r 1) idx) (pack-step 17 (+ a 1) acc) (pack-step 18 0 0)
      (let* ((test (pack-step 21 idx hi))
             (updated (pack-sequence (pack-end a) (pack-end x) false)))
        (pack-step 13 acc updated) (pack-step 22 idx test)
        (pack-step 19 saved 0) acc))))
(defun pack-while ((x i64)) i64
  (let* ((plain (pack-step 23 x 0))
         (body (if (/= plain 0) plain
                 (progn
                   (pack-step 35 (pack-expr (pack-child (pack-child x 2) 1))
                                   (pack-expr (pack-child (pack-child x 3) 1)))
                   (pack-child x 4))))
         (begin (pack-step 24 0 0))
         (guard (pack-expr (pack-child x 1))) (stop (pack-step 11 guard 0)))
    (pack-sequence body (pack-end x) false)
    (pack-step 25 begin stop)
    (pack-step 7 0 5)))
(defun pack-expr ((x i64)) i64 (pack-at x false))
; Only a direct call in a result position can reuse the named frame.
; The workspace checks the target and signature before emitting a jump.
(defun pack-at ((x i64) (tail bool)) i64
  (let ((op (pack-step 0 x 0)))
    (cond
      ((= op 0) (pack-step 4 x 0))
      ((= op 1) (pack-args x 1) (pack-step (if tail 37 6) x 0))
      ((or (= op 2) (= op 3)) (pack-bind x (= op 3) tail))
      ((= op 4) (pack-branch x (pack-end x) false tail))
      ((= op 5) (pack-branch (pack-child x 1) (pack-end x) true tail))
      ((or (= op 6) (= op 7))
       (let ((dst (pack-step 7 (if (= op 6) 1 0) 2)))
         (fold (i 1 (pack-count x)) (p (+ x 2))
           (let ((done (pack-step 11 dst (- op 6))))
             (pack-step 13 dst (pack-at p (and tail (= (pack-end p) (pack-end x)))))
             (pack-step 15 done 0) (pack-end p)))
         dst))
      ((or (= op 8) (= op 9))
       (fold (i 1 (pack-count x)) (a (pack-step 7 (- op 8) 1))
         (pack-step (if (= op 8) 26 27) a (pack-expr (pack-child x i)))))
      ((or (= op 10) (= op 11))
       (pack-check (= (pack-count x) 3))
       (pack-step (+ op 18) (pack-expr (pack-child x 1)) (pack-expr (pack-child x 2))))
      ((= op 12) (pack-fold x))
      ((= op 13) (pack-while x))
      ((= op 14)
       (let ((body (pack-step 30 x 0)))
         (pack-step 31 (pack-sequence body (pack-end x) false) 0)))
      ((= op 15)
       (let ((fn (pack-expr (pack-child x 1))))
         (pack-args x 2) (pack-step 6 x fn)))
      ((= op 16) (pack-step 32 x 0))
      ((= op 17)
       (if (= (pack-count x) 1) (pack-step 7 0 5)
           (pack-sequence (pack-child x 1) (pack-end x) tail)))
      ((or (= op 18) (= op 19))
       (let ((done (pack-step 11 (pack-expr (pack-child x 1)) (- op 18))))
         (pack-sequence (pack-child x 2) (pack-end x) tail)
         (pack-step 15 done 0) (pack-step 7 0 5)))
      ((= op 20) (pack-check (= (pack-count x) 2)) (pack-step 33 (pack-expr (+ x 2)) 0))
      ((= op 21) (pack-step 36 (pack-step 7 0 1) (pack-expr (+ x 2))))
      ((= op 22) (pack-expr (pack-child x 1)))
      (else (pack-step 99 0 0)))))
(defun pack-body ((x i64)) i64
  (pack-sequence (pack-step 34 x 0) (pack-end x) true))
; END PACKED FRONTEND
; BEGIN ARM64 OPTIMIZER
; Numeric lowering for the direct ARM64 backend. Run only after the normal
; emitter has typechecked the complete step. Its original loop handles the
; tail and remains the fallback for unsupported operations or register pressure.
; An IR value holds payload, dependencies (index=1, carry=2, row=4), register,
; last consumer, operands and an intern number. Share only total expressions.
(defun ao-deps ((v node)) i64 (pos (at v 1)))
(defun ao-reg ((v node)) i64 (pos (at v 2)))
(defun ao-args ((v node)) node (at v 4))
(defun ao-arg ((v node) (i i64)) node (at (ao-args v) i))
(defun ao-value ((c node) (op str) (s str) (args node)) node
  (let* ((table (at c 0)) (key (cat4 op ":" s (fold (i 0 (size args)) (k "")
                        (cat3 k ":" (get (at args i) 5)))))
         (old (lookup table key)))
    (if (found old) (at old 0)
      (let* ((dep (fold (i 0 (size args)) (d (if (= op "index") 1 (if (= op "carry") 2 (if (= op "row") 4 0))))
                    (logior d (ao-deps (at args i)))))
             (v (two op (node s) (iv-num dep))))
        (put v "-1") (put v "-1") (push! v args) (put v (decimal (size table)))
        (push! table (one key v)) v))))
(defun ao-const ((c node) (n i64)) node (ao-value c "imm" (decimal n) (node "")))
(defun ao-is ((v node) (n i64)) bool (and (= (tag v) "imm") (= (get v 0) (decimal n))))
(defun ao-stop ((c node)) node (move c 0) (ao-const c 0))
(defun ao-bin ((c node) (op str) (l node) (r node)) node
  (cond ((and (= (tag l) "imm") (= (tag r) "imm") (/= (ao-op op) 0)
              (not (or (= op "shl") (= op "shr"))))
         (let ((a (integer (get l 0))) (b (integer (get r 0))))
           (ao-const c (cond ((= op "+") (+ a b)) ((= op "-") (- a b)) ((= op "*") (* a b))
                             ((or (= op "and") (= op "logand")) (logand a b))
                             ((or (= op "or") (= op "logior")) (logior a b))
                             (else (logxor a b))))))
        ((and (or (= op "+") (= op "logior") (= op "logxor")) (ao-is l 0)) r)
        ((and (or (= op "+") (= op "-") (= op "logior") (= op "logxor")) (ao-is r 0)) l)
        ((and (or (= op "*") (= op "and")) (ao-is l 1)) r)
        ((and (or (= op "*") (= op "and")) (ao-is r 1)) l)
        ((= op "<") (ao-bin c ">" r l))
        ((= op "<=") (ao-bin c ">=" r l))
        (else (ao-value c op "" (two "" l r)))))
(defun ao-select ((c node) (test node) (yes node) (no node)) node
  (cond ((ao-is test 1) yes) ((ao-is test 0) no) ((same-node? yes no) yes)
        ((and (or (= (tag test) ">") (= (tag test) ">="))
              (same-node? yes (ao-arg test 0)) (same-node? no (ao-arg test 1)))
         (ao-bin c "max" yes no))
        ((and (or (= (tag test) ">") (= (tag test) ">="))
              (same-node? no (ao-arg test 0)) (same-node? yes (ao-arg test 1)))
         (ao-bin c "min" yes no))
        (else (ao-value c "if" "" (add (two "" test yes) no)))))
; Recognize the total Euclidean recurrence by its entire typed body. Every
; nonzero divisor strictly reduces the remainder magnitude. No calls, guards
; or effects can be discarded by this pattern.
(defun ao-euclid? ((d node)) bool
  (and (= (size d) 5) (= (get d 3) "i64") (= (size (at d 2)) 2)
    (let* ((ps (at d 2)) (a (head (at ps 0))) (b (head (at ps 1))) (body (at d 4)))
      (and (= (get (at ps 0) 1) "i64") (= (get (at ps 1) 1) "i64")
           (iv-arity body "if" 3) (iv-arity (at body 1) "=" 2)
           (= (get (at body 1) 1) b) (= (get (at body 1) 2) "0") (= (get body 2) a)
           (iv-arity (at body 3) (get d 1) 2) (= (get (at body 3) 1) b)
           (let ((r (at (at body 3) 2)))
             (and (iv-arity r "rem" 2) (= (get r 1) a) (= (get r 2) b)))))))
; Actuals are evaluated in the caller's environment, exactly once. The
; callee sees only its formals. No guards, effects, partial operations or
; recursively expanding calls may survive speculation.
(defun ao-inline ((c node) (env node) (x node) (depth i64)) node
  (let* ((b (named-lookup (at (at (at c 1) 0) 7) (head x))))
    (if (or (>= depth 5) (/= (size b) 3)) (ao-stop c)
      (let* ((d (at b 2)) (ps (at d 2)) (bindings (node "")))
        (if (and (= (get c 2) "scalar") (= (size x) 3) (ao-euclid? d))
          (ao-bin c "euclid" (ao-expr c env (at x 1) depth) (ao-expr c env (at x 2) depth))
        (if (or (/= (size d) 5) (not (stack-leaf? d 0)) (/= (size x) (+ (size ps) 1)))
          (ao-stop c)
          (progn
            (fold (i 0 (size ps)) (k 0)
              (push! bindings (one (head (at ps i)) (ao-expr c env (at x (+ i 1)) depth))) 0)
            (ao-expr c bindings (at d 4) (+ depth 1)))))))))
(defun ao-expr ((c node) (env node) (x node) (depth i64)) node
  (let ((op (head x)) (s (tag x)))
    (when (> (pos c) 0) (move c (- (pos c) 1)))
    (cond ((= (pos c) 0) (ao-stop c))
          ((and (group? x) (found (lookup (at (at (at c 1) 0) 4) op))) (ao-stop c))
          ((integer? s) (ao-const c (integer s)))
          ((= s "true") (ao-const c 1))
          ((= s "false") (ao-const c 0))
          ((not (group? x))
           (let ((b (lookup env s))) (if (and (found b) (found (at b 0))) (at b 0) (ao-stop c))))
          ((and (or (= op "let") (= op "let*")) (= (size x) 3))
           (let ((local (copy env)) (pairs (at x 1)))
             (each pairs (lambda ((p node)) unit
               (push! local (one (head p)
                 (cond ((and (> (size c) 3) (same-node? x (at c 3)) (= (head p) "x"))
                        (ao-value c "index" "" (node "")))
                       ((and (> (size c) 3) (same-node? x (at c 3)) (= (head p) "y"))
                        (ao-value c "row" "" (node "")))
                       (else (ao-expr c (if (= op "let*") local env) (at p 1) depth)))))))
             (ao-expr c local (at x 2) depth)))
          ; iv-emit shares each clipped endpoint with its comparison.
          ; In the two-exclusion step visit each operand once, within
          ; the same 240-node limit. Never combine separate evaluations.
          ((and (> (size (at c 2)) 0) (iv-arity x "if" 3)
                (or (iv-arity (at x 1) "<" 2) (iv-arity (at x 1) ">" 2))
                (same-node? (at (at x 1) 1) (at x 2)) (same-node? (at (at x 1) 2) (at x 3)))
           (ao-bin c (if (= (head (at x 1)) "<") "min" "max")
                   (ao-expr c env (at x 2) depth) (ao-expr c env (at x 3) depth)))
          ((= op "if")
           (ao-select c (ao-expr c env (at x 1) depth) (ao-expr c env (at x 2) depth)
                        (ao-expr c env (at x 3) depth)))
          ((or (= op "+") (= op "*") (= op "and") (= op "or"))
           (fold (i 1 (size x)) (a (ao-const c (if (or (= op "+") (= op "or")) 0 1)))
             (ao-bin c op a (ao-expr c env (at x i) depth))))
          ((and (= op "-") (= (size x) 2)) (ao-bin c "-" (ao-const c 0) (ao-expr c env (at x 1) depth)))
          ((or (= op "not") (and (= op "root20") (= (get c 2) "interval")))
           (ao-value c op "" (one "" (ao-expr c env (at x 1) depth))))
          ; A literal nonzero divisor is safe even in a speculative branch.
          ((and (= (get c 2) "scalar") (iv-arity x "rem" 2)
                (integer? (get x 2)) (/= (integer (get x 2)) 0))
           (ao-bin c "rem" (ao-expr c env (at x 1) depth) (ao-const c (integer (get x 2)))))
          ((and (scalar-op? op) (= (size x) 3))
           (ao-bin c op (ao-expr c env (at x 1) depth) (ao-expr c env (at x 2) depth)))
          (else (ao-inline c env x depth)))))
; Topological order with loop invariants first. A value needed by the
; loop on every trip must stay resident even after its last textual use.
(defun ao-visit ((v node) (fixed node) (loop node)) unit
  (when (= (get v 3) "-1")
    (move (at v 3) 0)
    (each (ao-args v) (lambda ((a node)) unit (ao-visit a fixed loop)))
    (push! (if (= (ao-deps v) 0) fixed loop) v)))
(defun ao-allocate ((v node) (pool node) (i i64)) bool
  (let ((slot (fold (j 0 (size pool)) (k -1)
                (if (and (< k 0) (< (pos (at pool j)) i)) j k))))
    (if (< slot 0) false
      (progn (move (at v 2) (if (< slot 24) (+ 4 slot) (- slot 22)))
             (set-at! pool slot (at v 3)) true))))
(defun ao-schedule-pass ((root node) (vector bool) (hoist bool) (wide-rows bool)) node
  (let* ((fixed (node "")) (loop (node "")) (pool (node "")))
    (ao-visit root (if hoist fixed loop) loop)
    (let* ((n (size fixed)) (seq (copy fixed)) (count (+ n (size loop))))
      (each loop (lambda ((v node)) unit (when (= (ao-deps v) 4) (push! seq v))))
      (each loop (lambda ((v node)) unit (unless (= (ao-deps v) 4) (push! seq v))))
      (fold (i 0 count) (k 0)
        (each (ao-args (at seq i)) (lambda ((a node)) unit
          (move (at a 3) (if (or (and hoist (>= i n) (= (ao-deps a) 0))
                               (and (= (ao-deps a) 4) (/= (ao-deps (at seq i)) 4))) count i)))) 0)
      (move (at root 3) count)
      ; The generic slot loader reserves x12 to materialize large offsets.
      ; A checked row reduction has no vector carry operand. Its only
      ; reserved vectors are v0/v1 (restart/mask) and v28..v31 (x,
      ; stride, sum, y). Append v27,v2,v3 in that order after v4..v26.
      (when wide-rows
        (require (and vector hoist (= (logand (ao-deps root) 2) 0))
                 "E_TRANSLATION: invalid interval register set"))
      (fold (i 4 (if wide-rows 30 (if vector 27 16))) (k 0)
        (put pool (if (and (not vector) (= i 12)) (decimal count) "-1")) 0)
      (if (fold (i 0 count) (ok true)
            (let ((v (at seq i)))
              (cond ((= (tag v) "index") (move (at v 2) (if vector 28 0)) ok)
                    ((= (tag v) "row") (move (at v 2) 31) ok)
                    ((= (tag v) "carry") (move (at v 2) 2) ok)
                    (else (and ok (ao-allocate v pool i))))))
        (progn (move seq n) seq) (missing)))))
; A large set of invariant constants can exhaust the scalar register pool.
; Retry in dependency order, materializing values inside the loop. The
; scalar path has no row dependencies and needs no extra spills.
(defun ao-reset-schedule ((v node)) unit
  (when (/= (get v 3) "-1")
    (move (at v 3) -1) (move (at v 2) -1)
    (each (ao-args v) (lambda ((x node)) unit (ao-reset-schedule x)))))
(defun ao-schedule ((root node) (vector bool)) node
  (let ((scheduled (ao-schedule-pass root vector true false)))
    (if (or vector (found scheduled)) scheduled
      (progn (ao-reset-schedule root) (ao-schedule-pass root false false false)))))
(defun ao-rr ((f node) (base i64) (d i64) (a i64) (b i64)) unit
  (arm-word f (+ base d (shl a 5) (shl b 16))))
(defun ao-jump ((f node) (pc i64) (target i64) (op i64)) unit
  (let ((word (+ op (shl (logand (- target pc) 524287) 5))))
    (if (= pc (arm-pc f)) (arm-word f word) (arm-patch f pc word))))
(defun ao-op ((op str)) i64
  (cond ((= op "+") 2332033024) ((= op "-") 3405774848) ((= op "*") 2600500224)
        ((or (= op "logand") (= op "and")) 2315255808)
        ((or (= op "logior") (= op "or")) 2852126720)
        ((= op "logxor") 3388997632) ((= op "shl") 2596282368) ((= op "shr") 2596284416)
        (else 0)))
; Prefer MOVN when the upper halfwords are all ones. For a
; zero-extended negative i32, the W form clears the upper 32 bits.
(defun ao-literal ((o node) (reg i64) (n i64)) unit
  (cond
    ((and (< n 0) (>= n -65536))
     (arm-word o (+ 2457862144 (shl (- -1 n) 5) reg)))
    ((and (>= n 4294901760) (<= n 4294967295))
     (arm-word o (+ 310378496 (shl (- 4294967295 n) 5) reg)))
    ((and (>= n 0) (< n 65536)) (arm-imm o reg n))
    ((and (= (logand n 4294967295) (logand (shr n 32) 4294967295))
          (>= (ao-logical-lane n 64) 0))
     ; ORR Xd,XZR,#mask also covers alternating lanes such as 0x0101...
     (arm-word o (+ 2986345440 (ao-logical-lane n 64) reg)))
    (else
     ; Select the cheaper default halfword, then patch only the
     ; remaining exceptions. MOVZ/MOVN may start at any halfword.
     (let* ((cost (fold (i 0 4) (k 0)
                    (let ((v (logand (shr n (* i 16)) 65535)))
                      (+ k (cond ((= v 65535) 1) ((= v 0) -1) (else 0))))))
            (default (if (> cost 0) 65535 0)) (started (node "")))
       (fold (i 0 4) (k 0)
         (let ((v (logand (shr n (* i 16)) 65535)))
           (unless (= v default)
             (let ((first (not (found started))))
               (arm-word o (+ (cond ((not first) 4068474880) ((> cost 0) 2457862144) (else 3531603968))
                              (shl i 21) (shl (if first (logxor v default) v) 5) reg))
               (set-tag! started "yes")))) 0)
       (require (found started) "ARM64: missing constant seed")))))
; Ordinary Lispect expressions and imported SSA share scalar selection.
; Reject shadowed operators, borrowed views, calls and all effects. Keep
; normal typed lowering for diagnostics, ownership and the reference IR.
(defun ao-pure-tree ((f node) (x node) (depth i64)) bool
  (if (group? x)
    (let ((op (head x)) (m (at f 0)))
      (and (< depth 16) (= (size x) 3) (not (found (lookup (at m 4) op)))
           (or (= op "+") (= op "*")
               (and (or (= op "-") (= op "logand") (= op "logior") (= op "logxor"))
                    (= (size (named-lookup (at m 7) op)) 2)))
           (ao-pure-tree f (at x 1) (+ depth 1)) (ao-pure-tree f (at x 2) (+ depth 1))))
    (or (integer? (tag x))
        (let ((b (lookup (scope f) (tag x))))
          (and (= (size b) 1) (= (get (at b 0) 0) "i64"))))))
(defun ao-native-tree ((c node) (f node) (x node)) node
  (cond ((group? x) (ao-bin c (head x) (ao-native-tree c f (at x 1)) (ao-native-tree c f (at x 2))))
        ((integer? (tag x)) (ao-const c (integer (tag x))))
        (else (ao-value c "slot" (get (lookup (scope f) (tag x)) 0) (node "")))))
(defun ao-checked-expression ((f node) (x node) (tail node)) node
  (let* ((code (at f 3)) (fixups (size (at f 4))) (plain (node "ao:checking")))
    (set-at! f 3 (share plain))
    (let* ((dst (expr-standard f x tail))
           (root (ao-selected (ao-native-tree (one "0" (node "")) f x) 64))
           (seq (ao-schedule root false)))
      (require (and (= (get dst 0) "i64") (= (size (at f 4)) fixups)) "ARM64: impure numeric expression")
      (set-at! f 3 (share code))
      (if (found seq)
        (progn (each seq (lambda ((v node)) unit (ao-scalar f v)))
               (arm-mem f false (ao-reg root) (tag dst)))
        (each plain (lambda ((word node)) unit (push! code word))))
      dst)))
; Scalar selection runs after the affine and vector decisions. Rebuild
; the DAG before allocation so a fused operand stays live until MADD.
(defun ao-selected ((root node) (bits i64)) node
  (let ((c (one "0" (node ""))) (mapped (node "")))
    (ao-select-tree c mapped root bits)))
; Logical-immediate helpers must live in the optimizer itself, since the
; standalone compiler does not load the typed emacs backend.
(defun ao-mask-width ((n i64)) i64
  (if (= n 64) -1 (- (shl 1 n) 1)))
(defun ao-mask-run ((mask i64) (start i64) (length i64)) i64
  (cond
    ((= mask 0) (if (or (= length 0) (= length 64)) -1
                  (+ (shl (logand (- 0 start) 63) 16) (shl (- length 1) 10))))
    ((= (logand mask 1) 1) (ao-mask-run (shr mask 1) start (+ length 1)))
    ((= length 0) (ao-mask-run (shr mask 1) (+ start 1) 0))
    (else -1)))
; The field N:immr:imms encodes a circular run of ones replicated
; across a W or X word. Find the smallest repeated power-of-two lane.
; A run wrapping across bit zero has a nonwrapping complement. Feed
; only nonnegative values into the right-shifting run counter.
(defun ao-logical-lane ((n i64) (width i64)) i64
  (let* ((half (/ width 2)) (low (logand n (ao-mask-width half))))
    (cond
      ((or (= n 0) (= n (ao-mask-width width))) -1)
      ((and (> half 1) (= low (logand (shr n half) (ao-mask-width half))))
       (ao-logical-lane low half))
      (else
        (let* ((run (if (< n 0) -1 (ao-mask-run n 0 0))) (inv (< run 0))
               (other (logxor n (ao-mask-width width)))
               (field (if inv (if (< other 0) -1 (ao-mask-run other 0 0)) run)))
          (if (< field 0) -1
            (let* ((length (+ 1 (logand 63 (shr field 10))))
                   (rotate (logand (- width 1) (- (shr field 16) (if inv length 0))))
                   (ones (if inv (- width length) length))
                   (size (if (= width 64) 4194304 (shl (- 64 (* 2 width)) 10))))
              (+ size (shl rotate 16) (shl (- ones 1) 10)))))))))
(defun ao-select-mask ((c node) (op str) (a node) (b node) (bits i64)) node
  (if (and (= (tag a) "imm") (/= (tag b) "imm")) (ao-select-mask c op b a bits)
    (let ((encoded (if (and (= (tag b) "imm") (or (= bits 32) (= bits 64)))
                     (ao-logical-lane (logand (integer (get b 0)) (ao-mask-width bits)) bits) -1)))
      (if (>= encoded 0)
        (ao-value c (cond ((= op "logand") "mask-and") ((= op "logior") "mask-or") (else "mask-xor"))
                  (decimal encoded) (one "" a))
        (ao-value c op "" (two "" a b))))))
(defun ao-select-tree ((c node) (mapped node) (v node) (bits i64)) node
  (let* ((key (get v 5)) (hit (lookup mapped key)) (op (tag v)))
    (if (found hit) (at hit 0)
      (let* ((args (fold (i 0 (size (ao-args v))) (a (node ""))
                     (add a (ao-select-tree c mapped (ao-arg v i) bits))))
             (out (if (and (= (size args) 2) (or (= op "+") (= op "-") (= op "*")))
                    (ao-select-arith c op (at args 0) (at args 1) bits)
                    (if (and (= (size args) 2) (or (= op "logand") (= op "logior") (= op "logxor")))
                      (ao-select-mask c op (at args 0) (at args 1) bits)
                      (ao-value c op (get v 0) args)))))
        (push! mapped (one key out)) out))))
; n=2^k+1: modular multiply equals one shifted ADD at the same width.
(defun ao-scale-plus-shift ((n i64) (bits i64)) i64
  (if (and (> n 2) (= (logand (- n 1) (- n 2)) 0))
    (fold (i 1 bits) (found-shift -1) (if (= (shl 1 i) (- n 1)) i found-shift))
    -1))
(defun ao-select-arith ((c node) (op str) (a node) (b node) (bits i64)) node
  (cond
    ((and (= op "+") (= (tag a) "*"))
     (ao-value c "madd" "" (add (copy (ao-args a)) b)))
    ((and (or (= op "+") (= op "-")) (= (tag b) "*"))
     (ao-value c (if (= op "+") "madd" "msub") "" (add (copy (ao-args b)) a)))
    ((and (/= op "-") (= (tag a) "imm") (/= (tag b) "imm"))
     (ao-select-arith c op b a bits))
    ((and (/= op "*") (= (tag b) "imm")
          (> (integer (get b 0)) -4096) (< (integer (get b 0)) 4096))
     (let ((n (integer (get b 0))))
       (ao-value c "delta" (decimal (if (= op "+") n (- 0 n))) (one "" a))))
    ((and (= op "*") (= (tag b) "imm")
          (let ((n (integer (get b 0)))) (and (> n 1) (= (logand n (- n 1)) 0))))
     (let ((shift (fold (i 1 bits) (k 0) (if (= (shl 1 i) (integer (get b 0))) i k))))
       (if (> shift 0) (ao-value c "scale" (decimal shift) (one "" a))
         (ao-value c op "" (two "" a b)))))
    ((and (= op "*") (= (tag b) "imm")
          (>= (ao-scale-plus-shift (integer (get b 0)) bits) 1))
     (ao-value c "scale-plus" (decimal (ao-scale-plus-shift (integer (get b 0)) bits)) (one "" a)))
    (else (ao-value c op "" (two "" a b)))))
(defun ao-scalar ((f node) (v node)) unit (ao-scalar-width f v 64))
(defun ao-scalar-width ((f node) (v node) (bits i64)) unit
  ; x0..x2 retain index, bound and accumulator. x4..x15 hold IR values.
  (let* ((op (tag v)) (d (ao-reg v)) (args (ao-args v)))
    (cond ((= op "imm") (ao-literal f d (integer (get v 0))))
          ((or (= op "madd") (= op "msub"))
           (ao-rr f (+ (if (= bits 64) 2600468480 452984832)
                        (if (= op "msub") 32768 0) (shl (ao-reg (at args 2)) 10))
                  d (ao-reg (at args 0)) (ao-reg (at args 1))))
          ((= op "delta")
           (let ((n (integer (get v 0))))
             (arm-word f (+ (if (= bits 64) 2147483648 0)
                            (if (< n 0) 1358954496 285212672)
                            (shl (if (< n 0) (- 0 n) n) 10) (shl (ao-reg (at args 0)) 5) d))))
          ((= op "scale")
           (let ((n (integer (get v 0))))
             (arm-word f (+ (if (= bits 64) 3544186880 1392508928)
                            (shl (- bits n) 16) (shl (- (- bits n) 1) 10)
                            (shl (ao-reg (at args 0)) 5) d))))
          ((= op "scale-plus")
           (let ((k (integer (get v 0))) (r (ao-reg (at args 0))))
             (require (and (>= k 1) (< k bits)) "ARM64: invalid shifted add")
             (arm-word f (+ (if (= bits 64) 2332033024 184549376)
                            (shl r 16) (shl k 10) (shl r 5) d))))
          ((or (= op "mask-and") (= op "mask-or") (= op "mask-xor"))
           (arm-word f (+ (if (= bits 64) 2449473536 301989888)
                          (cond ((= op "mask-and") 0) ((= op "mask-or") 536870912) (else 1073741824))
                          (integer (get v 0)) (shl (ao-reg (at args 0)) 5) d)))
          ((= op "slot") (arm-mem f true d (get v 0)))
          ((or (= op "index") (= op "carry")) (progn0))
          ((= op "not") (ao-rr f 3527409664 d (ao-reg (at args 0)) 0))
          (else
            (let* ((a (ao-reg (at args 0))) (b (ao-reg (at args 1))) (ins (ao-op op)))
              (cond ((/= ins 0)
                     (require (or (= bits 64) (= bits 32)) "ARM64: unsupported arithmetic width")
                     (ao-rr f (if (= bits 32) (logand ins 2147483647) ins) d a b))
                    ((= op "rem")
                     (ao-rr f 2596277248 16 a b) ; sdiv x16, a, b
                     (ao-rr f (+ 2600501248 (shl a 10)) d 16 b)) ; msub d, x16, b, a
                    ((= op "euclid")
                     ; x16 and x17 are outside the scalar allocation pool.
                     (ao-rr f 2852126720 16 31 a)
                     (ao-rr f 2852126720 17 31 b)
                     (let ((start (arm-pc f)))
                       (arm-word f 3019899089) ; cbz x17, .+24
                       (ao-rr f 2596277248 d 16 17)
                       (ao-rr f (+ 2600501248 (shl 16 10)) d d 17)
                       (ao-rr f 2852126720 16 31 17)
                       (ao-rr f 2852126720 17 31 d)
                       (arm-back f start))
                     (ao-rr f 2852126720 d 31 16))
                    ((= op "if")
                     (ao-rr f 3942645791 0 a 31)
                     (ao-rr f 2592083968 d b (ao-reg (at args 2))))
                    (else
                     (ao-rr f 3942645791 0 a b)
                     (if (or (= op "min") (= op "max"))
                       (ao-rr f (+ 2592079872 (shl (if (= op "min") 11 12) 12)) d a b)
                       (let ((cc (cond ((= op "=") 1) ((= op "/=") 0) ((= op ">") 13) (else 11))))
                         (arm-word f (+ 2594113504 (shl cc 12) d)))))))))))

; The low 32 bits of +,-,* and bitwise operations commute with reduction
; modulo 2^32. Width 1 means just those bits are known, 2 means the full
; signed i64 result is in [0,2^32). Right shifts require the latter.
(defun ao-width ((v node)) i64
  (if (> (size v) 6) (pos (at v 6))
    (let* ((op (tag v)) (a (ao-args v))
           (width (cond
             ((= op "imm") (let ((n (integer (get v 0)))) (if (and (>= n 0) (<= n 4294967295)) 2 1)))
             ((or (= op "index") (= op "slot")) 1)
             ((/= (size a) 2) 0)
             (else (let ((l (ao-width (at a 0))) (r (ao-width (at a 1))))
               (cond ((or (= l 0) (= r 0)) 0)
                     ((= op "logand") (if (or (= l 2) (= r 2)) 2 1))
                     ((or (= op "logxor") (= op "logior")) (if (and (= l 2) (= r 2)) 2 1))
                     ((iv-math? op) 1)
                     ((and (= op "shr") (= l 2) (= (tag (at a 1)) "imm")
                           (> (pos (at (at a 1) 0)) 0) (< (pos (at (at a 1) 0)) 32)) 2)
                     (else 0)))))))
      (push! v (iv-num width)) width)))
(defun ao-vector-op ((s str)) i64
  (cond ((= s "+") 1319142400) ((= s "-") 1856013312) ((= s "*") 1319148544)
        ((or (= s "logand") (= s "and")) 1310727168)
        ((or (= s "logior") (= s "or")) 1319115776)
        ((= s "logxor") 1847598080) ((= s "shl") 1319126016)
        ((= s "max") 1319134208) ((= s "min") 1319136256)
        ((= s ">") 1319121920) ((= s ">=") 1319123968) ((= s "=") 1856015360)
        (else 0)))
(defun ao-vector ((f node) (v node) (interval bool)) unit
  ; Vector comparisons produce all-ones masks. The interval plan has
  ; already established that the signed 32-bit operations are exact.
  (let* ((op (tag v)) (d (ao-reg v)) (args (ao-args v))
         (a (if (> (size args) 0) (ao-reg (at args 0)) 0))
         (b (if (> (size args) 1) (ao-reg (at args 1)) 0)))
    (cond ((or (= op "index") (= op "row")) (progn0))
          ((= op "imm")
           (let ((n (integer (get v 0))))
             (if (= n 0) (arm-word f (+ 1325401088 d))
               (progn (arm-imm f 4 (logand n 4294967295)) (ao-rr f 1308888064 d 4 0)))))
          ((= op "slot") (arm-mem f true 4 (get v 0)) (ao-rr f 1308888064 d 4 0))
          ((= op "root20")
           ; The interval proof bounds the nonnegative radicand below 2^20.
           (ao-rr f 1310840832 d a 0) (ao-rr f 1856108544 d d 0) (ao-rr f 1319221248 d d 0))
          ((= op "if")
           (if (ao-is (at args 2) 0)
             (ao-rr f 1310727168 d a b)
             (progn (ao-rr f 1319115776 d a a) (ao-rr f 1851792384 d b (ao-reg (at args 2))))))
          ((= op "shr")
           (if interval
             (progn (ao-rr f 1856026624 d b 0) (ao-rr f 1319126016 d a d))
             (ao-rr f 1864369152 d a (- 32 (pos (at (at args 1) 0))))))
          ((= op "not") (ao-rr f 1847613440 d a 0))
          ((= op "/=") (ao-rr f 1856015360 d a b) (ao-rr f 1847613440 d d 0))
          (else (let ((ins (ao-vector-op op)))
                  (require (/= ins 0) (cat "unsupported NEON instruction " op))
                  (ao-rr f ins d a b))))))
; Generate [lo,lo+1,lo+2,lo+3] in v28. v29 holds its stride, v30 the
; accumulator. Preserve the ABI's nonvolatile low halves of v8..v15.
(defun ao-vectors-begin ((f node)) unit
  (arm-word f 1841244136) (arm-word f 1841246186) (arm-word f 1841248236) (arm-word f 1841250286)
  (arm-imm f 4 4294967296) (ao-rr f 1309150208 28 4 0)
  (arm-imm f 4 12884901890) (ao-rr f 1310202880 28 4 0)
  (ao-rr f 1308888064 29 0 0) (ao-rr f 1319142400 28 28 29)
  (arm-word f (+ 1325401216 29)) (arm-word f (+ 1325401088 30)))
(defun ao-vectors-end ((f node) (interval bool)) unit
  (ao-rr f (if interval 1320269824 1592899584) 30 30 0)
  (ao-rr f (if interval 505806848 2657484800) 4 30 0)
  (ao-rr f 2332033024 2 2 4)
  (arm-word f 1824604142) (arm-word f 1824602092) (arm-word f 1824600042) (arm-word f 1824597992))
; If all dynamic values depend on the index through one affine chain,
; calculate its initial lanes and delta once. Multiplication and masking
; here are in Z/(2^32). Only skip a mask that preserves every low bit.
(defun ao-affine ((f node) (seq node) (begin i64)) i64
  (let ((cursor (iv-num begin)))
    (while (and (< (+ (pos cursor) 1) (size seq)) (>= (pos cursor) 0))
      (let* ((pc (pos cursor)) (prev (at seq pc)) (v (at seq (+ pc 1))) (op (tag v))
             (a (ao-arg v 0)) (b (ao-arg v 1)) (left (same-node? a prev))
             (k (if left b a)))
        (if (and (= (pos (at prev 3)) (+ pc 1)) (= (ao-deps k) 0)
                 (or (iv-math? op) (and (= op "logand") (ao-is k 4294967295))))
          (progn
            (when (= op "*") (ao-rr f 1319148544 29 29 (ao-reg k)))
            (when (and (= op "-") (not left)) (ao-rr f 1856026624 29 29 0))
            (move (at v 2) 28)
            (unless (= op "logand") (ao-vector f v false))
            (move cursor (+ pc 1)))
          (move cursor (- 0 (+ pc 1))))))
    (if (< (pos cursor) 0) (- -1 (pos cursor)) (pos cursor))))
; Four independent progression and reduction chains avoid serializing all
; additions behind one accumulator. v0..v3 are caller-saved. The original
; scalar loop sees the remaining 0..15 iterations and the reduced seed.
(defun ao-unrolled ((f node) (seq node) (root node)) unit
  (let* ((first (pos seq)) (varies (< first (size seq)))
         (pivot (if varies (ao-affine f seq first) (- first 1)))
         (lanes (read-all "28 30 31 27")))
    (fold (i 0 4) (k 0)
      (arm-word f (+ 1325401088 i))
      (when (> i 0) (ao-rr f 1319142400 (pos (at lanes i)) (pos (at lanes (- i 1))) 29)) 0)
    (ao-rr f 1319142400 29 29 29) (ao-rr f 1319142400 29 29 29)
    (let ((start (arm-pc f)))
      (fold (i 0 4) (k 0)
        (let ((lane (pos (at lanes i))))
          (when varies (move (at (at seq pivot) 2) lane))
          (fold (j (+ pivot 1) (size seq)) (unused 0) (ao-vector f (at seq j) false) 0)
          (ao-rr f 1856006144 i (ao-reg root) 0)
          (ao-rr f 1319142400 lane lane 29) 0))
      (arm-word f 4043310179)
      (ao-jump f (arm-pc f) start 1409286145))
    (ao-rr f 1323336704 0 0 1) (ao-rr f 1323336704 2 2 3)
    (ao-rr f 1323336704 30 0 2)))
(defun ao-vector-loop ((f node) (seq node) (root node) (interval bool)) unit
  ; x3 = unsigned distance after the signed empty-range check. Advance
  ; the scalar index by the vectorized prefix only, including on wrap.
  (arm-word f 3405774883)
  (arm-word f (if interval 3544382563 3544513635)) ; lsr by 2 or 4
  (let ((empty (arm-hole f)))
    (ao-vectors-begin f)
    (ao-rr f (+ 2332033024 (if interval 2048 4096)) 0 0 3)
    (fold (i 0 (pos seq)) (k 0) (ao-vector f (at seq i) interval) 0)
    (if interval
      (let ((start (arm-pc f)))
        (fold (i (pos seq) (size seq)) (k 0) (ao-vector f (at seq i) true) 0)
        (ao-rr f 1319142400 30 30 (ao-reg root))
        (ao-rr f 1319142400 28 28 29)
        (arm-word f 4043310179)
        (ao-jump f (arm-pc f) start 1409286145))
      (ao-unrolled f seq root))
    (ao-vectors-end f interval)
    (ao-jump f empty (arm-pc f) 3019898883)))
(defun ao-scalar-loop ((f node) (seq node) (root node)) unit
  (fold (i 0 (pos seq)) (k 0) (ao-scalar f (at seq i)) 0)
  (let ((start (arm-pc f)))
    (fold (i (pos seq) (size seq)) (k 0) (ao-scalar f (at seq i)) 0)
    (ao-rr f 2432696320 2 (ao-reg root) 0)
    (arm-word f 2432697344) (arm-word f 3942711327)
    (ao-jump f (arm-pc f) start 1409286155)))
; Bound the degree in the index, or return -1 for an unsupported step.
; Track degrees in the same registers as the scheduled values. The carry
; must enter exactly once, positively, and may never be multiplied.
(defun ao-step-degree ((v node) (degrees node)) i64
  (let ((op (tag v)))
    (cond ((or (= (ao-deps v) 0) (= op "carry")) 0)
          ((= op "index") 1)
          ((iv-math? op)
           (let* ((a (ao-arg v 0)) (b (ao-arg v 1))
                  (l (pos (at degrees (ao-reg a)))) (r (pos (at degrees (ao-reg b)))))
             (cond ((= op "*") (if (and (= (ao-deps v) 1) (<= (+ l r) 3)) (+ l r) -1))
                   ((and (/= (logand (ao-deps b) 2) 0)
                         (or (= op "-") (/= (logand (ao-deps a) 2) 0))) -1)
                   ((> l r) l) (else r))))
          (else -1))))
(defun ao-series-degree ((seq node) (root node)) i64
  (if (or (not (found seq)) (= (logand (ao-deps root) 2) 0)) -1
    (let* ((degrees (fold (i 0 16) (ds (node "")) (add ds (iv-num 0))))
           (degree (fold (i 0 (size seq)) (prev 0)
             (if (< prev 0) -1
               (let* ((v (at seq i)) (d (ao-step-degree v degrees)))
                 (move (at degrees (ao-reg v)) d) d)))))
      ; Repeated samples reserve x12, x16 and x17 after invariant loads.
      ; The register-pressure retry may have left invariants in the body.
      (if (and (> degree 1) (= (pos seq) 0)
               (fold (i 0 (size seq)) (has false) (or has (= (ao-deps (at seq i)) 0))))
        -1 degree))))

; Read-only aggregate projection shared by typed Lispect, the small SSA
; encoder and the Darwin object emitter. Keep live node identities within
; this invocation. No text offset, saved report or cached cost is authority.
(defun ag-rule ((degree i64)) str
  (cond ((< degree 0) "series") ((< degree 2) "series.affine")
        ((= degree 2) "series.quadratic") (else "series.cubic")))
(defun ag-active ((policy node)) bool
  (and (> (size policy) 3)
       (or (found policy) (> (size (at policy 0)) 0) (> (size (at policy 1)) 0))))
(defun ag-find ((policy node) (step node)) node
  (let ((records (at policy 3)))
    (fold (i 0 (size records)) (a (missing))
      (if (same-node? step (at (at records i) 0)) (at records i) a))))

; Check the schedule independently of the degree recognizer. A register
; must still hold the exact requested child at every consumption. Track
; the carry separately from the index degree, rejecting negative,
; multiplied and duplicate carries. All operations are wrapping i64.
(defun ag-degree ((seq node) (root node)) i64
  (let* ((env (fold (i 0 16) (slots (node "")) (add slots (missing))))
         (ok (fold (i 0 (size seq)) (valid true)
           (let* ((v (at seq i)) (args (ao-args v)) (op (tag v)) (rd (ao-reg v))
                  (inputs (and valid (>= rd 0) (< rd 16) (/= rd 12)
                    (fold (j 0 (size args)) (yes true)
                      (let* ((a (at args j)) (r (ao-reg a)))
                        (and yes (>= r 0) (< r 16) (found (at env r))
                             (same-node? a (at (at env r) 0)))))))
                  (binary (and inputs (= (size args) 2)))
                  (a (if binary (at env (ao-reg (at args 0))) (missing)))
                  (b (if binary (at env (ao-reg (at args 1))) (missing)))
                  (left (and binary (= (get a 1) "carry"))) (right (and binary (= (get b 1) "carry")))
                  (degree (cond
                    ((not inputs) -1)
                    ((= op "index") (if (and (= rd 0) (= (ao-deps v) 1)) 1 -1))
                    ((= op "carry") (if (and (= rd 2) (= (ao-deps v) 2)) 0 -1))
                    ((< rd 4) -1)
                    ((= (ao-deps v) 0)
                     (if (fold (j 0 (size args)) (fixed true)
                           (and fixed (= (ao-deps (at args j)) 0))) 0 -1))
                    ((or (not binary) (and left right)) -1)
                    ((= op "*") (if (or left right) -1 (+ (pos a) (pos b))))
                    ((or (= op "+") (and (= op "-") (not right)))
                     (if (> (pos a) (pos b)) (pos a) (pos b)))
                    (else -1))))
             (when inputs
               (set-at! env rd (two (decimal degree) v
                    (node (if (or left right (= op "carry")) "carry" "term")))))
             (and inputs (>= degree 0) (<= degree 3))))))
    (if (and ok (> (size seq) 0) (same-node? (at seq (- (size seq) 1)) root))
      (let ((entry (at env (ao-reg root))))
        (if (and (= (get entry 1) "carry")
                 (or (< (pos entry) 2) (> (pos seq) 0)
                     (fold (i 0 (size seq)) (dynamic true)
                       (and dynamic (/= (ao-deps (at seq i)) 0)))))
          (pos entry) -1))
      -1)))
; A checked specialization of the existing finite-difference reduction.
; T=C(n,2), C=C(n,3) and Q=T+2C. For n=6k+r, expand the two
; *quotients* independently. This proves the cancellation before
; multiplying, without dividing a wrapped product by six.
(defun ag-residue ((qs node) (r i64)) unit
  (let* ((defs (node "")) (rem3 (rem (/ (* r (- r 1)) 2) 3))
         (q3 (/ (* r (- r 1)) 6)))
    (put defs "(set-logic QF_NIA) (declare-const k Int)")
    (put defs (cat3 "(define-fun n () Int (+ (* 6 k) " (decimal r) "))"))
    (put defs (cat3 "(define-fun h () Int (+ (* 3 k) " (decimal (/ r 2)) "))"))
    (put defs (cat3 "(define-fun odd () Int " (if (= (rem r 2) 0) "(- n 1)" "n") ")"))
    (put defs "(define-fun t () Int (* h odd))")
    (put defs (cat4 "(define-fun third () Int (+ (* 6 k k) (* "
                    (if (= r 0) "(- 1)" (decimal (- (* 2 r) 1))) " k) " (cat (decimal q3) "))")))
    (put defs (cat3 "(define-fun rest () Int " (decimal rem3) ")"))
    (put defs (if (= rem3 0) "(define-fun c () Int (* third (- n 2)))"
                  (cat3 "(define-fun c () Int (* t (+ (* 2 k) " (decimal (/ (- r 2) 3)) ")))")))
    (iv-proof qs (cat "quadratic factors, n mod 6 = " (decimal r)) (join defs "\n")
      "(and (>= k 0) (<= 1 n) (<= n 2147483647))"
      "(and (= (* 2 t) (* n (- n 1))) (= t (+ (* third 3) rest))
            (<= 0 h) (< h 1073741824) (<= 0 odd) (<= odd 2147483647)
            (= (* 6 c) (* n (- n 1) (- n 2)))
            (= (* 6 (+ t (* 2 c))) (* n (- n 1) (- (* 2 n) 1))))")))
(defun ag-queries () str
  (let* ((qs (node ""))
         (ints "(set-logic QF_NIA)
           (declare-const a Int) (declare-const b Int) (declare-const c Int)
           (declare-const lo Int) (declare-const seed Int) (declare-const n Int)
           (define-fun p ((i Int)) Int (+ (* a i i) (* b i) c))
           (define-fun six ((x Int)) Int
             (+ (* 6 seed) (* 6 x (p lo)) (* 3 x (- x 1) (+ (* 2 a lo) b))
                (* a x (- x 1) (- (* 2 x) 1))))"))
    (iv-proof qs "quadratic initial carry" ints "true" "(= (six 0) (* 6 seed))")
    (iv-proof qs "quadratic one-step difference" ints "(>= n 0)"
              "(= (- (six (+ n 1)) (six n)) (* 6 (p (+ lo n))))")
    (fold (r 0 6) (k 0) (ag-residue qs r) 0)
    (iv-proof qs "signed endpoints and the unsigned width test"
      "(set-logic QF_BV)
       (declare-const lo (_ BitVec 64)) (declare-const hi (_ BitVec 64))
       (define-fun n () (_ BitVec 64) (bvsub hi lo))"
      "(bvslt lo hi)"
      "(and (= ((_ zero_extend 1) n) (bvsub ((_ sign_extend 1) hi) ((_ sign_extend 1) lo)))
            (bvugt n (_ bv0 64))
            (= (= (bvlshr n (_ bv31 64)) (_ bv0 64)) (bvule n (_ bv2147483647 64))))")
    (iv-proof qs "triangle multiplication before division by three"
      "(set-logic QF_NIA) (declare-const h Int) (declare-const odd Int)"
      "(and (<= 0 h) (< h 1073741824) (<= 0 odd) (<= odd 2147483647))"
      "(and (<= 0 (* h odd)) (< (* h odd) 2305843009213693952))")
    (iv-proof qs "wrapped samples equal the shifted quadratic sum, Q = T + 2C"
      "(set-logic QF_BV) (define-sort W () (_ BitVec 64))
       (declare-const a W) (declare-const b W) (declare-const c W)
       (declare-const lo W) (declare-const seed W) (declare-const n W)
       (declare-const t W) (declare-const choose3 W) (declare-const x W) (declare-const slope W)
       (define-fun two () W (_ bv2 64))
       (define-fun square ((x W)) W (bvadd (bvmul x x) c))
       (define-fun delta ((x W)) W (bvsub (square (bvadd x slope)) (square x)))
       (define-fun p ((i W)) W (bvadd (bvmul a i i) (bvmul b i) c))
       (define-fun p1 () W (p (bvadd lo (_ bv1 64))))
       (define-fun q () W (bvadd t (bvmul two choose3)))"
      "true"
      "(and (= (delta x) (bvadd (bvmul slope slope) (bvmul two slope x)))
            (= (bvsub (delta (bvadd x slope)) (delta x)) (bvmul two slope slope))
            (= (bvadd seed (bvmul n (p lo)) (bvmul t (bvsub p1 (p lo)))
                  (bvmul choose3 (bvadd (bvsub (p (bvadd lo two)) (bvmul two p1)) (p lo))))
          (bvadd seed (bvmul a (bvadd (bvmul n lo lo) (bvmul two lo t) q))
                      (bvmul b (bvadd (bvmul n lo) t)) (bvmul c n))))")
    (iv-proof qs "recover the divisible factor without a division instruction"
      "(set-logic QF_BV)
       (define-sort W () (_ BitVec 64))
       (declare-const q W) (declare-const z W)
       (define-fun triple ((p W)) W (bvmul p (_ bv3 64)))
       (define-fun third ((t W)) W (bvmul t #xaaaaaaaaaaaaaaab))"
      "(bvult q #x1000000000000000)"
      "(and (= (third (triple z)) z) (= (third (triple q)) q)
            (bvsge (third (triple q)) (_ bv0 64))
            (bvslt (third (bvadd (triple q) (_ bv1 64))) (_ bv0 64)))")
    (require (= (size qs) 12) "E_TRANSLATION: missing quadratic proof obligation")
    (cat (join qs "\n") "\n")))
(defun ag-prove ((policy node)) node
  (let ((state (at policy 4)))
    (when (= (tag state) "pending")
      (let* ((answers (probe-z3 (ag-queries))) (n (opt-passed answers 12))
             (expected (fold (k 0 12) (s "") (cat s "sat\nunsat\n"))))
        (set-tag! state (if (= answers expected) "proved" (iv-refusal answers n)))
        (push! state (iv-num n))))
    state))
(defun ag-bounded ((region node)) bool
  (and (= (size region) 12) (= (get region 11) "proved")
       (= (get (at region 11) 0) "12") (= (get region 3) "2")))
(defun ag-region ((policy node) (origin node) (seq node) (root node) (degree i64)) node
  (let* ((id (ag-rule degree)) (disabled (found (lookup (at policy 1) id)))
         (other (ag-degree seq root))
         (region (add (two id origin seq) root)))
    (push! region (iv-num degree)) (push! region (iv-num other))
    (put region (cond ((< degree 0) "unsupported") (disabled "disabled") (else "series")))
    (put region "i64-wrap") (put region "ascending") (put region "signed-half-open")
    (put region "1") (put region "pure-total")
    (when (and (= degree 2) (= other degree) (opt-enabled policy id))
      (push! region (ag-prove policy)))
    region))
(defun ag-valid? ((region node) (origin node) (seq node) (root node) (degree i64)) bool
  (and (or (= (size region) 11) (and (= (size region) 12) (= degree 2)))
       (same-node? origin (at region 0))
       (same-node? seq (at region 1)) (same-node? root (at region 2))
       (>= degree 0) (= degree (pos (at region 3))) (= degree (pos (at region 4)))
       (= (tag region) (ag-rule degree)) (= (get region 5) "series")
       (= (get region 6) "i64-wrap") (= (get region 7) "ascending")
       (= (get region 8) "signed-half-open") (= (get region 9) "1")
       (= (get region 10) "pure-total") (= degree (ag-degree seq root))))
(defun ag-check ((region node) (origin node) (seq node) (root node) (degree i64)) unit
  (require (ag-valid? region origin seq root degree)
           "E_TRANSLATION: aggregate permission does not match its source"))
(defun ag-report ((policy node) (id str) (path str) (region node)) unit
  (let* ((record (node "")) (status (get region 5)) (legacy (= status "series"))
         (proof (if (= (size region) 12) (at region 11) (missing)))
         (export (= (tag proof) "proof_requested"))
         (enabled (and legacy (or (not (found proof)) (ag-bounded region))))
         (hit (>= (pos (at region 3)) 0)) (same (= (get region 3) (get region 4))))
    (put record (cat3 "{\"rule\":" (va-quote (tag region)) ",\"rule_version\":1"))
    (put record (cat4 ",\"path\":" (va-quote path) ",\"region\":" (va-quote id)))
    (put record (cat4 ",\"matched\":" (va-bool hit) ",\"agreement\":" (va-bool same)))
    (put record (cat4 ",\"authorized\":" (va-bool enabled) ",\"emitted\":" (va-bool enabled)))
    (put record (cat4 ",\"decision\":" (va-quote (cond (export "export") (enabled "accepted") (else "fallback")))
                      ",\"reason\":" (va-quote (cond ((found proof) (tag proof)) (enabled "structural") (else status)))))
    (put record (cat ",\"selected\":" (va-quote (cond (export "proof") ((ag-bounded region) "bounded-series")
                                                       (legacy "series") (else "original")))))
    (put record ",\"executed\":\"unknown\",\"numerics\":\"bitexact\",\"arithmetic\":\"i64-wrap\"")
    (when hit
      (put record (cat ",\"degree\":" (get region 3)))
      (put record ",\"domain\":\"signed-half-open\",\"step\":1,\"order\":\"ascending\",\"effects\":\"pure-total\""))
    (when (found proof)
      (put record ",\"guard\":{\"width\":[1,2147483647]},\"fallback\":\"series\"")
      (put record (cat3 ",\"obligations\":{\"expected\":12,\"passed\":" (get proof 0) "}")))
    (put record (cat3 ",\"checks\":[{\"scope\":\"application\",\"method\":\"structural\",\"status\":"
                    (va-quote (if hit (if same "pass" "fail") "not_run")) "},"))
    (when (found proof)
      (put record (cat3 "{\"scope\":\"rule\",\"method\":\"smt\",\"status\":"
                        (va-quote (opt-status (tag proof))) "},")))
    (put record "{\"scope\":\"machine_code\",\"method\":\"tested\",\"status\":\"not_run\",\"reason\":\"compile_only\"}]}")
    (put (at policy 2) (join record ""))))

; For unsigned n, choose(n,2) = floor(n/2) * (n-1+(n&1)). Halve
; before multiplying to retain the high bit even when n reaches 2^64-1.
(defun ao-triangle-factors ((f node) (n i64) (half i64) (odd i64) (tmp i64)) unit
  (arm-word f (+ 3544316928 (shl n 5) half)) ; lsr #1
  (arm-word f (+ 2453667840 (shl n 5) tmp)) ; and #1
  (arm-word f (+ 3506439168 (shl n 5) odd)) ; sub #1
  (ao-rr f (ao-op "+") odd odd tmp))
; Dependent registers contain sums over the range. Lift an invariant to
; n copies only at additive edges. In a product it stays a scalar factor.
(defun ao-series-arg ((f node) (v node)) i64
  (if (= (ao-deps v) 0)
    (progn (ao-rr f (ao-op "*") 16 (ao-reg v) 3) 16)
    (ao-reg v)))
(defun ao-affine-series ((f node) (seq node) (root node)) unit
  (ao-triangle-factors f 3 4 6 5)
  (ao-rr f (ao-op "*") 0 0 3)
  (arm-word f 2600861824) ; madd x0,x4,x6,x0 = sum of indices
  (each seq (lambda ((v node)) unit
    (if (and (/= (ao-deps v) 0) (or (= (tag v) "+") (= (tag v) "-")))
      (ao-rr f (ao-op (tag v)) (ao-reg v)
             (ao-series-arg f (ao-arg v 0)) (ao-series-arg f (ao-arg v 1)))
      (ao-scalar f v))))
  (arm-add f 2 (ao-reg root) 0))
; Existing full-width C(n,3). x7 contains C(n,2) mod 2^64 and x8
; contains n-2 mod 2^64. The inverse in x9 is also used for C(n,4).
(defun ao-third ((f node)) unit
  (ao-literal f 9 -6148914691236517205)
  (ao-rr f (ao-op "*") 8 8 7)
  (ao-rr f (ao-op "*") 8 8 9))
(defun ao-exact-third ((f node)) unit
  ; After the signed nonempty check, n is the unsigned difference.
  ; For n <= INT32_MAX, T fits even before the exact division. Either
  ; T or n-2 is a multiple of three. n=1 selects T/3=0, so its other
  ; factor wrapping to UINT64_MAX is harmless. Keep x12,x16,x17 live.
  (arm-word f 3546283114) ; lsr x10,x3,#31
  (let ((wide (arm-hole f)))
    ; T=3q or 3q+1, q<2^60. The first product is q in the
    ; divisible case, otherwise q+0xaaaaaaaaaaaaaaab with bit 63
    ; set. Select the exact quotient of T or n-2 before multiplying.
    (arm-word f 2986472425) ; orr x9,xzr,#0xaaaaaaaaaaaaaaaa
    (arm-add f 9 9 1)
    (ao-rr f (ao-op "*") 10 7 9)
    (ao-rr f (ao-op "*") 14 8 9)
    (arm-word f 4043309407) ; cmp x10,#0
    (arm-word f 2592751850) ; csel x10,x7,x10,mi
    (arm-word f 2592621000) ; csel x8,x14,x8,mi
    (ao-rr f (ao-op "*") 8 10 8)
    (let ((done (arm-hole f)))
      (ao-jump f wide (arm-pc f) 3036676106) ; cbnz x10,wide
      (ao-third f)
      (arm-here f done))))
; Separate the invariant child of a commutative arithmetic edge.
(defun ao-varying ((v node) (op str)) node
  (if (and (= (tag v) op) (= (ao-deps v) 1))
    (cond ((= (ao-deps (ao-arg v 0)) 0) (two op (ao-arg v 1) (ao-arg v 0)))
          ((= (ao-deps (ao-arg v 1)) 0) (two op (ao-arg v 0) (ao-arg v 1)))
          (else (missing)))
    (missing)))
; For (a*i+b)^2+c form the first differences directly from x=a*lo+b.
; All invariant operands below feed a dynamic edge, hence stay pinned
; across the body. Never mutate a value or its assigned register.
(defun ao-square-form ((root node)) node
  (let* ((term (ao-sum root)) (plus (ao-varying term "+"))
         (mul (if (found plus) (at plus 0) term)))
    (if (and (= (tag mul) "*") (same-node? (ao-arg mul 0) (ao-arg mul 1)))
      (let* ((x (ao-arg mul 0)) (sum (ao-varying x "+"))
             (part (if (found sum) (at sum 0) x)) (times (ao-varying part "*")))
        (if (= (tag (if (found times) (at times 0) part)) "index")
          (add (two "square" times sum) plus) (missing)))
      (missing))))
(defun ao-square-samples ((f node) (shape node)) unit
  (let* ((mul (at shape 0)) (sum (at shape 1)) (plus (at shape 2))
         (a (if (found mul) (ao-reg (at mul 1)) 31))
         (b (if (found sum) (ao-reg (at sum 1)) 31))
         (c (if (found plus) (ao-reg (at plus 1)) 31)))
    (if (found mul)
      (ao-rr f (+ 2600468480 (shl b 10)) 16 0 a)
      (ao-rr f (ao-op "+") 16 0 b))
    (ao-rr f (+ 2600468480 (shl c 10)) 12 16 16)
    (if (found mul)
      (progn (ao-rr f (ao-op "*") 17 a a)
             (ao-rr f (ao-op "*") 16 16 a))
      (arm-imm f 17 1))
    (ao-rr f (+ (ao-op "+") 1024) 16 17 16) ; add x16,x17,x16,lsl #1
    (ao-rr f (ao-op "+") 17 17 17)))
; Evaluate step(seed,lo+j)-seed for j=0..degree. Only wrapping +,-,*
; depend on the index, so even samples beyond hi are total. Convert the
; samples in place to forward differences, highest register index first.
(defun ao-differences ((f node) (seq node) (root node) (degree i64)) unit
  (let ((samples (add (add (two "" (iv-num 12) (iv-num 16)) (iv-num 17)) (iv-num 0))))
    (fold (j 0 (+ degree 1)) (k 0)
      (when (> j 0) (arm-add f 0 0 1))
      (fold (i (pos seq) (size seq)) (z 0) (ao-scalar f (at seq i)) 0)
      (ao-rr f (ao-op "-") (pos (at samples j)) (ao-reg root) 2) 0)
    (fold (order 1 (+ degree 1)) (k 0)
      (fold (j order (+ degree 1)) (z 0)
        (let* ((i (- (+ degree order) j)) (dst (pos (at samples i))))
          (ao-rr f (ao-op "-") dst dst (pos (at samples (- i 1))))) 0) 0))
  (progn0))
(defun ao-polynomial ((f node) (seq node) (root node) (degree i64) (bounded bool)) unit
  (fold (i 0 (pos seq)) (k 0) (ao-scalar f (at seq i)) 0)
  (let ((shape (if bounded (ao-square-form root) (missing))))
    (if (found shape) (ao-square-samples f shape) (ao-differences f seq root degree)))
  ; x2 += sum choose(n,j+1) * delta^j p(lo). x3=n, x4=floor(n/2),
  ; x6=odd factor. Division by 3 is exact in the word ring via 3^-1.
  (ao-triangle-factors f 3 4 6 5)
  (ao-rr f (ao-op "*") 7 4 6) ; C(n,2)
  (arm-word f 3506440296) ; sub x8,x3,#2
  (if bounded (ao-exact-third f) (ao-third f))
  (ao-rr f 2600470528 2 12 3) ; madd x2,x12,x3,x2
  (ao-rr f 2600470528 2 16 7)
  (ao-rr f 2600470528 2 17 8)
  (when (= degree 3)
    ; Of four consecutive factors, two are even. Take the third
    ; factor of two from their halves, again before multiplication.
    (ao-triangle-factors f 4 5 7 8)
    (ao-rr f (ao-op "*") 5 5 7)
    (arm-word f 3506440391) ; sub x7,x6,#2
    (ao-rr f (ao-op "*") 7 7 6)
    (ao-rr f (ao-op "*") 5 5 7)
    (ao-rr f (ao-op "*") 5 5 9) ; C(n,4)
    (ao-rr f 2600470528 2 0 5)))
(defun ao-series ((f node) (seq node) (root node) (degree i64) (bounded bool)) unit
  (require (or (not bounded) (= degree 2)) "E_TRANSLATION: exact factors require a quadratic")
  (ao-rr f (ao-op "-") 3 1 0) ; unsigned n after signed nonempty guard
  (if (<= degree 1) (ao-affine-series f seq root) (ao-polynomial f seq root degree bounded))
  (unless bounded (arm-add f 0 1 0)))
(defun ao-enabled ((f node)) bool
  (and (arm? f) (> (size (at (at f 0) 6)) 2)))
; Scalar replacement for a fresh, bounded integer list. The list may
; only occur under a statically in-bounds car, length or endp projection.
; Each helper must expose a single pure result over one immutable list.
; No body with a contract, capture, effect, or indirect call is expanded.
(defun ao-list-primitive ((m node) (op str)) bool
  (let ((b (named-lookup (at m 7) op)))
    (and (= (size b) 2) (= (get b 0) (cat "p_" op)))))
(defun ao-list-helper ((m node) (x node) (tail bool)) node
  (let ((b (named-lookup (at m 7) (head x))))
    (if (and (= (size x) 2) (= (size b) 3))
      (let ((d (at b 2)))
        (if (and (= (size d) 5) (= (size (at d 2)) 1)
                 (= (get (at (at d 2) 0) 1) "list")
                 (if tail (= (get d 3) "list") (numeric-type? (get d 3))))
          d (missing)))
      (missing))))
; Track a returned tail as an extent in the original list. The work
; budget is shared across the call tree, including both arms of an if.
(defun ao-list-tail ((m node) (x node) (key str) (left i64) (budget node)) i64
  (cond ((and (= (size x) 0) (= (tag x) key)) left)
        ((and (> left 0) (iv-arity x "cdr" 1) (ao-list-primitive m "cdr"))
         (ao-list-tail m (at x 1) key (- left 1) budget))
        ((<= (pos budget) 0) -1)
        (else
          (let ((d (ao-list-helper m x true)))
            (if (not (found d)) -1
              (progn
                (move budget (- (pos budget) 1))
                (let ((n (ao-list-tail m (at x 1) key left budget)))
                  (if (< n 0) -1
                    (ao-list-tail m (at d 4) (head (at (at d 2) 0)) n budget)))))))))
(defun ao-project-list ((m node) (x node) (key str) (slots node) (budget node)) node
  (let ((op (head x)) (n (size slots)))
    (cond
      ((not (group? x)) (if (= (tag x) key) (missing) x))
      ((<= (pos budget) 0) (missing))
      ((and (= (size x) 2) (or (= op "car") (= op "length") (= op "endp"))
            (ao-list-primitive m op))
       (let ((left (ao-list-tail m (at x 1) key n budget)))
         (cond ((< left 0) (missing))
               ((= op "length") (iv-num left))
               ((= op "endp") (node (if (= left 0) "true" "false")))
               ((= left 0) (missing))
               (else (at (at slots (- n left)) 0)))))
      ((scalar-op? op)
       (let ((out (one "(" (node op))))
         (move budget (- (pos budget) 1))
         (if (fold (i 1 (size x)) (ok true)
               (and ok (let ((v (ao-project-list m (at x i) key slots budget)))
                         (and (found v) (progn (push! out v) true)))))
           out (missing))))
      (else
        (let ((d (ao-list-helper m x false)))
          (if (not (found d)) (missing)
            (progn
              (move budget (- (pos budget) 1))
              (let ((left (ao-list-tail m (at x 1) key n budget)))
                (if (< left 0) (missing)
                  (let ((suffix (fold (i (- n left) n) (s (node "(")) (add s (at slots i)))))
                    (ao-project-list m (at d 4) (head (at (at d 2) 0)) suffix budget)))))))))))
(defun ao-scalar-binding ((m node) (x node)) node
  (if (and (= (size x) 3) (or (= (head x) "let") (= (head x) "let*"))
           (group? (at x 1)) (= (size (at x 1)) 1)
           (let ((pair (at (at x 1) 0)))
             (and (group? pair) (= (size pair) 2) (symbol? (head pair))
                  (= (head (at pair 1)) "list") (> (size (at pair 1)) 1)
                  (<= (size (at pair 1)) 17))))
    (let* ((pair (at (at x 1) 0)) (values (at pair 1)) (slots (node "(")))
      ; Parallel let preserves the initializer scope of the original
      ; constructor. Unary + enforces the i64 requirement even for an
      ; unused element. Evaluate every initializer once, in source order.
      (if (fold (i 1 (size values)) (ok true)
            (let ((name (cat "@list-slot-" (decimal i))))
              (and ok (not (mentions? x name))
                   (progn (push! slots (two "(" (node name) (two "(" (node "+") (at values i)))) true))))
        (let ((out (ao-project-list m (at x 2) (head pair) slots (iv-num 128))))
          (if (found out) (add (two "(" (node "let") slots) out) x))
        x))
    x))
(defun ao-scalar-list ((m node) (x node)) node
  (if (and (= (size x) 2) (= (head (at x 1)) "list") (found (ao-list-helper m x false))
           (not (mentions? x "@list-input")))
    (let* ((name (node "@list-input"))
           (form (add (sx-let name (at x 1)) (sx-call (head x) name)))
           (out (ao-scalar-binding m form)))
      (if (same-node? form out) x out))
    (ao-scalar-binding m x)))
; The canonical witness and contracts have been validated on the source
; before this pass. Re-emit just the eligible numeric body into separate
; buffers. Only the compiled payload may change, never the source tree.
(defun ao-list-code ((m node) (d node) (reduced node)) unit
  (let* ((stage (copy m)) (arm (copy (at m 6))) (words (node ""))
         (name (get (named-lookup (at m 7) (get d 1)) 0))
         (target (lookup (at (at m 6) 1) name)))
    (set-at! stage 2 (node "")) (set-at! stage 3 (node ""))
    (set-at! arm 1 (share words)) (set-at! stage 6 arm)
    (when (arm-scalar-frame? (one "" stage) (at d 2) (at d 3) reduced 4 (node ""))
      (emit-function stage name (at d 2) (at d 3) reduced 4 (node ""))
      (require (and (= (size words) 1) (= (get words 0) name) (found target))
               "ARM64: invalid projected list body")
      (set-at! target 0 (at (at words 0) 0)))))
(defun ao-promote-lists ((m node) (forms node)) unit
  (when (and (= (size (at m 6)) 3) (= (size (at m 4)) 0))
    (each forms (lambda ((d node)) unit
      (when (and (= (head d) "defun") (= (size d) 5) (numeric-type? (get d 3)))
        (let* ((body (at d 4)) (loop (iv-arity body "fold" 3))
               (old (if loop (at body 3) (share body))) (new (ao-scalar-list m old)))
          (unless (same-node? old new)
            (let ((reduced (copy d)) (step (copy body)))
              (if loop (progn (set-at! step 3 new) (set-at! reduced 4 step))
                (set-at! reduced 4 new))
              (ao-list-code m d reduced)))))))))
(defun ao-sum ((v node)) node
  (if (/= (tag v) "+") (missing)
    (let ((a (ao-arg v 0)) (b (ao-arg v 1)))
      (cond ((and (= (tag a) "carry") (= (logand (ao-deps b) 2) 0)) b)
            ((and (= (tag b) "carry") (= (logand (ao-deps a) 2) 0)) a)
            (else (missing))))))
; Take the dependency closure without crossing the chosen table load.
; Structural equality alone cannot identify the authorized instruction.
(defun ao-axis-walk ((v node) (stop node) (seen node)) unit
  (when (and (/= (ao-deps v) 0) (not (found (lookup seen (get v 5)))))
    (push! seen (one (get v 5) v))
    (unless (same-node? v stop)
      (each (ao-args v) (lambda ((a node)) unit (ao-axis-walk a stop seen))))))
(defun ao-axis-member ((set node) (v node)) bool
  (let ((entry (lookup set (get v 5))))
    (and (found entry) (same-node? (at entry 0) v))))
(defun ao-axis-target ((seq node) (state node)) node
  (if (not (found state)) (missing)
    (let ((root (fold (i (pos seq) (size seq)) (choice (missing))
                  (let ((v (at seq i)))
                    (if (and (not (found choice)) (= (ao-deps v) 1) (= (tag v) "root20"))
                      v choice)))))
      (set-tag! state (if (found root) "cached" "no_x_root")) root)))
; x3 = side/4, nonzero. Reserve 512 i32 slots below the saved vectors
; only for this call. The interval proof bounds side and establishes
; totality, including in columns skipped by the original row mask.
; No calls, GC roots or changes to the allocated vector registers.
(defun ao-axis-fill ((f node) (seq node) (target node)) unit
  (let ((inputs (node "")))
    (ao-axis-walk target (missing) inputs)
    (arm-word f 3508536319) ; sub sp,sp,#2048
    (arm-word f 2432697319) ; mov x7,sp
    (let ((start (arm-pc f)) (computed (node "")))
      (fold (i (pos seq) (size seq)) (k 0)
        (let ((v (at seq i)))
          (when (ao-axis-member inputs v)
            (require (and (= (ao-deps v) 1)
                          (fold (j 0 (size (ao-args v))) (ok true)
                            (let ((a (ao-arg v j)))
                              (and ok (or (= (ao-deps a) 0) (ao-axis-member computed a))))))
                     "E_TRANSLATION: axis table depends on a non-column value")
            (ao-vector f v true)
            (push! computed (one (get v 5) v))) 0))
      (require (and (ao-axis-member computed target) (= (tag target) "root20"))
               "E_TRANSLATION: uninitialized axis table")
      (arm-word f (+ 1015088352 (ao-reg target))) ; str qTarget,[x7],#16
      (ao-rr f 1319142400 28 28 29)
      (arm-word f 4043310179)
      (ao-jump f (arm-pc f) start 1409286145))))

; A proved rank-three projection visits side^2 columns. Factor the grid
; into rows so y-only expressions (including squares) run once per row.
; For side=2 the checked scalar path handles the entire grid.
(defun ao-rows ((f node) (seq node) (root node) (bits str) (axis node)) unit
  (arm-mem f true 6 bits)
  (arm-imm f 5 1) (arm-word f 2596675749) ; x5 = 1 << bits
  (arm-word f 3544382627) ; x3 = side / 4
  (let* ((empty (arm-hole f)) (target (ao-axis-target seq axis)) (needed (node "")))
    (ao-vectors-begin f)
    (ao-rr f 1319115776 0 28 28) ; restart x from [0,1,2,3] on every row
    (arm-imm f 6 0)
    (fold (i 0 (pos seq)) (k 0) (ao-vector f (at seq i) true) 0)
    (when (found target)
      (ao-axis-walk root target needed)
      (ao-axis-fill f seq target))
    (let ((row (arm-pc f)))
      (arm-word f 3544382627)
      (when (found target) (arm-word f 2432697319)) ; first table element
      (ao-rr f 1319115776 28 0 0)
      (ao-rr f 1308888064 31 6 0)
      (fold (i (pos seq) (size seq)) (k 0)
        (when (= (ao-deps (at seq i)) 4) (ao-vector f (at seq i) true)) 0)
      ; A whole vector may be outside the solid. Skip expensive roots
      ; only when all four conditions of the final zero-select are false.
      (let* ((start (arm-pc f)) (skip (node "-1"))
             (mask (if (and (= (tag root) "if") (ao-is (ao-arg root 2) 0))
                     (ao-arg root 0) (missing))))
        (fold (i (pos seq) (size seq)) (k 0)
          (let ((v (at seq i)))
            (when (and (/= (ao-deps v) 4) (or (not (found target)) (ao-axis-member needed v)))
              (if (same-node? v target)
                (arm-word f (+ 1035993312 (ao-reg v))) ; ldr qTarget,[x7]
                (ao-vector f v true))
              (when (same-node? v mask)
                (ao-rr f 1857071104 1 (ao-reg v) 0) ; umaxv s1,vMask.4s
                (ao-rr f 505806848 4 1 0) ; fmov w4,s1
                (move skip (arm-hole f)))) 0))
        (ao-rr f 1319142400 30 30 (ao-reg root))
        (when (>= (pos skip) 0) (ao-jump f (pos skip) (arm-pc f) 872415236))
        ; Advance even on a skipped vector. The final one-past pointer
        ; is never read. Restart from SP at the beginning of each row.
        (when (found target) (arm-word f 2432712935)) ; add x7,x7,#16
        (ao-rr f 1319142400 28 28 29)
        (arm-word f 4043310179)
        (ao-jump f (arm-pc f) start 1409286145))
      (arm-word f 2432697542) (arm-word f 3942973663)
      (ao-jump f (arm-pc f) row 1409286155))
    (when (found target) (arm-word f 2434794495)) ; add sp,sp,#2048
    (ao-vectors-end f true)
    (arm-add f 0 1 0)
    (ao-jump f empty (arm-pc f) 3019898883)))
(defun ao-prefix ((f node) (begin i64) (idx node) (hi node) (acc node)
                  (root node) (interval bool) (vector bool) (bits str) (step node)) unit
  (let* ((mode (at (at (at f 0) 6) 2))
         (wide (and (/= bits "") (> (size mode) 2) (= (get mode 2) "2")))
         (seq (if wide (ao-schedule-pass root true true true) (ao-schedule root vector))))
    ; The preheader changes only the two scalar slots. Branches within the
    ; old loop stay relative, but deferred BL/ADR fixup sites need rebasing.
    (when (found seq)
      (let* ((code (at f 3)) (prefix (node (tag code))))
        (fold (i 0 begin) (k 0) (push! prefix (at code i)) 0)
        (set-at! f 3 (share prefix))
        (arm-mem f true 0 (tag idx)) (arm-mem f true 1 (tag hi)) (arm-mem f true 2 (tag acc))
        (arm-word f 3942711327)
        (let* ((skip (arm-hole f)) (degree (if vector -1 (ao-series-degree seq root)))
               (policy (if (> (size mode) 4) (at mode 4) (missing)))
               (record (if (and (not vector) (ag-active policy))
                         (ag-region policy step seq root degree) (missing))))
          (when (found record) (push! (at policy 3) (share record)))
          (cond ((/= bits "") (ao-rows f seq root bits (if (> (size mode) 3) (at mode 3) (missing))))
                (vector (ao-vector-loop f seq root interval))
                ((and (>= degree 0) (or (not (found record)) (= (get record 5) "series")))
                 (when (found record) (ag-check record step seq root degree))
                 (ao-series f seq root degree (ag-bounded record)))
                (else
                 (let* ((selected (ao-selected root 64)) (plan (ao-schedule selected false)))
                   (if (found plan) (ao-scalar-loop f plan selected) (ao-scalar-loop f seq root)))))
          (unless (ag-bounded record) (arm-mem f false 0 (tag idx)))
          (arm-mem f false 2 (tag acc))
          (ao-jump f skip (arm-pc f) 1409286154)
          ; Both width branches consume all iterations. The induction
          ; variable cannot escape a checked scalar step. Empty ranges
          ; retain the already initialized carry and skip its store.
          (when (ag-bounded record)
            (arm-word f (+ 335544321 (- (size code) begin)))))
        (let ((delta (- (arm-pc f) begin)))
          (each (at f 4) (lambda ((fix node)) unit
            (when (>= (pos fix) begin) (move fix (+ delta (pos fix))))))
          (fold (i begin (size code)) (k 0) (push! prefix (at code i)) 0)
          (progn0))))))
; A complete byte traversal has only 256 possible inputs to a pure
; character-wise step. Specialize each of them before emitting anything.
; The abstract values "acc" and "copy" stand for the previous prefix
; and the current byte. Neither can be observed as an ordinary string.
; Context: source name, index name, accumulator name, byte, local bindings.
(defun ao-byte-test ((op str) (a i64) (b i64)) bool
  (cond ((= op "=") (= a b)) ((= op "/=") (/= a b))
        ((= op "<") (< a b)) ((= op "<=") (<= a b))
        ((= op ">") (> a b)) (else (>= a b))))
(defun ao-byte-binary ((op str) (a node) (b node)) node
  (cond
    ((= op "cat")
     (cond ((and (= (tag a) "acc") (or (= (tag b) "copy") (= (tag b) "str")))
            (one "append" b))
           ((and (= (tag a) "str") (= (tag b) "str")
                 (<= (+ (bytes (get a 0)) (bytes (get b 0))) 255))
            (one "str" (node (cat (get a 0) (get b 0)))))
           (else (missing))))
    ((and (= (tag a) "int") (= (tag b) "int"))
     (let ((l (pos (at a 0))) (r (pos (at b 0))))
       (cond ((or (= op "=") (= op "/=") (iv-compare? op))
              (node (if (ao-byte-test op l r) "true" "false")))
             ((= op "+") (one "int" (iv-num (+ l r))))
             ((= op "-") (one "int" (iv-num (- l r))))
             ((= op "shr") (one "int" (iv-num (shr l r))))
             ((= op "logand") (one "int" (iv-num (logand l r))))
             (else (missing)))))
    (else (missing))))
(defun ao-byte-slice ((c node) (x node)) node
  (cond ((and (= (get x 1) (get c 0)) (= (get x 2) (get c 1))
              (iv-arity (at x 3) "+" 2) (= (get (at x 3) 1) (get c 1))
              (= (get (at x 3) 2) "1")) (node "copy"))
        (else
         (let ((s (ao-byte-eval c (at x 1))) (i (ao-byte-eval c (at x 2))) (j (ao-byte-eval c (at x 3))))
           (if (and (= (tag s) "str") (= (tag i) "int") (= (tag j) "int"))
             (let ((lo (pos (at i 0))) (hi (pos (at j 0))))
               (if (and (>= lo 0) (>= hi lo) (<= hi (bytes (get s 0))) (<= (- hi lo) 255))
                 (one "str" (node (slice (get s 0) lo hi))) (missing)))
             (missing))))))
; Evaluate every initializer, even unused ones. A parallel let sees
; the outer bindings throughout. Only let* sees earlier bindings here.
(defun ao-byte-let ((c node) (x node)) node
  (let* ((pairs (at x 1)) (inner (copy c)) (serial (= (head x) "let*")))
    (set-at! inner 4 (copy (at c 4)))
    (if (fold (i 0 (size pairs)) (ok true)
          (let* ((pair (at pairs i)) (key (head pair)))
            (and ok (= (size pair) 2) (/= key (get c 0)) (/= key (get c 1)) (/= key (get c 2))
                 (let ((v (ao-byte-eval (if serial inner c) (at pair 1))))
                   (and (found v) (progn (push! (at inner 4) (one key v)) true))))))
      (ao-byte-eval inner (at x 2)) (missing))))
(defun ao-byte-eval ((c node) (x node)) node
  (let ((op (head x)) (s (tag x)))
    (cond
      ((= s "\"") (one "str" (at x 0)))
      ((integer? s) (one "int" x))
      ((= s (get c 2)) (node "acc"))
      ((not (group? x))
       (let ((b (lookup (at c 4) s))) (if (found b) (at b 0) (missing))))
      ((and (iv-arity x "byte-at" 2) (= (get x 1) (get c 0)) (= (get x 2) (get c 1)))
       (one "int" (at c 3)))
      ((iv-arity x "slice" 3) (ao-byte-slice c x))
      ((and (or (= op "let") (= op "let*")) (= (size x) 3) (group? (at x 1)))
       (ao-byte-let c x))
      ((iv-arity x "if" 3)
       (let ((test (tag (ao-byte-eval c (at x 1)))))
         (cond ((= test "true") (ao-byte-eval c (at x 2)))
               ((= test "false") (ao-byte-eval c (at x 3)))
               (else (missing)))))
      ((= op "cond")
       (let ((choice (node "pending")))
         (fold (i 1 (size x)) (k 0)
           (when (= (tag choice) "pending")
             (let ((row (at x i)))
               (if (/= (size row) 2) (set-tag! choice "invalid")
                 (let ((test (if (and (= i (- (size x) 1)) (= (head row) "else")) "true"
                               (tag (ao-byte-eval c (at row 0))))))
                   (cond ((= test "true") (push! choice (at row 1)) (set-tag! choice "chosen"))
                         ((/= test "false") (set-tag! choice "invalid"))
                         (else (progn0))))))) 0)
         (if (= (tag choice) "chosen") (ao-byte-eval c (at choice 0)) (missing))))
      ((or (= op "and") (= op "or"))
       (let ((continue (if (= op "and") "true" "false")))
         (fold (i 1 (size x)) (v (node continue))
           (if (= (tag v) continue) (ao-byte-eval c (at x i)) v))))
      ((iv-arity x "not" 1)
       (let ((test (tag (ao-byte-eval c (at x 1)))))
         (cond ((= test "true") (node "false")) ((= test "false") (node "true")) (else (missing)))))
      ((= (size x) 3) (ao-byte-binary op (ao-byte-eval c (at x 1)) (ao-byte-eval c (at x 2))))
      (else (missing)))))
(defun ao-byte-rules ((body node) (src str) (idx str) (acc str)) node
  (let ((rules (node "rules")) (c (two "" (node src) (node idx))))
    (put c acc) (put c "0") (push! c (node ""))
    (if (and (iv-fits body (node "512"))
          (fold (i 0 256) (ok true)
            (and ok
              (progn (move (at c 3) i)
                (let ((v (ao-byte-eval c body)))
                  (cond ((= (tag v) "acc") (push! rules (one (decimal i) (node ""))) true)
                        ((/= (tag v) "append") false)
                        ((= (get v 0) "copy") (push! rules (missing)) true)
                        ((<= (bytes (get (at v 0) 0)) 255)
                         (push! rules (one (decimal i) (at (at v 0) 0))) true)
                        (else false)))))))
      rules (missing))))

; Replay a successful proposal independently, using concrete integer
; operands and lexical environments. Keep the unknown prefix and the
; current input byte as distinct tokens, including byte zero. In this
; model an output is a prefix followed by zero or one immutable piece.
(defun bp-expect ((ok bool)) unit
  (require ok "E_TRANSLATION: byte substitution differs from the checked step"))
(defun bp-pair ((op str) (a node) (b node)) node
  (cond
    ((= op "cat")
     (cond ((and (= (tag a) "prefix") (= (size a) 0) (or (= (tag b) "\"") (= (tag b) "octet")))
            (one "prefix" b))
           ((and (= (tag a) "\"") (= (tag b) "\"") (<= (+ (bytes (get a 0)) (bytes (get b 0))) 255))
            (one "\"" (node (cat (get a 0) (get b 0)))))
           (else (fail "E_TRANSLATION: byte append changed the existing prefix"))))
    ((and (= op "+") (= (tag a) "index") (= (tag b) "1")) (node "next"))
    (else
      (bp-expect (and (integer? (tag a)) (integer? (tag b))))
      (let ((x (pos a)) (y (pos b)))
        (cond ((= op "+") (iv-num (+ x y))) ((= op "-") (iv-num (- x y)))
              ((= op "logand") (iv-num (logand x y))) ((= op "shr") (iv-num (shr x y)))
              (else
                (bp-expect (or (= op "=") (= op "/=") (iv-compare? op)))
                (let ((cmp (cond ((= op "=") (= y x)) ((= op "/=") (/= y x))
                                 ((= op ">") (< y x)) ((= op ">=") (<= y x))
                                 ((= op "<") (> y x)) (else (>= y x)))))
                  (iv-num (if cmp 1 0)))))))))
(defun bp-eval ((env node) (x node)) node
  (let ((op (head x)))
    (cond
      ((or (= (tag x) "\"") (integer? (tag x))) x)
      ((not (group? x))
       (let ((b (lookup env (tag x)))) (bp-expect (found b)) (at b 0)))
      ((or (= op "let") (= op "let*"))
       (let ((next (copy env)))
         (each (at x 1) (lambda ((p node)) unit
           (let ((v (bp-eval (if (= op "let") env next) (at p 1))))
             (push! next (one (head p) v)))))
         (bp-eval next (at x 2))))
      ((= op "if") (bp-eval env (at x (if (= (pos (bp-eval env (at x 1))) 1) 2 3))))
      ((= op "cond")
       (let ((p (iv-num 1)))
         (while (and (< (pos p) (size x))
                     (/= (head (at x (pos p))) "else")
                     (= (pos (bp-eval env (at (at x (pos p)) 0))) 0))
           (tick p))
         (bp-expect (and (< (pos p) (size x)) (= (size (at x (pos p))) 2)))
         (bp-eval env (at (at x (pos p)) 1))))
      ((or (= op "and") (= op "or"))
       (let* ((p (iv-num 1)) (goal (if (= op "or") 1 0)))
         (while (and (< (pos p) (size x)) (/= goal (pos (bp-eval env (at x (pos p)))))) (tick p))
         (iv-num (if (< (pos p) (size x)) goal (- 1 goal)))))
      ((= op "not") (iv-num (- 1 (pos (bp-eval env (at x 1))))))
      (else
        (bp-expect (>= (size x) 3))
        (let ((a (bp-eval env (at x 1))) (b (bp-eval env (at x 2))))
          (cond ((= op "byte-at")
                 (bp-expect (and (= (tag a) "input") (= (tag b) "index"))) (at a 0))
                ((= op "slice")
                 (let ((end (bp-eval env (at x 3))))
                   (if (= (tag a) "input")
                     (progn (bp-expect (and (= (tag b) "index") (= (tag end) "next"))) (node "octet"))
                     (progn
                       (bp-expect (and (= (tag a) "\"") (>= (pos b) 0) (<= (pos b) (pos end))
                                       (<= (pos end) (bytes (get a 0)))))
                       (one "\"" (node (slice (get a 0) (pos b) (pos end))))))))
                (else (bp-expect (= (size x) 3)) (bp-pair op a b))))))))
(defun bp-verify ((rules node) (x node) (src str) (idx str) (acc str)) unit
  (let* ((input (iv-num 0)) (env (add (two "" (one src (one "input" (share input)))
                                      (one idx (node "index"))) (one acc (node "prefix")))))
    (bp-expect (= (size rules) 256))
    (fold (i 0 256) (k 0)
      (move input i)
      (let ((value (bp-eval env x)) (rule (at rules i)))
        (bp-expect (or (not (found rule)) (= (tag rule) (decimal i))))
        (bp-expect (and (= (tag value) "prefix") (<= (size value) 1)))
        (bp-expect
          (cond ((= (size value) 0) (and (found rule) (= (get rule 0) "")))
                ((= (get value 0) "octet") (not (found rule)))
                (else (and (found rule) (= (get value 0) "\"")
                           (= (get rule 0) (get (at value 0) 0)) (<= (bytes (get rule 0)) 255))))) 0))
    (progn0)))

; Decode the actual words between the branch and the runtime service.
; Check offsets and bytes separately from the source-level evaluator.
(defun bp-decode ((code node) (skip i64) (rules node)) unit
  (let* ((base (+ skip 1)) (limit (* 4 (- (size code) base))) (off (iv-num 1024)))
    (bp-expect (and (= (get code (- skip 1)) "268435522")
                    (= (pos (at code skip)) (+ 335544320 (- (size code) skip)))
                    (>= limit 1024) (<= limit 66304)))
    (fold (i 0 256) (k 0)
      (let ((row (at rules i)) (word (pos (at code (+ base i)))))
        (if (not (found row)) (bp-expect (= word 0))
          (let* ((n (logand word 255)) (start (shr word 8)) (s (get row 0)))
            (bp-expect (and (= start (pos off)) (= n (bytes s)) (<= (+ start n) limit)))
            (fold (j 0 n) (ignored 0)
              (let* ((p (+ start j)) (w (pos (at code (+ base (shr p 2))))))
                (bp-expect (= (logand (shr w (* (logand p 3) 8)) 255) (byte-at s j))) 0))
            (move off (+ start n)))) 0))
    (bp-expect (< (- limit (pos off)) 4))))
(defun bp-report ((policy node) (id str) (path str) (row node)) unit
  (let* ((why (get row 1)) (ok (= why "checked")) (data (node "")))
    (put data "{\"rule\":\"bytes.table\",\"rule_version\":1")
    (put data (cat4 ",\"path\":" (va-quote path) ",\"region\":" (va-quote id)))
    (put data (cat4 ",\"decision\":" (va-quote (if ok "accepted" "fallback")) ",\"reason\":" (va-quote why)))
    (put data (cat4 ",\"matched\":" (va-bool ok) ",\"authorized\":" (va-bool ok)))
    (put data (cat4 ",\"emitted\":" (va-bool ok) ",\"selected\":" (va-quote (if ok "table" "original"))))
    (put data ",\"executed\":\"unknown\",\"numerics\":\"bitexact\",\"arithmetic\":\"unsigned-byte\"")
    (put data (if ok ",\"inputs_checked\":256,\"checks\":[{\"scope\":\"application\",\"method\":\"exhaustive\",\"status\":\"pass\"},{\"scope\":\"lowering\",\"method\":\"structural\",\"status\":\"pass\"}]}"
                     ",\"inputs_checked\":0,\"checks\":[]}"))
    (put (at policy 2) (join data ""))))
; Pass a read-only table in the code section. Entry zero means identity,
; otherwise the upper 24 bits are the byte offset and the low byte is
; the replacement length. The table and data occupy at most 66304 bytes.
(defun ao-byte-table ((f node) (rules node) (src node) (acc node)) unit
  (let ((data (node "")) (offset (node "1024")))
    (arm-addr f 0 (tag acc)) (arm-addr f 1 (tag src))
    (arm-word f 268435522) ; adr x2, .+8
    (let ((skip (arm-hole f)))
      (fold (j 0 256) (k 0)
        (let ((row (at rules j)))
          (if (found row)
            (let ((n (bytes (get row 0))))
              (arm-word f (+ (shl (pos offset) 8) n))
              (move offset (+ (pos offset) n)) (push! data (at row 0)))
            (arm-word f 0)) 0))
      (let ((s (join data "")))
        (fold (j 0 (/ (+ (bytes s) 3) 4)) (k 0)
          (arm-word f (fold (b 0 4) (w 0)
            (let ((v (peek s (+ (* j 4) b)))) (if (< v 0) w (+ w (shl v (* 8 b))))))) 0))
      (arm-here f skip)
      (bp-decode (at f 3) skip rules))
    (arm-service f (- (size (at (at (at f 0) 6) 0)) 1))))
(defun ao-byte-fold ((f node) (x node) (start i64) (i node) (hi node) (acc node)) unit
  (let ((range (at x 1)) (seed (at x 2)))
    (when (and (= (size x) (+ 1 start)) (= (size (at (at f 0) 4)) 0)
               (= (get range 1) "0") (iv-arity (at range 2) "bytes" 1)
               (= (get seed 1) "\"") (= (get (at seed 1) 0) ""))
      (let* ((src (get (at range 2) 1)) (binding (lookup (scope f) src)))
        (when (and (found binding) (= (get (at binding 0) 0) "str")
                   (/= src (head range)) (/= src (head seed)))
          (let* ((mode (at (at (at f 0) 6) 2)) (policy (if (> (size mode) 4) (at mode 4) (missing)))
                 (disabled (and (ag-active policy) (found (lookup (at policy 1) "bytes.table"))))
                 (rules (if disabled (missing) (ao-byte-rules (at x start) src (head range) (head seed)))))
            (when (found rules)
              (bp-verify rules (at x start) src (head range) (head seed))
              (ao-byte-table f rules (at binding 0) acc)
              (arm-copy f i hi))
            (when (found policy)
              (push! (at policy 3) (two "bytes.table" (at x start)
                   (node (cond (disabled "disabled") ((found rules) "checked") (else "unsupported"))))))))))))
(defun ao-fold ((f node) (step node) (idx node) (hi node) (acc node) (begin i64)) unit
  (let* ((mode (at (at (at f 0) 6) 2))
         (interval (and (> (size mode) 0) (same-node? step (at mode 0))))
         (c (add (two "240" (node "") f) (node (if interval "interval" "scalar"))))
         (rows (and interval (= (get mode 1) "3")))
         (env (node "")))
    (when rows (push! c (share step)))
    (when (and interval (> (size mode) 2) (= (get mode 2) "2")) (put (at c 2) "dual"))
    (each (scope f) (lambda ((b node)) unit
      (let ((v (at b 0)))
        (push! env (one (tag b)
          (cond ((same-node? v idx) (ao-value c "index" "" (node "")))
                ((same-node? v acc) (ao-value c "carry" "" (node "")))
                ((numeric-type? (get v 0)) (ao-value c "slot" (tag v) (node "")))
                (else (missing))))))))
    (let* ((v (ao-expr c env step 0)) (term (ao-sum v)))
      (when (and (> (pos c) 0) (found v))
        (if (and (found term) (or interval (and (/= (ao-deps term) 0) (= (ao-width term) 2))))
          (ao-prefix f begin idx hi acc term interval true (if rows (get (lookup (scope f) "u0") 0) "") step)
          (unless interval (ao-prefix f begin idx hi acc v false false "" step)))))))

; A pure binary recurrence can return both consecutive terms from one
; descent. The second self call is then a register read. Preserve the
; original depth and root limits along the longest path (n-1).
(defun ao-previous ((call node) (name str) (argname str) (delta str)) bool
  (and (iv-arity call name 1) (iv-arity (at call 1) "-" 2)
       (= (get (at call 1) 1) argname) (= (get (at call 1) 2) delta)))
(defun ao-pair-code ((f node) (limit i64) (base str) (op str)) unit
  (let* ((list (at (at (at f 0) 6) 1)) (fn (at (at list (- (size list) 1)) 0))
         (code (node (tag (at f 3)))))
    (set-at! f 3 (share code)) (set-at! fn 0 code) (set-at! fn 1 (node ""))
    ; x19 = result address, x20 = service vector. Private helper returns
    ; f(n), f(n-1) in x0,x1. Only the public ABI writes a managed value.
    ; Save x19/x20 and the frame record. Load n from the first V slot.
    (arm-word f 2847888371) (arm-word f 2847898621) (arm-word f 2432697341)
    (arm-word f 2852127731) (arm-word f 2852324340) (arm-word f 4181721120)
    (let ((call (arm-hole f)))
      (arm-word f 2835381856) (arm-word f 4177529471)
      (arm-word f 2831252477) (arm-word f 2831242227) (arm-word f 3596551104)
      (arm-patch f call (+ 2483027968 (- (arm-pc f) call))))
    (let ((step (arm-pc f)))
      ; Save n in x21, reserve the original root frame in x22.
      (arm-word f 2847890421) (arm-word f 2847898621) (arm-word f 2432697341)
      (arm-word f 2852127733) (arm-imm f 0 (pos f))
      (arm-word f 4181721744) (arm-word f 3594453504) (arm-word f 2852127734)
      (arm-imm f 4 limit) (ao-rr f 3942645791 0 21 4)
      (let ((stop (arm-hole f)))
        (arm-word f 3506439840)
        (arm-word f (+ 2483027968 (logand (- step (arm-pc f)) 67108863)))
        (ao-rr f (ao-op op) 4 0 1)
        (arm-add f 1 0 0) (arm-add f 0 4 0)
        (let ((done (arm-hole f)))
          (ao-jump f stop (arm-pc f) 1409286155)
          (if (integer? base)
            (progn (arm-imm f 0 (integer base)) (arm-add f 1 0 0))
            (progn (arm-word f 2853503968) (arm-word f 3506439841)))
          (arm-here f done))))
    ; Save the pair across leave, then restore all callee-saved registers.
    (arm-word f 2847868896) (arm-word f 2853569504)
    (arm-word f 4181722768) (arm-word f 3594453504)
    (arm-word f 2831222752) (arm-word f 2831252477) (arm-word f 2831244277)
    (arm-word f 3596551104)))
(defun ao-recurrence ((f node) (d node)) unit
  (when (and (= (head d) "defun") (= (size d) 5) (= (size (at d 2)) 1)
             (= (get d 3) "i64") (iv-arity (at d 4) "if" 3))
    (let* ((name (get d 1)) (argname (head (at (at d 2) 0))) (x (at d 4))
           (test (at x 1)) (base (get x 2)) (rhs (at x 3)) (op (head rhs)))
      (when (and (iv-arity test "<" 2) (= (get test 1) argname)
                 (integer? (get test 2)) (> (integer (get test 2)) -9223372036854775807)
                 (or (= base argname) (integer? base)) (= (size rhs) 3)
                 (or (iv-math? op) (= op "logand") (= op "logior") (= op "logxor"))
                 (ao-previous (at rhs 1) name argname "1") (ao-previous (at rhs 2) name argname "2"))
        (ao-pair-code f (integer (get test 2)) base op)))))

; Check the entire original module, including contracts, before replacing
; its first definition. The rewritten function keeps the original fallback.
; Grant narrow arithmetic only to the exact step checked by iv-version.
(defun ao-observed-options ((opts node) (policy node)) node
  (if (and (ag-active policy) (/= (get opts 6) "arm64"))
    (let* ((options (copy opts)) (mode (node (get opts 6))))
      ; No checked interval step exists here. Leave its token empty.
      (fold (i 0 4) (k 0) (push! mode (missing)) 0)
      (push! mode policy) (set-at! options 6 mode) options)
    opts))
(defun ag-export ((src str) (forms node) (opts node) (policy node)) str
  (let ((options (copy opts)) (state (at policy 4)))
    (set-at! options 6 (node "arm64-opt"))
    (set-tag! state "proof_requested") (put state "0")
    (compile-file src forms "emit-proof" (ao-observed-options options policy))
    (let ((records (at policy 3)))
      (require (fold (i 0 (size records)) (yes false)
                 (or yes (= (tag (at records i)) "series.quadratic")))
               "E_UNSUPPORTED: no eligible quadratic series"))
    (iv-observe forms "emit-proof" opts policy (two "unsupported" (missing) (iv-num 0)) true)
    (ag-queries)))
(defun ao-original ((src str) (forms node) (op str) (opts node) (policy node)) str
  ; Defer the request until every source form has been checked. No match
  ; or an inconclusive solver leaves the original image byte-for-byte.
  (let ((state (at policy 4)) (requested (opt-enabled policy "series.quadratic")))
    (when requested (set-tag! state "collect"))
    (let* ((ordinary (compile-file src forms op (ao-observed-options opts policy)))
           (records (at policy 3)))
      (if (and requested (fold (i 0 (size records)) (hit false) (or hit (= (size (at records i)) 12))))
        (progn
          (set-tag! state "pending")
          (if (= (tag (ag-prove policy)) "proved")
            (progn
              (set-at! policy 3 (node ""))
              (compile-file src forms op (ao-observed-options opts policy)))
            ordinary))
        ordinary))))
(defun ao-compile ((src str) (forms node) (op str) (opts node) (policy node)) str
  (let* ((original (ao-original src forms op opts policy))
         (decision (iv-decision forms op opts policy true false false))
         (plan (at decision 0))
         (axis (if (and (opt-enabled policy "interval.axis-cache") (= (tag plan) "project")
                        (= (tag decision) "proved"))
                   (node (if (= (get plan 3) "3") "not_vectorized" "not_rank_three")) (missing)))
         (code (cond ((/= (tag decision) "proved") original)
                     ((= (tag plan) "windows") (win-lower forms op opts plan))
                     (else
                      (let* ((new (copy forms)) (d (iv-version plan)) (fast (at (at (at d 4) 2) 2))
                             (options (copy opts))
                             (mode (add (two "arm64-opt" (at fast 3) (at plan 3)) (iv-num (iv-holes plan)))))
                        (set-at! new 0 d)
                        (set-at! options 1 (node "no"))
                        (when (found axis) (push! mode (share axis)))
                        (set-at! options 6 mode)
                        (compile-file (repl-source new) new op options))))))
    (when (found axis) (push! decision axis))
    (iv-observe forms op opts policy decision false)
    code))
; END ARM64 OPTIMIZER
; BEGIN ARM64 BACKEND
; Apple AArch64. All instruction selection, branch patching and relocation
; are here. The image writer only packs the resolved little-endian words.
; x19 = root frame, x20 = parameters, x21 = captures, x22 = result address,
; x23 = runtime service vector. x9..x12 and x16 are caller-saved scratch.
(defun arm? ((f node)) bool (> (size f) 3))
(defun arm-unit () node
  (let ((services (read-all "enter leave clear closure requires ensures p_node p_same p_tag p_retag p_size p_at p_push p_set p_cons p_car p_cdr p_endp p_length p_showlist p_bytes p_byte p_slice p_cat p_join p_lower p_decimal p_numeric p_integer p_streq p_div p_rem p_print p_write p_showint p_showbool p_shownode p_showfn p_showunit p_assert p_argc p_arg p_argint p_argor p_read p_gc p_live p_cycles p_root20 p_z3 p_probe p_build p_run p_error p_assemble p_step p_isarm p_process p_console p_location")))
    (each (read-all "p_append p_shared p_exclusive p_unborrow p_mapbytes")
      (lambda ((name node)) unit (push! services name)))
    (two "arm64" services (node ""))))
(defun arm-word ((f node) (w i64)) unit (put (at f 3) (decimal w)))
(defun arm-pc ((f node)) i64 (size (at f 3)))
(defun arm-patch ((f node) (pc i64) (word i64)) unit
  (set-at! (at f 3) pc (node (decimal word))))
(defun arm-imm ((f node) (rd i64) (v i64)) unit
  ; MOVZ, followed by only the nonzero MOVK halfwords.
  (arm-word f (+ 3531603968 (shl (logand v 65535) 5) rd)) ; 0xd2800000
  (fold (i 1 4) (n 0)
    (let ((h (logand (shr v (* i 16)) 65535)))
      (when (/= h 0) (arm-word f (+ 4068474880 (shl i 21) (shl h 5) rd))) 0)) ; 0xf2800000
  (progn0))
(defun arm-add ((f node) (rd i64) (rn i64) (offset i64)) unit
  (require (and (>= offset 0) (< offset 16777216)) "ARM64 slot offset")
  (arm-word f (+ 2432696320 (shl (logand offset 4095) 10) (shl rn 5) rd)) ; 0x91000000
  (when (>= offset 4096)
    (arm-word f (+ 2436890624 (shl (shr offset 12) 10) (shl rd 5) rd)))) ; 0x91400000
(defun arm-base ((s str)) i64
  (cond ((begins s "s[") 19) ((begins s "a[") 20)
        ((begins s "self.o->items[") 21) (else (error "ARM64 invalid operand") 0)))
(defun arm-offset ((s str)) i64
  (* 24 (integer (slice s (if (= (peek s 1) 91) 2 14) (- (bytes s) 1)))))
(defun arm-addr ((f node) (rd i64) (s str)) unit (arm-add f rd (arm-base s) (arm-offset s)))
(defun arm-mem ((f node) (load bool) (reg i64) (s str)) unit
  (let ((op (if load 4181721088 4177526784)) (base (arm-base s)) (off (arm-offset s))) ; 0xf9400000, 0xf9000000
    (if (< off 32768)
      (arm-word f (+ op (shl off 7) (shl base 5) reg))
      (progn (arm-add f 12 base off) (arm-word f (+ op (shl 12 5) reg))))))
(defun arm-copy-to ((f node) (dst i64) (src str)) unit
  (arm-addr f 12 src)
  (arm-word f 2839554441) ; ldp x9,x10,[x12]
  (arm-word f 4181723531) ; ldr x11,[x12,#16]
  (arm-word f (+ 2835359753 (shl dst 5))) ; 0xa9002809
  (arm-word f (+ 4177528843 (shl dst 5)))) ; 0xf900080b
(defun arm-copy ((f node) (dst node) (src node)) unit
  (when (arm? f)
    (if (numeric-type? (get src 0))
      (progn (arm-mem f true 9 (tag src)) (arm-mem f false 9 (tag dst)))
      (progn (arm-addr f 0 (tag dst)) (arm-copy-to f 0 (tag src))))))
(defun arm-service ((f node) (id i64)) unit
  (arm-word f (+ 4181721840 (shl id 10))) ; ldr x16,[x23,#8*id]
  (arm-word f 3594453504)) ; blr x16
(defun arm-begin ((f node) (name str)) unit
  (push! f (node name)) (push! f (node ""))
  (arm-word f 2847702013) ; stp fp,lr,[sp,#-64]!
  (arm-word f 2432697341) ; mov fp,sp
  (arm-word f 2835436531) (arm-word f 2835504117) (arm-word f 4177533943) ; 0xa90153f3, 0xa9025bf5, 0xf9001bf7
  (arm-add f 22 0 0) (arm-add f 20 1 0) (arm-add f 21 2 0) (arm-add f 23 3 0)
  (arm-word f 0) (arm-word f 0) ; slots patched at end
  (arm-service f 0) (arm-add f 19 0 0))
; The final scratch extent is known only after both arms have been lowered.
; Patch each tail transfer with add x20,x19,#lo and add x20,x20,#hi,lsl #12.
(defun arm-tail-patches ((f node) (tail node)) unit
  (when (arm? f)
    (let ((off (* (pos f) 24)))
      (require (< off 16777216) "ARM64 tail argument offset")
      (fold (i 1 (size tail)) (n 0)
        (let ((pc (pos (at tail i))))
          (arm-patch f pc (+ 2432696320 (shl (logand off 4095) 10) (shl 19 5) 20))
          (arm-patch f (+ pc 1) (+ 2436890624 (shl (shr off 12) 10) (shl 20 5) 20)) 0))
      (progn0))))
(defun arm-end ((f node) (v node) (stack bool)) unit
  (let ((count (pos f)))
    (require (<= count 1048576) "ARM64 root frame too large")
    (arm-patch f 9 (+ 3531603968 (shl (logand count 65535) 5))) ; 0xd2800000
    (arm-patch f 10 (+ 4070572032 (shl (shr count 16) 5)))) ; 0xf2a00000
  (if stack
    (let ((bytes (logand (+ (* (pos f) 24) 15) -16)))
      ; Only numeric leaves qualify. No references, allocation or user calls.
      (arm-patch f 9 (+ 3531603977 (shl bytes 5))) ; movz x9,bytes
      (arm-patch f 10 3408487423) ; sub sp,sp,x9
      (arm-patch f 11 2432697331) ; mov x19,sp
      (arm-patch f 12 3573751839) (arm-patch f 13 3573751839) ; nop
      (arm-mem f true 9 (tag v))
      (arm-word f 2835381961) ; stp x9,xzr,[x22]
      (arm-word f 4177529567) ; str xzr,[x22,#16]
      (arm-word f 2432697279)) ; mov sp,fp
    (progn (arm-copy-to f 22 (tag v)) (arm-add f 0 19 0) (arm-service f 1)))
  (arm-word f 4181728247) (arm-word f 2839698421) (arm-word f 2839630835) ; 0xf9401bf7, 0xa9425bf5, 0xa94153f3
  (arm-word f 2831449085) (arm-word f 3596551104) ; 0xa8c47bfd, 0xd65f03c0
  (push! (at (at (at f 0) 6) 1) (one (tag (at f 3)) (two "0" (at f 3) (at f 4)))))
(defun arm-fix ((f node) (name str) (op str)) unit
  (push! (at f 4) (two (decimal (arm-pc f)) (node name) (node op)))
  (arm-word f 0))
; A tool built from several compiler sources can exceed the image even
; though its entry uses only part of them. Both direct calls and closure
; addresses have fixups. Keep the original order when assigning addresses.
(defun arm-reachable ((all node) (labels node)) node
  (let ((todo (one "" (named-lookup labels "entry"))) (cursor (iv-num 0)))
    (set-tag! (at (at todo 0) 0) "live")
    (while (< (pos cursor) (size todo))
      (let ((fn (at (at todo (pos cursor)) 0)))
        (tick cursor)
        (each (at fn 1) (lambda ((fix node)) unit
          (let ((target (named-lookup labels (get fix 0))))
            (unless (= (get target 0) "live")
              (set-tag! (at target 0) "live")
              (push! todo target)))))))
    (fold (i 0 (size all)) (out (node ""))
      (if (= (get (at all i) 0) "live") (add out (at all i)) out))))
(defun arm-link ((unit node)) str
  (let* ((all (at unit 1)) (labels (name-index all)) (text (node ""))
         (total (fold (i 0 (size all)) (n 1) (+ n (size (at (at (at all i) 0) 0)))))
         (funcs (if (> total 1048576) (arm-reachable all labels) (share all)))
         (words (fold (i 0 (size funcs)) (pc 1)
           (let ((fn (at (at funcs i) 0)))
             (move fn pc) (+ pc (size (at fn 0)))))))
    (require (<= words 1048576) "ARM64 code exceeds 4 MiB")
    (put text "// lispect-arm64-v1")
    (put text (decimal (+ 335544320 (pos (at (lookup funcs "entry") 0))))) ; 0x14000000
    (each funcs (lambda ((item node)) unit
      (let* ((fn (at item 0)) (code (at fn 0)))
        (each (at fn 1) (lambda ((fix node)) unit
          (let* ((pc (pos fix)) (target (named-lookup labels (get fix 0)))
                 (delta (- (pos (at target 0)) (+ (pos fn) pc))))
            (if (= (get fix 1) "bl")
              (set-at! code pc (node (decimal (+ 2483027968 (logand delta 67108863))))) ; 0x94000000
              (let ((dist (* 4 (if (< delta 0) (- delta) delta))))
                ; ADR x3, . then add/sub a full section-relative byte displacement.
                (set-at! code pc (node "268435459"))
                (set-at! code (+ pc 1) (node (decimal (+ 3531603977 (shl (logand dist 65535) 5))))) ; 0xd2800009
                (set-at! code (+ pc 2) (node (decimal (+ 4070572041 (shl (shr dist 16) 5))))) ; 0xf2a00009
                (set-at! code (+ pc 3) (node (decimal (if (< delta 0) 3406364771 2332622947))))))))) ; 0xcb090063, 0x8b090063
        (put text (join code "\n")))))
    (join text "\n")))

; CBZ/CBNZ and B. Conditional jumps skip an unrestricted forward B, so a
; large function never silently truncates a 19-bit conditional displacement.
(defun arm-mark ((f node)) i64 (if (arm? f) (arm-pc f) 0))
(defun arm-hole ((f node)) i64
  (let ((pc (arm-mark f))) (when (arm? f) (arm-word f 0)) pc))
(defun arm-test ((f node) (test node) (invert bool)) i64
  (when (arm? f)
    (arm-mem f true 9 (tag test))
    (arm-word f (if invert 3019898953 3036676169))) ; 0xb4000049, 0xb5000049
  (arm-hole f))
(defun arm-here ((f node) (pc i64)) unit
  (when (arm? f) (arm-patch f pc (+ 335544320 (- (arm-pc f) pc))))) ; 0x14000000
(defun arm-back ((f node) (pc i64)) unit
  (when (arm? f) (arm-word f (+ 335544320 (logand (- pc (arm-pc f)) 67108863))))) ; 0x14000000
(defun arm-number ((f node) (ty str) (n i64)) node
  (let ((v (scalar f ty (if (= n -9223372036854775808) "num(INT64_MIN)" (cat3 "num(" (decimal n) ")")))))
    (when (arm? f) (arm-imm f 9 n) (arm-mem f false 9 (tag v))) v))
(defun arm-string ((f node) (s str)) node
  (let ((v (scalar f "str" (module-string (at f 0) s))))
    (when (arm? f)
      (let ((n (+ 1 (/ (bytes s) 4))))
        (arm-addr f 0 (tag v))
        (arm-word f 268435561) ; adr x9, .+12
        (arm-word f 4177528841) ; str x9,[x0,#16]
        (arm-word f (+ 335544321 n)) ; 0x14000001
        (fold (i 0 n) (unused 0)
          (arm-word f (fold (j 0 4) (word 0)
            (let ((c (peek s (+ (* 4 i) j))))
              (if (< c 0) word (+ word (shl c (* j 8))))))) 0)
        (progn0))) v))
; Recheck the lowered tree before letting ARM-END put scalar temporaries
; on the machine stack. Borrowed string arguments remain rooted by
; the caller. None of the admitted operations can allocate or reach GC.
(defun arm-scalar-tree? ((x node)) bool
  (let ((op (head x)))
    (cond ((not (group? x)) (and (/= (tag x) "nil") (/= (tag x) "\"")))
          ((or (= op "let") (= op "let*"))
           (and (= (size x) 3) (group? (at x 1))
                (fold (i 0 (size (at x 1))) (ok true)
                  (let ((b (at (at x 1) i)))
                    (and ok (= (size b) 2) (arm-scalar-tree? (at b 1)))))
                (arm-scalar-tree? (at x 2))))
          ((iv-arity x "fold" 3)
           (and (= (size (at x 1)) 3) (= (size (at x 2)) 2)
                (arm-scalar-tree? (at (at x 1) 1)) (arm-scalar-tree? (at (at x 1) 2))
                (arm-scalar-tree? (at (at x 2) 1)) (arm-scalar-tree? (at x 3))))
          (else (and (or (scalar-op? op) (= op "/") (= op "rem")
                         (= op "bytes") (= op "byte-at") (= op "integer") (= op "integer?"))
                     (fold (i 1 (size x)) (ok true) (and ok (arm-scalar-tree? (at x i)))))))))

(defun arm-scalar-frame? ((f node) (params node) (ret node) (body node) (start i64) (captures node)) bool
  (and (numeric-type? (tag ret)) (= (size captures) 0)
       (= (size (at (at f 0) 4)) 0)
       (fold (i 0 (size params)) (ok true)
         (let ((type (get (at params i) 1)))
           (and ok (or (numeric-type? type) (= type "str")))))
       (fold (i start (size body)) (ok true)
         (and ok (arm-scalar-tree? (at body i))))))
(defun arm-scalar-frame-marked? ((f node)) bool
  (and (> (size f) 5) (= (get f 5) "scalar")))
(defun arm-clear ((f node) (base i64)) unit
  ; No collection can observe scratch words in a checked leaf.
  (when (and (arm? f) (not (arm-scalar-frame-marked? f)))
    (arm-clear-interval f base (if (> (size f) 5) (pos (at f 5)) (pos f)))))
(defun arm-clear-interval ((f node) (base i64) (end i64)) unit
  (when (> end base)
    (if (and (< base 21) (<= (- end base) 2))
      (progn
        (fold (i base end) (n 0)
          (arm-word f (+ 2835349504 (shl (* i 3) 15) (shl 31 10) (shl 19 5) 31))
          (arm-word f (+ 4177526784 (shl (+ (* i 3) 2) 10) (shl 19 5) 31)) 0)
        (progn0))
      (progn (arm-add f 0 19 (* base 24)) (arm-imm f 1 (- end base)) (arm-service f 2)))))
(defun arm-loop ((f node) (i node) (hi node)) i64
  (when (arm? f)
    (arm-mem f true 9 (tag i)) (arm-mem f true 10 (tag hi))
    (arm-word f 3943301439) ; cmp x9,x10
    (arm-word f 1409286219)) ; b.lt .+8
  (arm-hole f))
(defun arm-next ((f node) (i node) (start i64) (end i64)) unit
  (when (arm? f)
    (arm-mem f true 9 (tag i)) (arm-word f 2432697641) (arm-mem f false 9 (tag i)) ; 0x91000529
    (arm-back f start) (arm-here f end)))
(defun arm-guard ((f node) (v node) (pre bool)) unit
  (when (arm? f)
    (arm-mem f true 9 (tag v)) (arm-word f 3036676201) ; cbnz x9, .+12
    (arm-service f (if pre 4 5))))

; Typed i64 and Boolean operations. These instructions need no tag tests.
(defun arm-alu ((op str)) i64
  (cond ((= op "p_add") 2332688681) ((= op "p_sub") 3406430505) ; 0x8b0a0129, 0xcb0a0129
        ((= op "p_mul") 2601155881) ((= op "p_band") 2315911465) ; 0x9b0a7d29, 0x8a0a0129
        ((= op "p_bor") 2852782377) ((= op "p_xor") 3389653289) ; 0xaa0a0129, 0xca0a0129
        ((= op "p_shl") 2596938025) ((= op "p_shr") 2596940073) ; 0x9aca2129, 0x9aca2929
        ((= op "p_not") 3527409961) ; 0xd2400129
        ; Inverse condition code for CSET (CSINC X9,XZR,XZR,cond).
        ((= op "p_eq") 1) ((= op "p_lt") 10) ((= op "p_le") 12)
        ((= op "p_gt") 13) ((= op "p_ge") 11) (else -1)))
 ; Build one slot map per translation unit, not one scan of every
; runtime entry for each primitive. Small JIT units use the linear path.
(defun arm-service-index ((names node)) node
  (name-index (fold (i 0 (size names)) (rows (node ""))
                (add rows (one (get names i) (iv-num i))))))
(defun arm-service-id ((m node) (op str)) i64
  (if (and (> (size m) 11) (> (size (at m 11)) 0))
    (let ((slot (named-lookup (at m 11) op))) (if (found slot) (pos (at slot 0)) -1))
    (let ((names (at (at m 6) 0)))
      (fold (i 0 (size names)) (k -1) (if (= (get names i) op) i k)))))
(defun arm-runtime-op ((f node) (dst node) (op str) (args node)) unit
  (let ((id (arm-service-id (at f 0) op)))
    (require (>= id 0) (cat "ARM64 missing service " op))
    (arm-addr f 0 (tag dst))
    (fold (i 0 (size args)) (n 0) (arm-addr f (+ i 1) (get args i)) 0)
    (arm-service f id)))
; SDIV truncates toward zero. Route a zero denominator to the ordinary
; service so diagnostics and termination match the reference backend.
(defun arm-divide ((f node) (dst node) (op str) (args node)) unit
  (arm-mem f true 10 (get args 1))
  (unless (and (ao-enabled f) (= (get (at (at f 0) 6) 2) "cl-scalar"))
    (let ((skip (arm-hole f)))
      (arm-runtime-op f dst op args)
      (arm-patch f skip (+ 3036676106 (shl (- (arm-pc f) skip) 5)))))
  (arm-mem f true 9 (get args 0))
  (arm-word f 2596932907) ; sdiv x11,x9,x10
  (if (= op "p_rem")
    (progn (arm-word f 2601166185) (arm-mem f false 9 (tag dst))) ; msub x9,x11,x10,x9
    (arm-mem f false 11 (tag dst))))
(defun arm-primitive ((f node) (dst node) (op str) (args node)) unit
  (when (arm? f)
    (let ((ins (arm-alu op)))
      (cond ((>= ins 0)
             (arm-mem f true 9 (get args 0))
             (when (= (size args) 2) (arm-mem f true 10 (get args 1)))
             (if (< ins 16)
               (progn (arm-word f 3943301439) (arm-word f (+ 2594113513 (shl ins 12))))
               (arm-word f ins))
             (arm-mem f false 9 (tag dst)))
            ((or (= op "p_div") (= op "p_rem")) (arm-divide f dst op args))
            (else (arm-runtime-op f dst op args))))))
(defun arm-prim-value ((f node) (ty str) (op str) (args node)) node
  (let ((dst (scalar f ty (cat4 op "(" (join args ",") ")"))))
    (arm-primitive f dst op args) dst))
(defun arm-args ((f node) (vs node)) i64
  ; All originals are still in traced caller slots. Keep SP 16-byte aligned.
  (let ((n (logand (+ (* (size vs) 24) 15) -16)))
    (require (< n 65536) "ARM64 argument vector too large")
    (when (> n 0)
      (arm-imm f 9 n) (arm-word f 3408487423) ; sub sp,sp,x9
      (fold (i 0 (size vs)) (k 0)
        (arm-add f 0 31 (* i 24)) (arm-copy-to f 0 (get vs i)) 0))
    (arm-add f 1 31 0) n))
(defun arm-call ((f node) (dst node) (kind str) (callee str) (args node)) node
  (when (arm? f)
    (let ((n (arm-args f args)))
      (arm-addr f 0 (tag dst))
      (cond ((= kind "closure")
             (arm-imm f 2 (size args))
             (arm-fix f callee "adr") (arm-word f 0) (arm-word f 0) (arm-word f 0)
             (arm-service f 3))
            ((= kind "indirect")
             (arm-addr f 12 callee) (arm-word f 4181722505) ; object
             (arm-word f 4181731618) (arm-word f 4181732656) ; items, code
             (arm-add f 3 23 0) (arm-word f 3594453504)) ; 0xd63f0200
            (else (arm-imm f 2 0) (arm-add f 3 23 0) (arm-fix f callee "bl")))
      (when (> n 0) (arm-imm f 9 n) (arm-word f 2334745599)))) ; add sp,sp,x9
  dst)
; END ARM64 BACKEND
; BEGIN TRANSLATION KERNEL (generated from proof/translation.lisp)
; Translation validation for the standalone C backend. This file has its
; own reader, type and ABI tables, and worker recognizer. It never executes
; the target. Validation consumes all instructions, including error paths.
(defun reject ((why str)) unit (error (cat "E_TRANSLATION: " why)))
(defun demand ((ok bool) (why str)) unit (if ok (assert true) (reject why)))
(defun surround ((a str) (b str) (c str)) str (cat a (cat b c)))
(defun part ((x node) (i i64)) str (tag (at x i)))
(defun number ((x node)) i64 (integer (tag x)))
(defun tick ((x node)) unit (set-tag! x (decimal (+ (number x) 1))))
(defun include-one ((xs node) (x node)) node (push! xs x) xs)
(defun pair ((s str) (v node)) node (include-one (node s) v))
(defun copy-env ((xs node)) node
  (fold (i 0 (size xs)) (dst (node "")) (include-one dst (at xs i))))
(defun find-last ((xs node) (key str)) node
  (fold (i 0 (size xs)) (r (node "")) (if (= (part xs i) key) (at xs i) r)))

; Source reader for byte strings, case-folded identifiers, integers,
; lists and semicolon comments. No dependency on the compiler reader.
(defun current ((s str) (p node)) i64
  (if (< (number p) (bytes s)) (byte-at s (number p)) -1))
(defun escaped ((b i64)) str
  (cond ((= b 110) "\n") ((= b 116) "\t") ((= b 114) "\r")
        ((= b 92) "\\") ((= b 34) "\"") (else (reject "string escape") "")))
(defun text-end ((s str) (i i64)) i64
  (if (>= i (bytes s)) i
    (let ((b (byte-at s i)))
      (if (or (= b 34) (= b 92)) i (text-end s (+ i 1))))))
(defun read-text ((s str) (p node)) node
  (let* ((parts (node "")))
    (tick p)
    (while (not (= (current s p) 34))
      (demand (>= (current s p) 0) "unclosed text")
      (if (= (current s p) 92)
        (progn (tick p) (push! parts (node (escaped (current s p)))) (tick p))
        (let* ((start (number p)) (end (text-end s (+ start 1))))
          (push! parts (node (slice s start end)))
          (set-tag! p (decimal end)))))
    (tick p) (pair "\"" (node (join parts "")))))
; Keep the offset unboxed until the next delimiter.
(defun word-end ((s str) (i i64)) i64
  (if (>= i (bytes s)) i
    (let ((ch (byte-at s i)))
      (if (or (<= ch 32) (= ch 40) (= ch 41) (= ch 59) (= ch 34)
              (= ch 39) (= ch 44) (= ch 96))
        i (word-end s (+ i 1))))))
(defun space-end ((s str) (i i64)) i64
  (if (and (< i (bytes s)) (<= (byte-at s i) 32)) (space-end s (+ i 1)) i))
(defun parse-list ((s str) (p node) (outer bool)) node
  (let* ((result-list (node "(")))
    (while (and (>= (current s p) 0) (not (= (current s p) 41)))
      (let* ((b (current s p)) (begin (number p)))
        (cond ((<= b 32) (set-tag! p (decimal (space-end s (+ begin 1)))))
              ((= b 59)
               (while (and (>= (current s p) 0) (not (= (current s p) 10))) (tick p)))
              ((= b 40) (tick p) (push! result-list (parse-list s p false)))
              ((= b 34) (push! result-list (read-text s p)))
              ((or (= b 39) (= b 44) (= b 96))
               (tick p)
               (set-tag! result-list "prefix")
               (push! result-list (node (cond ((= b 39) "'") ((= b 44) ",") (else "@backquote")))))
              (else
                (set-tag! p (decimal (word-end s (+ begin 1))))
                (let* ((word (slice s begin (number p))))
                  (demand (not (= (byte-at word 0) 64)) "reserved name")
                  (push! result-list (node (lower word))))))))
    (if outer (demand (= (current s p) -1) "unexpected closing parenthesis")
      (progn (demand (= (current s p) 41) "unclosed form") (tick p)))
    (if (= (tag result-list) "prefix") (expand-prefixes result-list) result-list)))
(defun expand-prefixes ((result-list node)) node
  (let* ((out (node "(")) (prefixes (node "0")))
    (fold (i 0 (size result-list)) (n 0)
      (let* ((v (at result-list i)) (key (tag v)))
        (if (or (= key "'") (= key ",") (= key "@backquote"))
          (push! prefixes (node (cond ((= key "'") "quote") ((= key ",") "unquote") (else "quasiquote"))))
          (progn
            (push! out (fold (j 0 (pending-prefixes prefixes)) (item v)
              (include-one (pair "(" (at prefixes (- (size prefixes) (+ j 1)))) item)))
            (set-tag! prefixes (decimal (size prefixes))))) 0))
    (demand (= (pending-prefixes prefixes) 0) "dangling prefix") out))
(defun pending-prefixes ((xs node)) i64
  (- (size xs) (number xs)))
(defun source ((s str)) node
  (let* ((p (node "0")))
    (if (begins s "#!")
      (while (and (>= (current s p) 0) (not (= (current s p) 10))) (tick p)) (assert true))
    (parse-list s p true)))
(defun split-lines ((s str)) node
  (let* ((out (node "")))
    (let* ((end (fold (i 0 (bytes s)) (start 0)
                 (if (= (byte-at s i) 10)
                   (progn (push! out (node (slice s start i))) (+ 1 i)) start))))
      (demand (= end (bytes s)) "trailing partial line") out)))
(defun begins ((s str) (prefix str)) bool
  (and (>= (bytes s) (bytes prefix)) (= (slice s 0 (bytes prefix)) prefix)))
(defun function-key ((s str)) str
  (let* ((p (node "9")))
    (demand (begins s "static V ") "function header")
    (while (not (= (current s p) 40))
      (demand (> (current s p) 0) "unterminated header") (tick p))
    (slice s 9 (number p))))
(defun header ((key str)) str (surround "static V " key "(V self,V *a)"))
; Hashes only narrow the search. Check the whole key, including on insertion.
(defun validation-table ((n i64)) node
  (let ((limit (cond ((<= n 512) 256) ((<= n 4096) 2048) (else 16384))))
    (fold (i 0 limit) (out (node "")) (include-one out (node "")))))
(defun signature-bucket ((buckets node) (key str)) node
  (let ((mask (- (size buckets) 1)))
    (at buckets (fold (j 0 (bytes key)) (h 17)
                  (logand (logxor (* 31 h) (byte-at key j)) mask)))))
(defun c-index ((lines node) (jobs str)) node
  ; [declarations, bodies, signatures, judgement count, macros, workers,
  ;  consumed worker count, next body ordinal, expected jobs]
  (let* ((decls (node "")) (bodies (validation-table (/ (size lines) 4))) (workers (node ""))
         (parallel (= (part lines 0) "#define LISPECT_PARALLEL"))
         (pos (node (if parallel "2" "1"))) (last (node "")) (idx (node "0")))
    (demand (= (part lines (- (number pos) 1)) "#include \"lispect.h\"") "unexpected preamble")
    (push! idx (share decls)) (push! idx (share bodies)) (push! idx (node "")) (push! idx (node "0"))
    (push! idx (node "0")) (push! idx (share workers)) (push! idx (node "0")) (push! idx (node "0"))
    (push! idx (node jobs))
    (demand (and (>= (number (at idx 8)) 1) (<= (number (at idx 8)) 64)
                 (= (part idx 8) (decimal (number (at idx 8))))) "worker count")
    (while (< (number pos) (size lines))
      (let* ((line (part lines (number pos))))
        (cond
          ((begins line "static V ")
           (let* ((key (function-key line)) (prefix (header key)))
             (cond ((= line (cat prefix ";"))
                    (demand (= (size last) 0) "late declaration")
                    (push! decls (node key)))
                   (else
                    (let ((bucket (signature-bucket bodies key)))
                      (demand (= (tag (find-last bucket key)) "") "duplicate body")
                      (let ((b (pair key (node line)))) (push! bucket (share b)) (push! last b)))))))
          ((begins line "static void *reduce")
           (let* ((w (pair (cat "reduce" (decimal (size last))) (node line))))
             (push! workers (share w)) (push! last w)))
          (else (push! (at last (- (size last) 1)) (node line)))))
      (tick pos))
    (demand (= parallel (> (size workers) 0)) "worker preamble")
    (demand (= (- (size last) (size workers)) (size decls)) "body count") idx))
(defun op-name ((x node)) str
  (if (and (= (tag x) "(") (> (size x) 0)) (part x 0) ""))

(defun mlx-command? () bool
  (and (= (argc) 2) (or (= (arg 0) "emit-mlx") (= (arg 0) "check-mlx"))))
(defun mlx-primitives () node
  (source "((mlx-configure p_mlx_configure unit i64 i64)
    (mx-load p_mx_load node str str)
    (mx-weight p_mx_weight node node str)
    (mx-dim p_mx_dim i64 node i64)
    (mx-reshape p_mx_reshape node node list)
    (mx-transpose p_mx_transpose node node list)
    (mx-broadcast p_mx_broadcast node node list)
    (mx-slice p_mx_slice node node i64 i64 i64)
    (mx-concat p_mx_concat node node i64)
    (mx-add p_mx_add node node node)
    (mx-addmm p_mx_addmm node node node node)
    (mx-layer-norm p_mx_layer_norm node node node node i64)
    (mx-gelu p_mx_gelu node node)
    (mx-compiled p_mx_compiled node (fn (node) node) node)
    (mx-conv2d p_mx_conv2d node node node i64 i64)
    (mx-sdpa p_mx_sdpa node node node node i64)
    (mx-masked-sdpa p_mx_masked_sdpa node node node node i64 node)
    (mx-window-mask p_mx_window_mask node i64 i64 i64 list)
    (mx-window-sdpa-f32 p_mx_window_sdpa_f32 node node node node i64 i64 list str)
    (mx-contiguous p_mx_contiguous node node)
    (mx-take p_mx_take node node node i64)
    (mx-argmax p_mx_argmax node node i64)
    (mx-is-zero p_mx_is_zero node node)
    (mx-cumsum p_mx_cumsum node node i64)
    (mx-mask-and p_mx_mask_and node node node)
    (mx-ones-bool p_mx_ones_bool node list)
    (mx-eye-mask p_mx_eye_mask node i64 i64)
    (mx-cast p_mx_cast node node str)
    (mx-offset p_mx_offset node node i64 i64)
    (mx-divide p_mx_divide node node i64 i64)
    (mx-submit p_mx_submit unit node)
    (mx-eval p_mx_eval unit node)
    (mx-item p_mx_item i64 node i64)
    (mx-float-bits p_mx_float_bits i64 node i64)
    (mx-active-bytes p_mx_active_bytes i64)
    (mx-peak-bytes p_mx_peak_bytes i64)
    (mx-reset-peak! p_mx_reset_peak_mut unit)
    (mx-buffer p_mx_buffer node str i64)
    (mx-store! p_mx_store_mut unit node i64 i64 i64)
    (mx-copy! p_mx_copy_mut unit node i64 node i64 i64)
    (mx-array p_mx_array node node list)
    (jpeg-gray p_jpeg_gray node str str)
    (jpeg-width p_jpeg_width i64 node)
    (jpeg-height p_jpeg_height i64 node)
    (jpeg-blit! p_jpeg_blit_mut unit node node i64 i64 i64 i64 i64 bool i64 i64)
    (jpeg-blit-batch! p_jpeg_blit_batch_mut unit node node node i64 i64)
    (json-read p_json_read node str str)
    (json-get p_json_get node node str)
    (json-at p_json_at node node i64)
    (json-size p_json_size i64 node)
    (json-text p_json_text str node)
    (json-int p_json_int i64 node)
    (json-int-at p_json_int_at i64 node i64)
    (json-int-at2 p_json_int_at2 i64 node i64 i64)
    (json-text-at p_json_text_at str node i64)
    (json-set-text! p_json_set_text_mut unit node str str)
    (json-merged p_json_merged str node node)
    (text-replace p_text_replace str str str str)
    (text-contains p_text_contains bool str str)
    (read-line p_read_line str)
    (write-err p_write_err unit str)
    (clock-us p_clock_us i64))"))
; Trusted primitive typing and ABI, independent of the source's builtins table.
(defun base-primitives () node
  (source "((+ p_add i64 i64 i64) (- p_sub i64 i64 i64) (* p_mul i64 i64 i64)
    (/ p_div i64 i64 i64) (rem p_rem i64 i64 i64)
    (>= p_ge bool i64 i64) (> p_gt bool i64 i64) (< p_lt bool i64 i64) (<= p_le bool i64 i64)
    (not p_not bool bool) (logior p_bor i64 i64 i64)
    (logxor p_xor i64 i64 i64) (shl p_shl i64 i64 i64)
    (same-node? p_same bool node node) (write p_write unit str)
    (gc p_gc unit) (gc-live p_live i64) (gc-count p_cycles i64)
    (cons p_cons list i64 list) (car p_car i64 list) (cdr p_cdr list list)
    (endp p_endp bool list) (length p_length i64 list)
    (arg-int-or p_argor i64 i64 i64) (logand p_band i64 i64 i64) (shr p_shr i64 i64 i64)
    (node p_node node str) (at p_at node node i64) (tag p_tag str node)
    (push! p_push unit node node) (set-at! p_set unit node i64 node)
    (set-tag! p_retag unit node str) (size p_size i64 node) (join p_join str node str)
    (cat p_cat str str str) (slice p_slice str str i64 i64) (bytes p_bytes i64 str)
    (lower p_lower str str) (byte-at p_byte i64 str i64)
    (decimal p_decimal str i64) (integer p_integer i64 str) (integer? p_numeric bool str)
    (print p_print unit str) (error p_error unit str) (assert p_assert unit bool)
    (argc p_argc i64) (arg p_arg str i64) (arg-int p_argint i64 i64)
    (native-assemble p_assemble bool str str str str (fn (i64) i64))
    (native-step p_step i64 i64 i64 i64) (native-arm64? p_isarm bool)
    (run-process p_process node node str) (console p_console str str str)
    (diagnostic-at p_location unit str i64 bool)
    (native-run p_run unit str i64) (native-build p_build unit str str str)
    (probe-z3 p_probe str str) (root20 p_root20 i64 i64) (z3-query p_z3 str str) (read-file p_read str str))"))
(defun primitives () node
  (let ((ops (base-primitives)))
    (when (mlx-command?)
      (let ((extra (at (mlx-primitives) 0)))
        (fold (i 0 (size extra)) (n 0)
          (push! (at ops 0) (at extra i)) 0)))
    ops))
(defun register ((idx node) (forms node)) unit
  (let* ((table (validation-table (size forms))) (ops (at (primitives) 0)))
    (fold (i 0 (size ops)) (dummy 0)
      (let* ((sig (at ops i)))
        (push! (signature-bucket table (part sig 0)) (include-one (pair (part sig 0) (at sig 1)) sig)) 0))
    (fold (i 0 (size forms)) (n 0)
      (let* ((def (at forms i)))
        (cond ((= (op-name def) "defun")
               (let* ((key (part def 1)) (bucket (signature-bucket table key))
                      (prior (find-last bucket key)))
                 (demand (or (= (tag prior) "") (and (= key "size") (= (part prior 0) "p_size")))
                         "name collision")
                 (push! bucket (include-one (pair key (node (cat "f" (decimal n)))) def)) (+ n 1)))
              ((= (op-name def) "defmacro")
               (push! (at idx 4) (pair (part def 1) def)) n)
              (else n))))
    (set-at! idx 2 table)))
(defun find-signature ((idx node) (key str)) node
  (find-last (signature-bucket (at idx 2) key) key))
(defun render-types ((ps node) (param bool)) str
  (let* ((ts (node "")))
    (fold (i 0 (size ps)) (dummy 0)
      (let* ((x (at ps i)))
        (push! ts (node (type-of (if param (at x 1) x)))) 0))
    (join ts " ")))
(defun signature-text ((ps node) (ret str)) str
  (surround "(fn (" (render-types ps true) (surround ") " ret ")")))
(defun ty ((v node)) str (part v 0))
(defun type-of ((x node)) str
  (if (= (tag x) "(")
    (progn
      (demand (and (= (size x) 3) (= (op-name x) "fn")) "function type")
      (surround "(fn (" (render-types (at x 1) false) (surround ") " (type-of (at x 2)) ")")))
    (tag x)))
(defun typed ((v node) (expected str)) unit
  (unless (= (ty v) expected) (reject (surround "expected " expected (cat " at " (tag v))))))

; A judgement consumes a prefix of target code. Its conclusion gives a
; typed location, with all previously live bindings unchanged.
(defun book ((k node)) node (at k 0))
(defun env ((k node)) node (at k 2))
(defun slot ((i i64)) str (surround "s[" (decimal i) "]"))
(defun reserve ((k node) (t str)) node
  (let* ((v (pair (slot (number k)) (node t)))) (tick k) v))

; Retarget just the closed scalar worker vocabulary. The caller and the
; fallback worker keep the full V ABI. Captures are converted at entry.
(defun word-line ((s str)) str
  (cond ((= s "V sum=num(0);") "W sum=w_num(0);")
        ((= s "for(V idx=num(task->lo); idx.n<task->hi; ++idx.n){")
         "for(W idx=w_num(task->lo); idx.n<task->hi; ++idx.n){")
        ((begins s "clear(") (cat "w_" s))
        ((begins s "s[")
         (let* ((eq (fold (j 0 (bytes s)) (n 0) (if (= (byte-at s j) 61) (+ j 1) n)))
                (rhs (slice s eq (bytes s))) (lhs (slice s 0 eq)))
           (cond ((begins rhs "p_") (surround lhs "w_" (slice rhs 2 (bytes rhs))))
                 ((begins rhs "num(") (surround lhs "w_" rhs))
                 (else s))))
        (else s)))

(defun consume ((k node) (instruction str)) unit
  (let* ((expected (if (> (size k) 3) (word-line instruction) instruction)))
  (let* ((code (at k 1)) (seen (part code (number code))))
    (unless (= expected seen)
      (reject (cat (cat (tag code) " in body, expected ") (surround expected " got " seen))))
    (tick code))))
(defun assign ((k node) (v node) (rhs str)) unit
  (consume k (surround (tag v) "=" (cat rhs ";"))))
(defun derive ((k node) (t str) (rhs str)) node
  (let* ((v (reserve k t))) (assign k v rhs) v))
(defun drop-range ((k node) (lo i64)) unit
  (if (= lo (number k)) (assert true)
    (consume k (surround "clear(s+" (decimal lo)
      (surround "," (decimal (- (number k) lo)) ");")))))
(defun derive-seq ((k node) (x node) (i i64) (tail node)) node
  (demand (< i (size x)) "empty sequence")
  (fold (j i (- (size x) 1)) (unused 0)
    (let* ((lo (number k))) (judge k (at x j)) (drop-range k lo) 0))
  (judge-at k (at x (- (size x) 1)) tail))
(defun bind-loc ((k node) (key str) (v node)) unit
  (push! (env k) (pair key v)))
(defun derive-let ((k node) (x node) (tail node)) node
  (let* ((old (env k)) (dst (reserve k "?")) (base (number k)) (bindings (at x 1)))
    (let* ((inner (copy-env old)))
    (fold (i 0 (size bindings)) (unused 0)
      (let* ((b (at bindings i)))
        (demand (= (size b) 2) "invalid binding")
        (push! inner (pair (part b 0) (judge k (at b 1))))
        (if (= (op-name x) "let*") (set-at! k 2 (share inner)) (assert true)) 0))
    (set-at! k 2 (share inner)))
    (let* ((v (derive-seq k x 2 tail)))
      (set-at! k 2 old) (assign k dst (tag v)) (drop-range k base)
      (pair (tag dst) (node (ty v))))))
(defun derive-if ((k node) (x node) (i i64) (tail node)) node
  ; i=0 for a direct if. Positive indices walk cond without expanding it.
  (let* ((branch (if (= i 0) (share x) (at x i))))
    (if (and (> i 0) (= (+ i 1) (size x)))
      (progn (demand (= (part branch 0) "else") "missing final else") (derive-seq k branch 1 tail))
      (let* ((test (judge k (at branch (if (= i 0) 1 0)))))
        (typed test "bool")
        (consume k (surround "if(" (tag test) ".n){"))
        (let* ((yes (if (= i 0) (judge-at k (at x 2) tail) (derive-seq k branch 1 tail)))
               (dst (reserve k (ty yes))))
          (assign k dst (tag yes)) (consume k "}else{")
          (let* ((no (if (= i 0) (judge-at k (at x 3) tail) (derive-if k x (+ 1 i) tail))))
            (typed no (ty yes)) (assign k dst (tag no)) (consume k "}") dst))))))
(defun derive-borrow ((k node) (x node)) node
  (let* ((old (env k)) (binding (at x 1)) (dst (reserve k "?"))
         (base (number k)) (owner (judge k (at binding 1)))
         (op (if (= (op-name x) "with-borrow-mut") "p_exclusive(" "p_shared(")))
    (typed owner "node")
    (let ((v (derive k "node" (surround op (tag owner) ")"))))
      (set-at! k 2 (copy-env old))
      (bind-loc k (part binding 0) v)
      (let ((returned (derive-seq k x 2 (node ""))))
        (assign k dst (tag returned))
        (derive k "unit" (surround "p_unborrow(" (tag v) ")"))
        (drop-range k base) (set-at! k 2 old)
        (pair (tag dst) (node (ty returned)))))))
; Reconstruct the dead suffix independently, walking backwards until
; the first occurrence. Never accept a release across an unseen macro,
; a branch containing a use or a possibly repeating loop.
(defun derive-scope ((k node) (x node) (tail node) (loan bool)) node
  (let* ((bindings (at x 1))
         (b (if loan (share bindings)
              (if (= (size bindings) 1) (at bindings 0) (node ""))))
         (end (node (decimal (size x)))))
    (when (and (> (size x) 3) (= (size (at (book k) 4)) 0)
               (= (tag bindings) "(") (= (tag b) "(") (= (size b) 2)
               (or loan (let ((constructor (op-name (at b 1))))
                          (or (= constructor "node") (= constructor "cons") (= constructor "list")))))
      (while (and (> (number end) 2)
                  (not (occurrence (at x (- (number end) 1)) (part b 0))))
        (set-tag! end (decimal (- (number end) 1)))))
    (if (and (> (number end) 2) (< (number end) (size x)))
      (let* ((body (fold (i 0 (number end)) (dst (node "(")) (include-one dst (at x i))))
             (lo (number k)))
        (judge k body)
        (drop-range k lo)
        (derive-seq k x (number end) tail))
      (if loan (derive-borrow k x) (derive-let k x tail)))))
(defun derive-step ((k node) (x node) (start i64) (lo node) (idx node) (sum node)) node
  (let* ((body (at x start)) (acc (part (at x 2) 0)))
    (if (and (= (ty sum) "str") (= (size (at (book k) 4)) 0)
             (= (+ 1 start) (size x)) (= (op-name body) "cat") (= (size body) 3)
             (= (part body 1) acc) (not (occurrence (at body 2) acc)))
      (let ((suffix (judge k (at body 2))))
        (typed suffix "str")
        (derive k "str" (surround "p_append("
          (join (include-one (include-one (include-one (include-one (node "") sum) suffix) idx) lo) ",") ")")))
      (derive-seq k x start (node "")))))
(defun derive-fold ((k node) (x node)) node
  (let* ((r (at x 1)) (a (at x 2)) (old (env k))
         (lo (judge k (at r 1))) (hi (judge k (at r 2))) (init (judge k (at a 1)))
         (idx (derive k "i64" (tag lo))) (sum (derive k (ty init) (tag init))))
    (typed lo "i64") (typed hi "i64")
    (let* ((code (at k 1)) (start (if (= (op-name (at x 3)) "invariant") 4 3)))
      (if (begins (part code (number code)) "if(")
        (check-worker k x start lo hi sum)
        (progn
    (consume k (cat (surround "for(;" (tag idx) ".n<")
                    (surround (tag hi) ".n;" (cat (tag idx) ".n++){"))))
    (set-at! k 2 (copy-env old))
    (bind-loc k (part r 0) idx) (bind-loc k (part a 0) sum)
    (let* ((step (derive-step k x start lo idx sum)))
      (typed step (ty sum)) (assign k sum (tag step)) (consume k "}")
      (set-at! k 2 old) sum))))))
(defun derive-while ((k node) (x node)) node
  (consume k "for(;;){")
  (let* ((test (judge k (at x 1))))
    (typed test "bool") (consume k (surround "if(!" (tag test) ".n)break;"))
    ; The two leading loop clauses are ghost syntax and have no target steps.
    (let* ((first (at x 2)) (annotated (and (= (tag first) "(") (= (part first 0) "invariant"))))
      (if annotated
        (demand (and (= (size first) 2) (= (part (at x 3) 0) "decreases")
                     (= (size (at x 3)) 2)) "loop annotation shape")
        (assert true))
      (derive-seq k x (if annotated 4 2) (node "")))
    (consume k "}") (derive k "unit" "num(0)")))
(defun derive-bool ((k node) (x node) (all bool) (tail node)) node
  (let* ((dst (derive k "bool" (if all "num(1)" "num(0)"))))
    (fold (i 1 (size x)) (unused 0)
      (consume k (surround (if all "if(" "if(!") (tag dst) ".n){"))
      (let* ((v (judge-at k (at x i) (if (= i (- (size x) 1)) tail (node "")))))
        (typed v "bool") (assign k dst (tag v)))
      (consume k "}") 0) dst))
(defun derive-ring ((k node) (x node) (sum bool)) node
  (fold (i 1 (size x)) (v (derive k "i64" (if sum "num(0)" "num(1)")))
    (let* ((right (judge k (at x i))))
      (typed right "i64")
      (derive k "i64" (cat (if sum "p_add(" "p_mul(") (surround (tag v) "," (cat (tag right) ")")))))))


(defun vector-text ((args node)) str
  (if (= (size args) 0) "NULL" (surround "(V[]){" (join args ",") "}")))
(defun occurrence ((x node) (key str)) bool
  (if (= (tag x) "(")
    (fold (i 0 (size x)) (matched false)
      (or matched (occurrence (at x i) key)))
    (= (tag x) key)))
(defun derive-lambda ((k node) (x node)) node
  (let* ((idx (book k)) (id (cat "lambda" (tag idx))) (local (node ""))
         (slots (node "")) (bindings (env k)) (ps (at x 1)))
    (demand (= (tag ps) "(") "lambda parameters")
    (fold (i 0 (size bindings)) (unused 0)
      (let* ((binding (at bindings i)) (v (at binding 0)))
        (if (or (> (size (at idx 4)) 0) (occurrence x (tag binding)))
          (progn
            (push! local (pair (tag binding)
              (pair (surround "self.o->items[" (decimal (size slots)) "]") (node (ty v)))))
            (push! slots v))
          (assert true)) 0))
    (prove-function idx id ps (type-of (at x 2)) x 3 local)
    (derive k (signature-text ps (type-of (at x 2))) (cat (surround "closure(" id ",")
      (surround (decimal (size slots)) "," (cat (vector-text slots) ")"))))))
(defun derive-apply ((k node) (x node)) node
  (let* ((f (judge k (at x 1))) (sig (at (source (ty f)) 0))
         (ts (at sig 1)) (args (node "")))
    (demand (and (= (op-name sig) "fn") (= (size x) (+ 2 (size ts)))) "callback signature")
    (fold (i 0 (size ts)) (dummy 0)
      (let* ((v (judge k (at x (+ 2 i)))))
        (typed v (type-of (at ts i))) (push! args v) 0))
    (derive k (type-of (at sig 2)) (cat (surround (tag f) ".o->code(" (tag f))
                          (surround "," (vector-text args) ")")))))
(defun derive-eq ((k node) (x node)) node
  (demand (= (size x) 3) "equality arity")
  (let* ((lhs (judge k (at x 1))) (rhs (judge k (at x 2))) (t (ty lhs)))
    (typed rhs t)
    (demand (or (= t "i64") (= t "str") (= t "bool")) "bad equality")
    (let* ((rhs (cat (if (= t "str") "p_streq(" "p_eq(")
                    (surround (tag lhs) "," (cat (tag rhs) ")")))))
      (derive k "bool" (if (= (op-name x) "=") rhs (surround "p_not(" rhs ")"))))))
(defun derive-call ((k node) (x node) (tail node) (explicit bool)) node
  (let* ((binding (find-signature (book k) (part x 0))))
    (unless (> (size binding) 0) (reject (cat "unknown call " (part x 0))))
    (let* ((id (part binding 0)) (sig (at binding 1)) (prim (begins id "p_"))
           (arity (if prim (- (size sig) 3) (size (at sig 2))))
           (ret (if prim (part sig 2) (type-of (at sig 3)))) (args (node "")))
      (demand (= explicit (or (= id "p_build") (= id "p_run") (= id "p_assemble") (= id "p_step")))
              "native operation boundary")
      (demand (= (size x) (+ arity 1)) "argument count")
      (fold (i 0 arity) (unused 0)
        (let* ((v (judge k (at x (+ i 1)))))
          (typed v (if prim (type-of (at sig (+ i 3))) (type-of (at (at (at sig 2) i) 1))))
          (push! args v) 0))
      (if (= id (tag tail))
        (let ((first (number k)))
          ; Each argument must be preserved before any parameter is replaced.
          (fold (j 0 arity) (n 0)
            (derive k (ty (at args j)) (part args j)) 0)
          (consume k "a=next;")
          (fold (j 0 arity) (n 0)
            (consume k (surround "a[" (decimal j) (surround "]=" (slot (+ first j)) ";"))) 0)
          (drop-range k 0) (consume k "goto tail;")
          (push! tail x) (reserve k ret))
        (derive k ret (surround id "("
          (cat (if prim (join args ",") (cat "num(0)," (vector-text args))) ")")))))))
(defun oct ((s str) (i i64)) i64
  (let* ((n (- (byte-at s i) 48)))
    (demand (and (>= n 0) (< n 8)) "expected octal digit") n))
(defun derive-string ((k node) (s str)) node
  (let* ((v (reserve k "str")) (code (at k 1)) (line (part code (number code)))
         (prefix (cat (tag v) "=lit(\"")) (n (bytes prefix)))
    (demand (and (begins line prefix)
                 (= (bytes line) (+ n (* 4 (bytes s)) 3))
                 (= (slice line (- (bytes line) 3) (bytes line)) "\");")) "bad literal layout")
    (fold (i 0 (bytes s)) (unused 0)
      (let* ((j (+ n (* i 4))))
        (demand (and (= (byte-at line j) 92)
          (= (byte-at s i) (+ (* 64 (oct line (+ j 1))) (* 8 (oct line (+ j 2))) (oct line (+ j 3)))))
          "literal byte mismatch") 0))
    (tick code) v))

(defun checked-guard ((k node) (clause node) (pre bool)) unit
  (let* ((v (judge k (at clause 1))))
    (typed v "bool")
    (consume k (surround "if(!" (tag v)
      (if pre
        ".n)LP_FAIL(lit(\"\\162\\145\\161\\165\\151\\162\\145\\163\\040\\146\\141\\151\\154\\145\\144\"));"
        ".n)LP_FAIL(lit(\"\\145\\156\\163\\165\\162\\145\\163\\040\\146\\141\\151\\154\\145\\144\"));")))))
(defun checked-body ((k node) (x node) (start i64) (tail node)) node
  (let* ((pos (node (decimal start))) (post (node "")))
    (while (let* ((op (op-name (at x (number pos)))))
             (or (= op "ensures") (= op "requires") (= op "emits") (= op "decreases")))
      (let* ((c (at x (number pos))))
        (cond ((= (op-name c) "requires") (checked-guard k c true))
              ((= (op-name c) "ensures") (push! post c))
              (else (assert true)))
        (tick pos)))
    (let* ((v (derive-seq k x (number pos) (if (= (size post) 0) tail (node "")))))
      (if (> (size post) 0)
        (progn (bind-loc k "result" v) (checked-guard k (at post 0) false))
        (assert true))
      v)))
(defun macro-tree ((x node) (scope node) (counter node) (prefix str)) node
  (tick counter)
  (cond ((= (op-name x) "unquote") (at (find-last scope (part x 1)) 0))
        ((= (tag x) "(")
         (fold (i 0 (size x)) (out (node "("))
           (include-one out (macro-tree (at x i) scope counter prefix))))
        ((and (> (bytes (tag x)) 2) (begins (tag x) "#:"))
         (node (cat prefix (slice (tag x) 2 (bytes (tag x))))))
        (else x)))
(defun instantiate ((k node) (d node) (call node)) node
  (let* ((args (at d 2)) (counter (at (book k) 4)) (scope (node "")))
    (demand (= (+ (size args) 1) (size call)) "macro arity")
    (fold (i 0 (size args)) (n 0)
      (push! scope (pair (part args i) (at call (+ i 1)))) 0)
    (macro-tree (at (at d 3) 1) scope counter (surround "@" (tag counter) "-"))))
(defun derive-print ((k node) (v node)) node
  (let* ((t (ty v))
         (name (cond ((= t "str") "p_print") ((= t "i64") "p_showint")
                     ((= t "unit") "p_showunit") ((= t "bool") "p_showbool")
                     ((= t "list") "p_showlist") ((= t "node") "p_shownode")
                     (else "p_showfn"))))
    (derive k "unit" (cat name (surround "(" (tag v) ")")))))
(defun derive-list ((k node) (x node) (start i64)) node
  (let* ((args (node "")))
    (fold (i start (size x)) (n 0)
      (let* ((v (judge k (at x i)))) (typed v "i64") (push! args v) 0))
    (fold (i 0 (size args)) (xs (derive k "list" "num(0)"))
      (derive k "list" (surround "p_cons(" (part args (- (size args) (+ i 1)))
                         (surround "," (tag xs) ")"))))))

; Check a reduction independently: inspect free accumulator use, whitelist
; total terms, re-derive the private worker frame and consume the launcher.
(defun pure-term ((x node) (acc str)) unit
  (if (= (tag x) "(")
    (let* ((op (op-name x)))
      (cond ((or (= op "let") (= op "let*"))
             (pure-bindings x acc) (pure-term (at x 2) acc))
            (else
             (demand (or (= op "if") (= op "+") (= op "-") (= op "*") (= op "=")
                         (= op "/=") (= op "not") (= op "and") (= op "or")
                         (= op "<") (= op ">") (= op "<=") (= op ">=")
                         (= op "shl") (= op "shr") (= op "root20") (= op "logxor") (= op "logior")
                         (= op "logand")) "effect or trap in worker")
             (fold (i 1 (size x)) (n 0) (pure-term (at x i) acc) 0)
             (assert true))))
    (demand (not (or (= (tag x) acc) (= (tag x) "\"") (= (tag x) "nil"))) "invalid worker leaf")))
(defun pure-bindings ((x node) (acc str)) unit
  (demand (= (size x) 3) "worker sequence")
  (fold (i 0 (size (at x 1))) (n 0)
    (let* ((b (at (at x 1) i)))
      (demand (not (= (part b 0) acc)) "shadowed accumulator")
      (pure-term (at b 1) acc) 0))
  (assert true))
(defun monoid ((x node) (acc str)) str
  (let* ((op (op-name x)))
    (demand (= (size x) 3) "worker shape")
    (if (or (= op "let") (= op "let*"))
      (progn (pure-bindings x acc) (monoid (at x 2) acc))
      (progn
        (demand (or (= (part x 1) acc) (= (part x 2) acc)) "no accumulator")
        (pure-term (at x (if (= (part x 1) acc) 2 1)) acc)
        (cond ((= op "+") "p_add") ((= op "*") "p_mul") ((= op "logand") "p_band")
              ((= op "logior") "p_bor") ((= op "logxor") "p_xor")
              (else (reject "invalid reduction operator") ""))))))
(defun check-worker ((k node) (x node) (start i64) (lo node) (hi node) (sum node)) node
  (let* ((idx (book k)) (jobs (part idx 8)) (worker-id (cat "reduce" (part idx 7)))
         (small (and (> (size (at idx 8)) 0) (= (number (at idx 6)) 0)))
         (body (find-last (at idx 5) worker-id)) (cursor (copy-env body))
         (w (include-one (include-one (pair "0" idx) cursor) (node "")))
         (step (at x start)) (e (env k)) (captured (node ""))
         (acc (part (at x 2) 0)) (op (monoid step acc))
         (identity (cond ((= op "p_mul") "1") ((= op "p_band") "-1") (else "0"))))
    (if small (push! w (node "word")) (assert true))
    (typed sum "i64")
    (demand (= (+ start 1) (size x)) "extra worker step")
    (set-tag! cursor "1")
    (fold (j 0 (size e)) (n 0)
      (let* ((b (at e j)) (v (at b 0)))
        (if (occurrence step (tag b))
          (progn
            (demand (or (= (ty v) "bool") (= (ty v) "i64")) "non-scalar capture")
            (bind-loc w (tag b) (pair (surround (if small "w_num(task->env[" "task->env[") (decimal (size captured)) (if small "].n)" "]"))
                                     (node (ty v))))
            (push! captured v)) (assert true)) 0))
    (bind-loc w (part (at x 1) 0) (pair "idx" (node "i64")))
    (bind-loc w acc (pair "sum" (node "i64")))
    (consume w (surround "V sum=num(" identity ");"))
    (consume w "for(V idx=num(task->lo); idx.n<task->hi; ++idx.n){")
    (let* ((v (judge w step))) (typed v "i64") (consume w (surround "sum=" (tag v) ";}")))
    (consume w "task->value=sum.n; return NULL;}")
    (demand (= (number cursor) (size cursor)) "worker trailer")
    (demand (= (part body 0)
      (cat (surround "static void *" worker-id (if small "(void *ptr){Task *task=ptr; W s[" "(void *ptr){Task *task=ptr; V s["))
           (cat (tag w) "]={0};"))) "worker frame")
    (tick (at idx 6)) (tick (at idx 7))
    (consume k (cat (surround "if(" (tag lo) ".n<") (cat (tag hi) ".n){")))
    (consume k (cat (surround "uint64_t len=(uint64_t)" (tag hi) ".n-(uint64_t)") (cat (tag lo) ".n;")))
    (consume k (surround "Task tasks[" jobs (if (occurrence step "root20")
      "]; uint64_t limit=len/16384;" "]; uint64_t limit=len/262144;")))
    (consume k (cat (surround "unsigned n=limit<" jobs " ? (limit?limit:1) : ") (cat jobs ";")))
    (consume k (surround "const V *env=" (vector-text captured) ";"))
    (consume k (surround "uint64_t stride=len/n, start=(uint64_t)" (tag lo) ".n;"))
    (consume k "for(unsigned j=0;j<n;++j){tasks[j].env=env;tasks[j].lo=start;")
    (consume k (surround "tasks[j].hi=(j+1==n)?" (tag hi) ".n:(int64_t)(start+=stride);}"))
    (consume k (surround "dispatch(" worker-id ",tasks,n);"))
    (consume k (cat (surround "for(unsigned j=0;j<n;++j)" (tag sum) "=")
                    (surround op "(" (cat (tag sum) ",num(tasks[j].value));}"))))
    sum))


(defun judge ((k node) (x node)) node (judge-at k x (node "")))
(defun judge-at ((k node) (x node) (tail node)) node
  (tick (at (book k) 3))
  (let* ((key (tag x)))
    (cond ((= key "(")
           (let* ((op (op-name x)))
             (let* ((mac (find-last (at (book k) 4) op)))
             (cond ((> (size mac) 0) (judge-at k (instantiate k (at mac 0) x) tail))
                   ((= (size x) 0) (derive k "list" "num(0)"))
                   ((or (= op "let*") (= op "let")) (derive-scope k x tail false))
                   ((= op "function")
                    (let* ((b (find-signature (book k) (part x 1))) (sig (at b 1)))
                      (demand (= (op-name sig) "defun") "expected function")
                      (derive k (signature-text (at sig 2) (type-of (at sig 3)))
                        (surround "closure(" (part b 0) ",0,NULL)"))))
                   ((= op "print") (derive-print k (judge k (at x 1))))
                   ((= op "%echo") (let* ((v (judge k (at x 1))))
                     (if (= (ty v) "unit") v (derive-print k v))))
                   ((= op "implies")
                    (derive-if k (include-one (include-one (include-one (pair "(" (node "if"))
                      (at x 1)) (at x 2)) (node "true")) 0 tail))
                   ((or (= op "when") (= op "unless"))
                    (let* ((test (judge k (at x 1))))
                      (typed test "bool")
                      (consume k (surround (if (= op "when") "if(" "if(!") (tag test) ".n){"))
                      (derive-seq k x 2 tail) (consume k "}") (derive k "unit" "num(0)")))
                   ((and (= op "-") (= (size x) 2))
                    (derive-call k (include-one (include-one (pair "(" (node "-")) (node "0")) (at x 1)) (node "") false))
                   ((= op "/=") (derive-eq k x))
                   ((= op "list") (derive-list k x 1))
                   ((= op "quote") (derive-list k (at x 1) 0))
                   ((and (= op "progn") (= (size x) 1)) (derive k "unit" "num(0)"))
                   ((= op "if") (demand (= (size x) 4) "if arity") (derive-if k x 0 tail))
                   ((= op "cond") (derive-if k x 1 tail))
                   ((= op "and") (derive-bool k x true tail))
                   ((= op "or") (derive-bool k x false tail))
                   ((= op "while") (derive-while k x))
                   ((= op "fold") (derive-fold k x))
                   ((or (= op "with-borrow") (= op "with-borrow-mut")) (derive-scope k x (node "") true))
                   ((= op "progn") (derive-seq k x 1 tail))
                   ((= op "lambda") (derive-lambda k x))
                   ((= op "funcall") (derive-apply k x))
                   ((= op "=") (derive-eq k x))
                   ((= op "+") (derive-ring k x true))
                   ((= op "*") (derive-ring k x false))
                   ((= op "unsafe") (demand (= (size x) 2) "unsafe arity")
                    (derive-call k (at x 1) (node "") true))
                   ((or (= op "move!") (= op "share"))
                    (demand (= (size x) 2) "ownership arity")
                    (let ((v (judge k (at x 1)))) (typed v "node") v))
                   (else (derive-call k x tail false))))))
          ((= key "nil") (derive k "list" "num(0)"))
          ((= key "\"") (derive-string k (part x 0)))
          ((= key "true") (derive k "bool" "num(1)"))
          ((= key "false") (derive k "bool" "num(0)"))
          ((integer? key)
           (derive k "i64" (if (= (integer key) -9223372036854775808) "num(INT64_MIN)"
                              (surround "num(" (decimal (integer key)) ")"))))
          (else (let* ((binding (find-last (env k) key)))
                  (unless (> (size binding) 0) (reject (cat "unbound " key))) (at binding 0))))))

; All functions are checked under their signatures, including all recursive
; call sites. The entry derivation checks the top-level effect and unit return.
(defun prove-function ((idx node) (key str) (ps node) (ret str) (x node) (start i64) (scope node)) unit
  (let* ((body (find-last (signature-bucket (at idx 1) key) key)) (cursor (copy-env body))
         (k (include-one (include-one (pair "0" idx) cursor) scope))
         (tail (node (if (= start 4) key "")))
         (looping (and (> (size body) 2) (begins (part body 1) "V *next="))))
    (demand (> (size body) 0) "missing body")
    (demand (= (part (at idx 0) (number idx)) key) (cat "prototype mismatch " key))
    (tick idx)
    (set-tag! cursor (if looping "3" "1"))
    (fold (i 0 (size ps)) (unused 0)
      (let* ((p (at ps i)))
        (demand (= (size p) 2) "parameter shape")
        (bind-loc k (part p 0) (pair (surround "a[" (decimal i) "]") (node (type-of (at p 1))))) 0))
    (let* ((v (if (= key "entry") (derive-seq k x start (node "")) (checked-body k x start tail))))
      (tick (at idx 7)) (typed v ret)
      (demand (= looping (> (size tail) 0)) "tail entry mismatch")
      (when looping
        (demand (and (= (part body 1) (surround "V *next=s+" (tag k) ";"))
                     (= (part body 2) "tail:;")) "invalid tail parameter area")
        (set-tag! k (decimal (+ (number k) (size ps)))))
      (let* ((stack (begins (part body 0) (cat (header key) "{V s["))))
        (if stack
          (progn
            (demand (and (not looping) (= start 4) (= (op-name x) "defun") (<= (number k) 256)
                         (or (= ret "bool") (= ret "i64"))) "invalid stack frame")
            (fold (i 0 (size ps)) (n 0)
              (let ((t (part (at ps i) 1)))
                (demand (or (= t "bool") (= t "i64")) "managed stack argument") 0))
            (fold (i 4 (size x)) (n 0)
              (let ((term (at x i)))
                (pure-term (if (or (= (op-name term) "ensures") (= (op-name term) "requires"))
                             (at term 1) term) "") 0))
            (demand (= (part body 0) (cat (header key)
              (surround "{V s[" (if (= (number k) 0) "1" (tag k)) "]={0};"))) "stack extent mismatch")
            (consume k (surround "return " (tag v) ";}")))
          (progn
            (demand (= (part body 0) (cat (header key) (surround "{V *s=enter(" (tag k) ");")))
                    (cat "frame extent mismatch " key))
            (consume k (surround "return leave(s," (tag v) ");}"))))
        (demand (= (number cursor) (size cursor)) (cat "extra instructions " key))))))
(defun validate-mode ((src str) (code str) (jobs str) (echo bool) (small bool)) node
  (let* ((forms (source src)) (index (c-index (split-lines code) jobs))
         (n (node "0")) (th (node "0")) (script (node "(")))
    (if small (push! (at index 8) (node "word")) (assert true))
    (register index forms)
    (fold (i 0 (size forms)) (unused 0)
      (let* ((d (at forms i)) (op (op-name d)))
        (cond ((= op "defun")
               (prove-function index (cat "f" (tag n)) (at d 2) (type-of (at d 3)) d 4 (node "")) (tick n))
              ((= op "defthm")
               (prove-function index (cat "thm" (tag th)) (at d 2) "bool" d 3 (node "")) (tick th))
              ((= op "defmacro") (assert true))
              (else (push! script (if echo (include-one (pair "(" (node "%echo")) d) d)))) 0))
    (push! script (pair "(" (node "progn")))
    (prove-function index "entry" (node "(") "unit" script 0 (node ""))
    (demand (= (number index) (size (at index 0))) "unchecked function")
    (demand (= (number (at index 6)) (size (at index 5))) "unchecked worker")
    (push! index n) (push! index th) index))
(defun validate ((src str) (code str) (jobs str) (echo bool)) node
  (validate-mode src code jobs echo false))
; END TRANSLATION KERNEL

; BEGIN METAL BACKEND
; The Metal dialect is deliberately closed. User names are resolved to
; generated identifiers. No source fragment can inject MSL or solver commands.
; Values carry type, MSL, signed interval and an optional bit-vector term.
(defun gpu-val ((t str) (code str) (lo i64) (hi i64) (term-text str)) node
  (require (and (<= -2147483648 lo) (<= lo hi) (<= hi 2147483647))
    (cat "E_PROOF: possible i32 overflow in " code))
  (let* ((v (node t)))
    (put v code) (put v (decimal lo)) (put v (decimal hi)) (put v term-text) v))
(defun gpu-code ((v node)) str (get v 0))
(defun gpu-lo ((v node)) i64 (integer (get v 1)))
(defun gpu-hi ((v node)) i64 (integer (get v 2)))
(defun gpu-term ((v node)) str
  (require (not (= (get v 3) "")) "E_UNSUPPORTED: proof requires an integer or Boolean expression")
  (get v 3))
(defun gpu-bv ((x i64)) str (cat3 "(_ bv" (decimal (logand x 4294967295)) " 32)"))
(defun gpu-scalar ((t str) (s str)) node (gpu-val t s 0 0 ""))
(defun gpu-bool ((s str) (e str)) node (gpu-val "bool" s 0 1 e))
(defun gpu-expect ((v node) (t str)) unit
  (require (= (tag v) t) (cat4 "E_TYPE: expected " t ", got " (tag v))))
(defun gpu-msl ((t str)) str (if (= t "i32") "int" t))
(defun gpu-words? ((t str)) bool (or (= t "int2") (= t "int4")))
(defun gpu-dim ((t str)) i64
  (cond ((or (= t "int2") (= t "float2") (= t "float2x2")) 2)
        ((or (= t "float3") (= t "float3x3")) 3)
        ((or (= t "int4") (= t "float4") (= t "float4x4")) 4)
        (else 1)))
(defun gpu-matrix? ((t str)) bool
  (or (= t "float2x2") (= t "float3x3") (= t "float4x4")))
(defun gpu-vector? ((t str)) bool
  (or (= t "float2") (= t "float3") (= t "float4")))
(defun gpu-layout ((t str)) str
  (require (or (= t "i32") (gpu-words? t) (= t "float") (gpu-vector? t) (gpu-matrix? t))
    (cat "E_TYPE: invalid GPU element " t))
  (let* ((d (decimal (gpu-dim t))))
    (cat4 "{" d (if (gpu-matrix? t) (cat "," d) ",1") (if (or (= t "i32") (gpu-words? t)) ",true}" ",false}"))))
(defun gpu-min ((x i64) (y i64)) i64 (if (< x y) x y))
(defun gpu-max ((x i64) (y i64)) i64 (if (> x y) x y))
(defun gpu-min4 ((a i64) (b i64) (c i64) (d i64)) i64 (gpu-min (gpu-min a b) (gpu-min c d)))
(defun gpu-max4 ((a i64) (b i64) (c i64) (d i64)) i64 (gpu-max (gpu-max a b) (gpu-max c d)))
(defun gpu-infix ((a node) (op str) (b node)) str
  (cat4 "(" (gpu-code a) (cat3 " " op " ") (cat (gpu-code b) ")")))
(defun gpu-op ((op str)) str
  (cond ((= op "=") "==") ((= op "/=") "!=") ((= op "logand") "&")
        ((= op "shl") "<<") ((= op "shr") ">>") ((= op "and") "&&")
        ((= op "or") "||") (else op)))
(defun gpu-int-op ((op str) (a node) (b node)) node
  (let* ((x (gpu-lo a)) (y (gpu-hi a)) (u (gpu-lo b)) (v (gpu-hi b))
         (code (gpu-infix a (gpu-op op) b))
         (sop (cond ((= op "+") "bvadd") ((= op "*") "bvmul") (else (binary-op op))))
         (expr-bv (smt2 sop (gpu-term a) (gpu-term b))))
    (cond ((= op "+") (gpu-val "i32" code (+ x u) (+ y v) expr-bv))
          ((= op "-") (gpu-val "i32" code (- x v) (- y u) expr-bv))
          ((= op "*")
           (gpu-val "i32" code
             (if (and (< x 0) (> y 0) (= (gpu-code a) (gpu-code b))) 0 (gpu-min4 (* x u) (* y u) (* x v) (* y v)))
             (gpu-max4 (* x u) (* y u) (* x v) (* y v)) expr-bv))
          ((= op "logand")
           (require (>= u 0) "E_PROOF: expected nonnegative bit mask")
           (gpu-val "i32" code 0 v expr-bv))
          ((or (= op "shr") (= op "shl"))
           (require (and (>= x 0) (>= u 0) (<= v 30)) "E_PROOF: unsafe shift")
           (if (= op "shr")
             (gpu-val "i32" code (shr x v) (shr y u) expr-bv)
             (gpu-val "i32" code (shl x u) (shl y v) expr-bv)))
          (else (require (or (= op "<=") (= op "<") (= op ">") (= op ">=") (= op "=") (= op "/="))
                    (cat "E_TYPE: unknown i32 operation " op))
                (gpu-bool code expr-bv)))))
(defun gpu-binary ((op str) (a node) (b node)) node
  (let* ((ta (tag a)) (tb (tag b)) (code (gpu-infix a (gpu-op op) b)))
    (cond ((or (= op "and") (= op "or"))
           (gpu-expect a "bool") (gpu-expect b "bool")
           (gpu-bool code (smt2 op (gpu-term a) (gpu-term b))))
          ((and (= ta "i32") (= tb "i32")) (gpu-int-op op a b))
          ((and (or (= op "+") (= op "-") (= op "*"))
                (or (gpu-vector? ta) (= ta "float") (gpu-matrix? ta)) (= ta tb))
           (gpu-scalar ta code))
          ((and (= op "*") (gpu-matrix? ta) (gpu-vector? tb) (= (gpu-dim ta) (gpu-dim tb)))
           (gpu-scalar tb code))
          ((and (= op "*") (= ta "float") (or (gpu-vector? tb) (gpu-matrix? tb)))
           (gpu-scalar tb code))
          ((and (= op "*") (= tb "float") (or (gpu-vector? ta) (gpu-matrix? ta)))
           (gpu-scalar ta code))
          ((and (= op "dot") (gpu-vector? ta) (= ta tb))
           (gpu-scalar "float" (cat4 "dot(" (gpu-code a) "," (cat (gpu-code b) ")"))))
          ((and (= op "cross") (= ta "float3") (= ta tb))
           (gpu-scalar ta (cat4 "cross(" (gpu-code a) "," (cat (gpu-code b) ")"))))
          (else (fail (cat4 "E_TYPE: " op (cat " " ta) (cat " " tb)))))))

; Context: bindings, statements, SMT prelude, obligations, uniform ranges,
; input layouts, input declarations, grid, phase. Expressions are strict,
; including both operands of a select. Every load must be independently safe.
(defun gpu-assertion ((g node) (formula str)) unit
  (put (at g 2) (smt1 "assert" formula)))
(defun gpu-goal ((g node) (formula str) (msg str)) unit
  (push! (at g 3) (one msg (node formula))))
(defun gpu-name ((g node)) str
  (move g (+ (pos g) 1)) (cat "v" (tag g)))
(defun gpu-bind ((g node) (key str) (v node)) unit
  (push! (at g 0) (one key v)))
(defun gpu-lookup ((g node) (name str)) node
  (let* ((b (lookup (at g 0) name)))
    (require (found b) (cat "E_NAME: unknown GPU variable " name)) (at b 0)))
(defun gpu-save ((g node) (v node)) node
  (let* ((id (gpu-name g)) (t (tag v)) (s (get v 3)))
    (require (not (begins t "buffer:")) "E_TYPE: buffers can only be loaded")
    (put (at g 1) (cat4 "  const " (gpu-msl t) (cat3 " " id " = ") (cat (gpu-code v) ";")))
    (if (= s "") (progn0)
      (put (at g 2) (cat4 "(define-fun " id (if (= t "bool") " () Bool " " () (_ BitVec 32) ") (cat s ")"))))
    (gpu-val t id (gpu-lo v) (gpu-hi v) (if (= s "") "" id))))
(defun gpu-constant ((x node)) node
  (require (and (= (size x) 0) (integer? (tag x))) "E_TYPE: expected i32 literal")
  (let ((n (integer (tag x))))
    (gpu-val "i32" (if (= n -2147483648) "(-2147483647-1)" (decimal n)) n n (gpu-bv n))))
(defun gpu-construct ((g node) (op str) (x node)) node
  (let* ((dim (gpu-dim op)) (pieces (node ""))
         (argty (if (gpu-matrix? op) (cat "float" (decimal dim)) "float")))
    (arity x dim)
    (fold (i 1 (size x)) (unused 0)
      (let* ((v (gpu-expr g (at x i))))
        (gpu-expect v argty) (put pieces (gpu-code v)) 0))
    (gpu-scalar op (cat4 op "(" (join pieces ",") ")"))))
; Raw integer words (including packed pixel channels) have no assumed range.
(defun gpu-word ((g node) (code str)) node
  (let ((id (gpu-name g)))
    (put (at g 2) (cat3 "(declare-const " id " (_ BitVec 32))"))
    (gpu-val "i32" code -2147483648 2147483647 id)))
(defun gpu-load ((g node) (x node)) node
  (arity x 2)
  (require (= (get g 8) "body") "E_TYPE: buffer read outside kernel body")
  (let* ((buf (gpu-lookup g (get x 1))) (t (tag buf))
         (index (gpu-expr g (at x 2))))
    (require (begins t "buffer:") "E_TYPE: load requires a buffer")
    (gpu-expect index "i32")
    (gpu-goal g (smt2 "bvult" (gpu-term index) "extent") "buffer index out of range")
    (let* ((element (slice t 7 (bytes t))) (code (cat4 (gpu-code buf) "[" (gpu-code index) "]")))
      (if (= element "i32")
        (gpu-word g code)
        (gpu-scalar element code)))))
(defun gpu-choice ((g node) (x node)) node
  (arity x 3)
  (let* ((test (gpu-expr g (at x 1))) (yes (gpu-expr g (at x 2))) (no (gpu-expr g (at x 3))))
    (gpu-expect test "bool") (gpu-expect no (tag yes))
    (let ((code (cat4 "(" (gpu-code test) (cat3 "?" (gpu-code yes) ":") (cat (gpu-code no) ")"))))
      (require (not (begins (tag yes) "buffer:")) "E_TYPE: cannot select buffers")
      (gpu-val (tag yes) code (gpu-min (gpu-lo yes) (gpu-lo no)) (gpu-max (gpu-hi yes) (gpu-hi no))
        (if (= (get yes 3) "") "" (smt3 "ite" (gpu-term test) (gpu-term yes) (gpu-term no)))))))
; Only finite, bounded decimal syntax enters the generated MSL literal.
(defun gpu-real? ((s str)) bool
  (let* ((start (if (= (peek s 0) 45) 1 0)) (n (bytes s)))
    (and (>= (- n start) 3) (<= n 32)
      (= (fold (i start n) (dots 0)
           (let* ((b (byte-at s i)))
             (cond ((and (> i start) (< i (- n 1)) (= b 46)) (+ dots 1))
                   ((and (>= b 48) (<= b 57)) dots)
                   (else 100)))) 1))))
; Universal iteration index for load safety. The nonempty minimum lies in
; the body's interval. Do not equate it to a particular symbolic iteration.
(defun gpu-min-over ((g node) (x node)) node
  (arity x 2)
  (require (= (get g 8) "body") "E_TYPE: min-over requires a kernel body")
  (require (not (found (at g 11))) "E_LIMIT: nested min-over")
  (set-tag! (at g 11) "loop")
  (let* ((pair (at x 1)) (old (at g 0)) (i (gpu-name g)) (best (gpu-name g)))
    (require (and (group? pair) (= (size pair) 2)) "E_TYPE: expected (index limit)")
    (name-ok (get pair 0))
    (let ((limit (gpu-expr g (at pair 1))))
      (gpu-expect limit "i32")
      (require (and (>= (gpu-lo limit) 1) (<= (gpu-hi limit) 4096))
               "E_PROOF: min-over requires 1..4096 iterations")
      (put (at g 2) (cat3 "(declare-const " i " (_ BitVec 32))"))
      (gpu-assertion g (smt2 "bvult" i (gpu-term limit)))
      (put (at g 1) (cat3 "  int " best " = 2147483647;"))
      ; Expose independent loads and minima to the Apple GPU scheduler.
      (if (>= (gpu-hi limit) 8) (put (at g 1) "  #pragma clang loop unroll_count(8)") (progn0))
      (put (at g 1) (cat4 "  for(int " i (cat4 "=0; " i "<" (gpu-code limit)) (cat3 "; ++" i "){")))
      (set-at! g 0 (copy-env old))
      (gpu-bind g (get pair 0) (gpu-val "i32" i 0 (- (gpu-hi limit) 1) i))
      (let* ((v (gpu-expr g (at x 2))) (lo (gpu-lo v)) (hi (gpu-hi v)))
        (gpu-expect v "i32")
        (set-tag! (at g 11) "")
        (set-at! g 0 old)
        (put (at g 1) (cat4 "    " best (cat4 " = min(" best ", " (gpu-code v)) ");\n  }"))
        (put (at g 2) (cat3 "(declare-const " best " (_ BitVec 32))"))
        (gpu-assertion g (smt2 "bvsle" (gpu-bv lo) best))
        (gpu-assertion g (smt2 "bvsle" best (gpu-bv hi)))
        (gpu-val "i32" best lo hi best)))))
(defun gpu-expr ((g node) (x node)) node
  (let* ((op (head x)))
    (cond ((not (group? x))
           (cond ((integer? (tag x)) (gpu-constant x))
                 ((gpu-real? (tag x)) (gpu-scalar "float" (cat (tag x) "f")))
                 ((or (= (tag x) "true") (= (tag x) "false")) (gpu-bool (tag x) (tag x)))
                 (else (gpu-lookup g (tag x)))))
          ((= op "let*")
           (require (not (= (get g 8) "grid")) "E_TYPE: grid must be a scalar expression")
           (arity x 2)
           (let* ((old (at g 0)) (pairs (at x 1)))
             (require (group? pairs) "E_TYPE: expected bindings")
             (set-at! g 0 (copy-env old))
             (each pairs (lambda ((b node)) unit
               (require (and (group? b) (= (size b) 2)) "E_TYPE: bad binding")
               (name-ok (get b 0))
               (gpu-bind g (get b 0) (gpu-save g (gpu-expr g (at b 1))))))
             (let ((v (gpu-expr g (at x 2)))) (set-at! g 0 old) v)))
          ((= op "load") (gpu-load g x))
          ((= op "min-over") (gpu-min-over g x))
          ((= op "if") (gpu-choice g x))
          ((or (gpu-matrix? op) (gpu-vector? op)) (gpu-construct g op x))
          ((= op "lane")
           (arity x 2)
           (let* ((v (gpu-expr g (at x 1))) (i (gpu-lo (gpu-constant (at x 2)))) (t (tag v)))
             (require (and (> (gpu-dim t) 1) (>= i 0) (< i (gpu-dim t))) "E_TYPE: component out of range")
             (let ((code (cat4 "(" (gpu-code v) ")[" (cat (decimal i) "]"))))
               (if (gpu-words? t) (gpu-word g code)
                 (gpu-scalar (if (gpu-matrix? t) (cat "float" (decimal (gpu-dim t))) "float") code)))))
          ((= op "transpose")
           (arity x 1)
           (let ((matrix (gpu-expr g (at x 1))))
             (require (gpu-matrix? (tag matrix)) "E_TYPE: transpose requires a matrix")
             (gpu-scalar (tag matrix) (cat3 "transpose(" (gpu-code matrix) ")"))))
          ((= op "float")
           (arity x 1)
           (let ((v (gpu-expr g (at x 1))))
             (gpu-expect v "i32") (gpu-scalar "float" (cat3 "float(" (gpu-code v) ")"))))
          ((= op "isqrt")
           (arity x 1)
           (require (= (get g 8) "body") "E_TYPE: isqrt is only available in a kernel body")
           (let* ((v (gpu-expr g (at x 1))) (id (gpu-name g)))
             (gpu-expect v "i32")
             (require (and (>= (gpu-lo v) 0) (< (gpu-hi v) 1048576)) "E_PROOF: isqrt domain")
             (set-tag! (at g 9) "root")
             (put (at g 2) (cat3 "(declare-const " id " (_ BitVec 32))"))
             (gpu-assertion g (smt2 "bvule" id (gpu-bv 1023)))
             (gpu-val "i32" (cat3 "lp_isqrt(" (gpu-code v) ")") 0 1023 id)))
          ((or (= op "min") (= op "max"))
           (arity x 2)
           (let* ((a (gpu-expr g (at x 1))) (b (gpu-expr g (at x 2))) (small (= op "min")))
             (gpu-expect a "i32") (gpu-expect b "i32")
             (gpu-val "i32" (cat4 "lp_" op "(" (cat4 (gpu-code a) "," (gpu-code b) ")"))
               (if small (gpu-min (gpu-lo a) (gpu-lo b)) (gpu-max (gpu-lo a) (gpu-lo b)))
               (if small (gpu-min (gpu-hi a) (gpu-hi b)) (gpu-max (gpu-hi a) (gpu-hi b)))
               (smt3 "ite" (smt2 "bvslt" (gpu-term a) (gpu-term b))
                 (gpu-term (if small a b)) (gpu-term (if small b a))))))
          (else
            (require (>= (size x) 3) (cat "E_TYPE: invalid GPU operation " op))
            (require (or (= (size x) 3) (= op "+") (= op "*") (= op "and") (= op "or"))
                     "E_TYPE: binary operation")
            (fold (i 2 (size x)) (a (gpu-expr g (at x 1)))
              (gpu-binary op a (gpu-expr g (at x i))))))))


(defun gpu-uniform ((g node) (x node)) unit
  (require (= (size x) 4) "E_TYPE: uniform needs a lower and upper bound")
  (let* ((lo (gpu-lo (gpu-constant (at x 2)))) (hi (gpu-hi (gpu-constant (at x 3))))
         (slot (decimal (size (at g 4)))) (id (cat "u" slot)))
    (gpu-bind g (get x 0) (gpu-val "i32" (cat3 "p[" slot "]") lo hi id))
    (put (at g 4) (cat4 "{" (decimal lo) "," (cat (decimal hi) "}")))
    (put (at g 2) (cat3 "(declare-const " id " (_ BitVec 32))"))
    (gpu-assertion g (smt2 "bvsle" (gpu-bv lo) id))
    (gpu-assertion g (smt2 "bvsle" id (gpu-bv hi)))))
(defun gpu-parameter ((g node) (x node)) unit
  (require (and (group? x) (>= (size x) 2)) "E_TYPE: expected kernel parameter")
  (let* ((key (get x 0)) (t (at x 1)))
    (name-ok key)
    (require (not (or (= key "gid") (= key "count") (found (lookup (at g 0) key))))
      (cat "E_NAME: reserved or duplicate kernel parameter " key))
    (if (= (tag t) "i32")
      (progn
        (require (= (size (at g 5)) 0) "E_TYPE: list uniforms before buffers")
        (gpu-uniform g x))
      (progn
        (require (and (= (size x) 2) (= (head t) "buffer") (= (size t) 2)) "E_TYPE: expected (buffer T)")
        (let* ((elem (get t 1)) (bindings (at g 5)) (id (cat "in" (decimal (size bindings)))))
          (require (< (size bindings) 29) "E_LIMIT: too many Metal buffers")
          (put bindings (gpu-layout elem))
          (put (at g 6) (cat4 "device const " (gpu-msl elem) (cat3 "* " id " [[buffer(")
                             (cat (decimal (+ 1 (size bindings))) ")]]")))
          (gpu-bind g key (gpu-scalar (cat "buffer:" elem) id)))))))
(defun gpu-prove ((g node) (opts node) (reduce bool)) unit
  (let* ((decls (join (at g 2) "\n")) (goals (at g 3))
         (base (cat "(set-option :timeout 5000)\n(set-logic QF_BV)\n" (cat decls "\n"))))
    (require (= (z3-query (cat base "(check-sat)\n")) "sat\n") "E_SOLVER: kernel domain inconclusive or empty")
    (each goals (lambda ((goal node)) unit
      (let ((reply (z3-query (cat4 base "(assert (not " (get goal 0) "))\n(check-sat)\n"))))
        (require (= reply "unsat\n") (if (= reply "sat\n") (cat "E_PROOF: " (tag goal))
                                         "E_SOLVER: GPU proof inconclusive")))))
    ; For positive SIMD width, each active group has a unique leader.
    ; The host allocates ceil(n/width) slots; padding can't own a slot.
    (if reduce
      (require (= (z3-query
        "(set-option :timeout 5000)
         (declare-const n Int) (declare-const w Int)
         (declare-const i Int) (declare-const j Int)
         (assert (and (> n 0) (<= n 268435456) (> w 0) (<= w 1024)
                      (<= 0 i) (< i n) (<= 0 j) (< j n)))
         (assert (or (>= (div i w) (div (+ n (- w 1)) w))
                     (and (= 0 (mod i w)) (= 0 (mod j w)) (= (div i w) (div j w)) (distinct i j))
                     (> (* 4194303 w) 4294967295) (> (* n 4194303) 9223372036854775807)))
         (check-sat)") "unsat\n") "E_SOLVER: SIMD reduction obligations failed")
      (progn0))
    (if (found (at g 9))
      (require (= (z3-query "(set-option :timeout 5000)
(set-logic QF_NIA)
(declare-const x Int) (declare-const r Int) (declare-const b Int)
(define-fun t () Int (+ r b))
(define-fun next () Int (ite (<= (* t t) x) t r))
(assert (and (<= 0 x) (< x 1048576) (<= 0 r) (<= r 1023) (<= 1 b) (<= b 512)
 (<= (* r r) x) (< x (* (+ r (* 2 b)) (+ r (* 2 b))))))
(check-sat)
(assert (not (and (<= (* next next) x) (< x (* (+ next b) (+ next b))) (<= next 1023) (< (* t t) 2147483648))))
(check-sat)
") "sat\nunsat\n") "E_SOLVER: isqrt step not established")
      (progn0))
    ; Array byte offsets are evaluated by the host and Metal as size_t.
    ; Prove separation for all layouts (4 to 64 bytes of Metal storage).
    (require (= (z3-query "(set-option :timeout 5000)
      (declare-const i Int) (declare-const j Int) (declare-const n Int) (declare-const s Int)
      (assert (and (<= 0 i) (< i j) (< j n) (<= n 268435456) (<= 4 s) (<= s 64)))
      (check-sat)
      (assert (or (> (+ (* i s) s) (* j s)) (> (+ (* j s) s) (* n s)) (> (* n s) 17179869184)))
      (check-sat)") "sat\nunsat\n") "E_SOLVER: overlapping map elements")
    (move opts (+ (size goals) 1 (if reduce 1 0) (if (found (at g 9)) 1 0) (if (found (at g 10)) 1 0)))))
(defun gpu-aligned? ((g node)) bool
  (let* ((query (cat3 "(set-logic QF_BV)\n(set-option :timeout 5000)\n" (join (at g 2) "\n")
                   "\n(assert (distinct (bvand extent #x000000ff) #x00000000))\n(check-sat)\n")))
    (= (z3-query query) "unsat\n")))
(defun gpu-shader ((g node) (reduce bool) (v node)) str
  (let* ((parts (node "")) (params (node "")) (aligned (gpu-aligned? g)))
    (if aligned (set-tag! (at g 10) "aligned") (progn0))
    (put parts "#include <metal_stdlib>\nusing namespace metal;")
    (put parts "inline int lp_min(int a,int b){return min(a,b);}\ninline int lp_max(int a,int b){return max(a,b);}")
    (put parts "inline int lp_isqrt(int x){ int r=0; for(int b=512;b;b>>=1){int t=r+b; r=t*t<=x?t:r;} return r; }")
    (put params "constant int *p [[buffer(0)]]")
    (put params (cat3 "device " (if reduce "uint" (gpu-msl (tag v))) " *out [[buffer(1)]]"))
    (each (at g 6) (lambda ((s node)) unit (push! params s)))
    (put params "uint tid [[thread_position_in_grid]]")
    (if reduce
      (progn (put params "uint lane [[thread_index_in_simdgroup]]")
             (put params "uint width [[threads_per_simdgroup]]")) (progn0))
    (put parts (cat3 "kernel void lp_main(" (join params ",\n    ") "){"))
    (put parts (cat3 "  const int count=p[" (decimal (size (at g 4))) "];"))
    (if reduce (put parts "  uint contribution=0;") (progn0))
    (if aligned (put parts "  {") (put parts "  if(tid<uint(count)){"))
    (put parts "  const int gid=int(tid);")
    (put parts (join (at g 1) "\n"))
    (if reduce
      (progn
        (put parts (cat3 "  contribution=uint(" (gpu-code v) ");\n  }"))
        (put parts "  uint subtotal=simd_sum(contribution);")
        (put parts (if aligned "  if(!lane) out[tid/width]=subtotal;"
          "  if(!lane && tid<uint(count)) out[tid/width]=subtotal;")))
      (put parts (cat3 "  out[tid]=" (gpu-code v) ";\n  }")))
    (put parts "}") (join parts "\n")))
(defun gpu-host ((g node) (reduce bool) (t str) (shader str)) str
  (let* ((out (node "")))
    (put out "// lispect-metal\n#include \"lispect-metal.h\"")
    (put out "static lp::Program LP_PROGRAM(){return {")
    (put out (cat3 "R\"LP(" shader ")LP\","))
    (put out (cat3 "{" (join (at g 4) ",") "},"))
    (put out (cat3 "{" (join (at g 5) ",") "},"))
    (put out (cat (gpu-layout t) (if reduce ",true," ",false,")))
    (put out (cat3 "[](const int *p){return " (get g 7) ";}};}"))
    (put out "#ifndef LP_LIBRARY\nint main(int argc,char **argv){return lp::cli(LP_PROGRAM(),argc,argv);}\n#endif")
    (join out "\n")))
(defun gpu-compile ((forms node) (op str) (opts node)) str
  (require (and (= (size forms) 1) (= (head (at forms 0)) "defkernel")) "E_TYPE: one defkernel per GPU module")
  (let* ((x (at forms 0)) (g (node "0")))
    (require (or (= (size x) 6) (= (size x) 7)) "E_TYPE: expected defkernel name parameters output grid [ensures] body")
    (name-ok (get x 1))
    (require (= (get opts 0) "1") "E_USAGE: --jobs is a CPU option")
    (fold (i 0 12) (dummy 0) (put g "") 0)
    (set-tag! (at g 8) "grid")
    (require (<= (size (at x 2)) 128) "E_LIMIT: maximum 128 parameters")
    (require (group? (at x 2)) "E_TYPE: kernel parameters must be a list")
    (each (at x 2) (lambda ((param node)) unit (gpu-parameter g param)))
    (let* ((output-type (at x 3)) (mode (head output-type)) (reduce (= mode "sum"))
           (t (get output-type 1)) (grid (at x 4)))
      (require (and (= (size output-type) 2) (or (= mode "map") (and reduce (= t "i32"))))
        "E_TYPE: expected (map T) or (sum i32)")
      (gpu-layout t)
      (require (and (= (head grid) "grid") (= (size grid) 2)) "E_TYPE: expected (grid extent)")
      (let* ((n (gpu-expr g (at grid 1))))
        (gpu-expect n "i32")
        (require (and (> (gpu-lo n) 0) (<= (gpu-hi n) 268435456)) "E_PROOF: grid must be in 1..268435456")
        (set-tag! (at g 7) (gpu-code n))
        (put (at g 2) (cat3 "(define-fun extent () (_ BitVec 32) " (gpu-term n) ")"))
        (put (at g 2) "(declare-const gid (_ BitVec 32))")
        (gpu-assertion g "(bvult gid extent)")
        (gpu-bind g "gid" (gpu-val "i32" "gid" 0 (- (gpu-hi n) 1) "gid"))
        (gpu-bind g "count" (gpu-val "i32" "count" (gpu-lo n) (gpu-hi n) "extent"))
        (set-tag! (at g 8) "body")
        (let* ((v (gpu-expr g (at x (- (size x) 1)))))
          (gpu-expect v t)
          (gpu-goal g "(and (bvsgt extent #x00000000) (bvule extent #x10000000))" "invalid extent")
          (if reduce
            (gpu-goal g (smt2 "bvule" (gpu-term v) (gpu-bv 4194303)) "sum contribution outside 0..4194303")
            (progn0))
          (let* ((shader (gpu-shader g reduce v)))
            (if (= (size x) 7)
              (let* ((post (at x 5)))
                (require (= (head post) "ensures") "E_TYPE: expected ensures")
                (arity post 1)
                (gpu-bind g "result" v)
                (set-tag! (at g 8) "proof")
                (let* ((test (gpu-expr g (at post 1))))
                  (gpu-expect test "bool") (gpu-goal g (gpu-term test) "kernel postcondition failed")))
              (progn0))
            (gpu-prove g opts reduce)
            (if (= op "emit-metal") shader (gpu-host g reduce t shader))))))))

; END METAL BACKEND

; BEGIN INTERVAL PASS
; Project a counted predicate onto its low coordinate fields. This pass
; never matches filenames, function names, radii or a specific arrangement
; of quadrics. Unsupported shapes yield an empty candidate.
(defun iv-bin ((op str) (a node) (b node)) node (add (two "(" (node op) a) b))
(defun iv-if ((test node) (yes node) (no node)) node (add (iv-bin "if" test yes) no))
(defun iv-num ((n i64)) node (node (decimal n)))
(defun iv-text ((x node)) str
  (if (group? x)
    (let ((pieces (node "")))
      (each x (lambda ((a node)) unit (put pieces (iv-text a))))
      (cat3 "(" (join pieces " ") ")"))
    (tag x)))
(defun iv-same ((x node) (y node)) bool (= (iv-text x) (iv-text y)))
(defun iv-binding ((name str) (rhs node)) node (two "(" (node name) rhs))
(defun iv-var ((i i64)) str (cat "u" (decimal i)))
(defun iv-arity ((x node) (name str) (n i64)) bool
  (and (= (head x) name) (= (size x) (+ n 1))))
(defun iv-fits ((x node) (budget node)) bool
  (if (<= (pos budget) 0) false
    (progn
      (move budget (- (pos budget) 1))
      (fold (i 0 (size x)) (ok true) (and ok (iv-fits (at x i) budget))))))
(defun iv-compare? ((op str)) bool
  (or (= op "<") (= op "<=") (= op ">") (= op ">=")))
(defun iv-math? ((op str)) bool (or (= op "+") (= op "-") (= op "*")))
(defun iv-expand ((x node) (env node) (outer bool)) node
  (let ((op (head x)))
    (cond
      ((not (group? x))
       (let ((ref (lookup env (tag x))))
         (cond ((found ref) (at ref 0))
               ((integer? (tag x)) (iv-num (integer (tag x))))
               (else (missing)))))
      ((and (or (= op "let") (= op "let*")) (= (size x) 3))
       (let* ((pairs (at x 1)) (local-env (copy-env env))
              (ok (fold (i 0 (size pairs)) (ok true)
                (let* ((b (at pairs i))
                       (val (iv-expand (at b 1) (if (= op "let") env local-env) false)))
                  (push! local-env (one (get b 0) val))
                  (and ok (found val))))))
         (if ok (iv-expand (at x 2) local-env outer) (missing))))
      ((and outer (iv-arity x "fold" 3))
       (let* ((r (at x 1)) (a (at x 2)) (e (copy-env env))
              (n (iv-expand (at r 2) env false)))
         (push! e (one (get r 0) (node "it")))
         (push! e (one (get a 0) (node "acc")))
         (if (and (= (get r 1) "0") (= (get a 1) "0") (found n))
           (iv-bin "fold" n (iv-expand (at x 3) e false)) (missing))))
      ((or (iv-math? op) (iv-compare? op) (= op "and") (= op "if")
           (= op "logand") (= op "shl") (= op "shr"))
       (let* ((out (one "(" (node op)))
              (ok (fold (i 1 (size x)) (ok true)
                     (let ((v (iv-expand (at x i) env false)))
                       (push! out (share v)) (and ok (found v))))))
         (if ok out (missing))))
      (else (missing)))))

; Recognize the radix and strip each coordinate selector. The bit-vector
; obligation checks both directions of this index map for the chosen rank.
(defun iv-scale ((x node) (n i64)) bool
  (or (and (= n 1) (= (tag x) "u0"))
      (and (iv-arity x "+" n)
           (fold (i 1 (size x)) (ok true) (and ok (= (get x i) "u0"))))
      (and (iv-arity x "*" 2)
        (or (and (= (get x 1) "u0") (= (get x 2) (decimal n)))
            (and (= (get x 2) "u0") (= (get x 1) (decimal n)))))))
(defun iv-side? ((x node)) bool
  (and (iv-arity x "shl" 2) (= (get x 1) "1") (= (get x 2) "u0")))
(defun iv-coordinate ((x node) (rank i64)) node
  (let ((op (head x)))
    (cond
      ((not (group? x))
       (if (or (= (tag x) "it") (= (tag x) "acc")) (missing) x))
      ((iv-side? x) (node "side"))
      ((and (iv-arity x "shr" 2) (iv-side? (at x 1)) (= (get x 2) "1")) (node "mid"))
      ((and (iv-arity x "shr" 2) (= (get x 1) "it") (iv-scale (at x 2) (- rank 1))) (node "z"))
      ((and (iv-arity x "logand" 2) (iv-arity (at x 2) "-" 2)
            (iv-side? (at (at x 2) 1)) (= (get (at x 2) 2) "1"))
       (let ((index (at x 1)))
         (cond ((= (tag index) "it") (node "x"))
               ((and (iv-arity index "shr" 2) (= (get index 1) "it")
                     (iv-scale (at index 2) 1)) (node (if (= rank 3) "y" "z")))
               (else (missing)))))
      ((or (and (iv-math? op) (>= (size x) 3))
           (iv-compare? op) (= op "and"))
       (let* ((out (one "(" (node op)))
              (ok (fold (i 1 (size x)) (ok true)
                    (let ((v (iv-coordinate (at x i) rank)))
                      (push! out (share v)) (and ok (found v))))))
         (if ok out (missing))))
      (else (missing)))))

; Refuse reassociation when signed thresholds could observe wraparound.
; All intermediate endpoints are within i32 before the next operation,
; so endpoint arithmetic itself fits i64.
(defun iv-bounds ((lo i64) (hi i64)) node
  (if (and (>= lo -2147483647) (<= hi 2147483647))
    (two "range" (iv-num lo) (iv-num hi)) (missing)))
(defun iv-range ((x node)) node
  (let ((s (tag x)) (op (head x)))
    (cond ((integer? s) (iv-bounds (integer s) (integer s)))
          ((= s "side") (iv-bounds 2 512))
          ((= s "mid") (iv-bounds 1 256))
          ((= s "u0") (iv-bounds 1 9))
          ((begins s "u") (iv-bounds -256 256))
          ((or (= s "x") (= s "y") (= s "z")) (iv-bounds 0 511))
          ((not (iv-math? op)) (missing))
          (else
            (fold (i 2 (size x)) (a (iv-range (at x 1)))
              (let ((b (iv-range (at x i))))
                (if (and (found a) (found b))
                  (let* ((l (pos (at a 0))) (h (pos (at a 1))) (u (pos (at b 0))) (v (pos (at b 1))))
                    (cond ((= op "+") (iv-bounds (+ l u) (+ h v)))
                          ((= op "-") (iv-bounds (- l v) (- h u)))
                          (else (iv-bounds
                            (if (and (= (size x) 3) (iv-same (at x 1) (at x 2))) 0
                              (gpu-min4 (* l u) (* l v) (* h u) (* h v)))
                            (gpu-max4 (* l u) (* l v) (* h u) (* h v))))))
                  (missing))))))))
(defun iv-flatten ((x node) (op str) (out node)) unit
  (if (= (head x) op)
    (progn (fold (i 1 (size x)) (n 0) (iv-flatten (at x i) op out) 0) (progn0))
    (push! out x)))
(defun iv-minus ((a node) (b node)) node
  (cond ((= (tag b) "0") a)
        ((and (= (tag a) "0") (iv-arity b "-" 2) (= (get b 1) "0")) (at b 2))
        (else (iv-bin "-" a b))))
(defun iv-plus ((a node) (b node)) node
  (cond ((= (tag a) "0") b) ((= (tag b) "0") a) (else (iv-bin "+" a b))))
; Infer the center by isolating one occurrence of the projected variable.
(defun iv-center ((x node)) node
  (cond ((= (tag x) "z") (iv-num 0))
        ((and (= (size x) 3) (or (= (head x) "+") (= (head x) "-")))
         (let* ((a (at x 1)) (b (at x 2)) (left (mentions? a "z"))
                (rest (share (if left b a))) (c (iv-center (if left a b))))
           (if (and (found c) (not (mentions? rest "z")))
             (cond ((= (head x) "+") (iv-minus c rest))
                   (left (iv-plus c rest))
                   (else (missing))) (missing))))
        (else (missing))))
(defun iv-reverse ((op str)) str
  (cond ((= op "<") ">") ((= op "<=") ">=") ((= op ">") "<") (else "<=")))
; The descriptor is [inside/outside, center, squared-radius budget, source].
(defun iv-classify ((p node)) node
  (if (not (and (= (size p) 3) (iv-compare? (head p))
                (found (iv-range (at p 1))) (found (iv-range (at p 2))))) (missing)
    (if (not (mentions? p "z")) (one "guard" p)
      (let* ((lhs (mentions? (at p 1) "z")) (left (at p (if lhs 1 2))) (right (at p (if lhs 2 1)))
             (op (if lhs (head p) (iv-reverse (head p))))
             (pieces (node "")) (squares (node "")))
        (iv-flatten left "+" pieces)
        (let* ((other (fold (i 0 (size pieces)) (sum (iv-num 0))
                         (let ((a (at pieces i)))
                           (if (mentions? a "z") (progn (push! squares a) sum) (iv-plus sum a)))))
               (sq (if (= (size squares) 1) (at squares 0) (missing)))
               (tight (or (= op "<") (= op ">=")))
               (budget (iv-minus (iv-minus right other) (iv-num (if tight 1 0))))
               (range (iv-range budget)))
          (if (and (iv-arity sq "*" 2) (iv-same (at sq 1) (at sq 2))
                   (not (mentions? right "z")) (found range) (< (pos (at range 1)) 1048576))
            (let* ((c (iv-center (at sq 1))) (cr (iv-range c)))
              (if (and (found cr) (>= (pos (at cr 0)) -1048576) (<= (pos (at cr 1)) 1048576))
                (add (two (if (or (= op "<") (= op "<=")) "in" "out") c budget) p)
                (missing)))
            (missing)))))))


; Intersect interiors with min; unite concentric exclusions with max.
; Count distinct centers only after grouping. The ordinary pass keeps
; its one-exclusion admission bound. A second group is experimental.
(defun iv-groups ((pred node) (maximum i64)) node
  (let* ((terms (node "")) (groups (node "")) (guards (node "")))
    (iv-flatten pred "and" terms)
    (let* ((valid
      (fold (i 0 (size terms)) (ok true)
        (let* ((d (iv-classify (at terms i))) (kind (tag d)))
          (cond ((not (found d)) false)
                ((= kind "guard") (push! guards (at d 0)) ok)
                (else
                 (let* ((key (cat kind (iv-text (at d 0)))) (g (lookup groups key)))
                   (if (found g) (set-at! g 2 (iv-bin (if (= kind "in") "min" "max") (at g 2) (at d 1)))
                     (push! groups (add (two key (node kind) (at d 0)) (at d 1))))
                   ok))))))
      (holes (fold (i 0 (size groups)) (n 0) (+ n (if (= (get (at groups i) 0) "out") 1 0)))))
      (if (and valid (> (size groups) 0) (<= (size groups) 6) (<= holes maximum) (<= maximum 2))
          (two "project" groups guards) (missing)))))
(defun iv-class ((x node)) i64
  (cond ((and (= (head x) "*") (or (= (size x) 3) (= (size x) 4))
              (fold (i 1 (size x)) (ok true) (and ok (iv-side? (at x i)))))
         (- (size x) 1))
        ((not (and (iv-arity x "shl" 2) (= (get x 1) "1"))) 0)
        ((iv-scale (at x 2) 3) 3)
        ((iv-scale (at x 2) 2) 2)
        (else 0)))
(defun iv-match ((d node) (maximum i64)) node
  (let* ((ps (at d 2)) (env (node ""))
         (ints (fold (i 0 (size ps)) (ok true)
                (push! env (one (get (at ps i) 0) (node (iv-var i))))
                (and ok (= (get (at ps i) 1) "i64"))))
         (body (if (and ints (> (size ps) 0) (<= (size ps) 12))
                     (iv-expand (at d 4) env true) (missing))))
    (if (and (iv-arity body "fold" 2) (iv-fits body (node "1800")))
      (let* ((dim (iv-class (at body 1))) (step (at body 2)))
        (if (and (> dim 0) (iv-arity step "+" 2) (or (= (get step 1) "acc") (= (get step 2) "acc")))
          (let ((test (at step (if (= (get step 1) "acc") 2 1))))
            (if (and (iv-arity test "if" 3) (= (get test 2) "1") (= (get test 3) "0"))
              (let* ((pred (iv-coordinate (at test 1) dim)) (plan (iv-groups pred maximum)))
                (if (found plan)
                  (add (add (add (add (add plan pred) (iv-num dim)) d) (at body 1)) (at test 1))
                  (missing)))
              (missing))) (missing)))
      (missing))))

; Core interval formula for [0,end). Centers, radii and budgets are fixed
; for the whole column. Both code generation and induction use this tree.
(defun iv-key ((kind str) (i i64)) node (node (cat kind (decimal i))))
(defun iv-both ((a node) (b node)) node (iv-bin "and" a b))
(defun iv-length ((lo node) (hi node)) node
  (iv-bin "max" (iv-num 0) (iv-plus (iv-num 1) (iv-minus hi lo))))
; Inclusive endpoints. Each clipped exclusion carries its own
; nonnegative-budget flag. Computing both arms is safe: centers are
; within 2^20, reaches <= 1023 and the column width <= 512. Before
; clipping, even hi-lo+1 fits in a signed word. After clipping each
; length <= 512 and their pairwise sum is at most 1024.
(defun iv-clip ((lo node) (hi node) (cut node)) node
  (add (two "cut" (iv-bin "max" lo (at cut 0)) (iv-bin "min" hi (at cut 1))) (at cut 2)))
(defun iv-cut-length ((cut node)) node
  (iv-if (at cut 2) (iv-length (at cut 0) (at cut 1)) (iv-num 0)))
(defun iv-removed ((lo node) (hi node) (holes node)) node
  (if (= (size holes) 0) (iv-num 0)
    (let* ((first (iv-clip lo hi (at holes 0))) (b (iv-cut-length first)))
      (if (= (size holes) 1) b
        (let* ((second (iv-clip lo hi (at holes 1))) (c (iv-cut-length second))
               (both (iv-both (at first 2) (at second 2)))
               (common (iv-clip (at first 0) (at first 1) (at holes 1)))
               (overlap (iv-if both (iv-length (at common 0) (at common 1)) (iv-num 0))))
          (require (= (size holes) 2) "E_TRANSLATION: unexpected exclusion count")
          (iv-minus (iv-plus b c) overlap))))))
(defun iv-core ((plan node) (end node)) node
  (let* ((groups (at plan 0))
         (bounds (add (two "" (iv-num 0) (iv-minus end (iv-num 1))) (node "enabled")))
         (holes (node "")))
    (fold (i 0 (size groups)) (n 0)
      (let* ((c (iv-key "center" i)) (r (iv-key "reach" i)) (t (iv-key "limit" i))
             (low (iv-minus c r)) (high (iv-plus c r)) (ok (iv-bin ">=" t (iv-num 0))))
        (if (= (get (at groups i) 0) "out")
          (push! holes (add (two "cut" low high) ok))
          (progn
            (set-at! bounds 0 (iv-bin "max" (at bounds 0) low))
            (set-at! bounds 1 (iv-bin "min" (at bounds 1) high))
            (set-at! bounds 2 (iv-both (at bounds 2) ok)))) 0))
    (let* ((lo (at bounds 0)) (hi (at bounds 1)) (full (iv-length lo hi))
           (removed (iv-removed lo hi holes)))
      (iv-if (at bounds 2) (iv-minus full removed) (iv-num 0)))))
(defun iv-guards ((plan node)) node
  (let ((tests (at plan 1)))
    (fold (i 0 (size tests)) (ok (node "true")) (iv-both ok (at tests i)))))

; SMT reification only sees alpha-renamed leaves and fixed operators.
(defun iv-smt ((x node)) str
  (if (not (group? x))
    (if (and (integer? (tag x)) (< (integer (tag x)) 0))
        (smt1 "-" (decimal (- 0 (integer (tag x))))) (tag x))
    (let* ((op (head x)) (args (node "")))
      (fold (i 1 (size x)) (n 0) (put args (iv-smt (at x i))) 0)
      (smt1 (cond ((= op "min") "mn") ((= op "max") "mx") ((= op "if") "ite") (else op))
            (join args " ")))))
(defun iv-int-defs () str
  "(define-fun mn ((a Int) (b Int)) Int (ite (< a b) a b))
   (define-fun mx ((a Int) (b Int)) Int (ite (> a b) a b))
   (declare-const z Int)
   (declare-const side Int)\n")
(defun iv-proof ((queries node) (label str) (defs str) (pre str) (goal str)) unit
  (let* ((lines (node "")))
    (put lines (cat "; " label))
    (put lines "(reset)\n(set-option :timeout 4000)")
    (put lines defs)
    (put lines (smt1 "assert" pre))
    (put lines "(check-sat)")
    (put lines (smt1 "assert" (smt1 "not" goal)))
    (put lines "(check-sat-using (then simplify solve-eqs (using-params simplify :som true) smt))")
    (put queries (join lines "\n"))))


; Reify the actual source field operations, not just a canonical layout.
; Only the width and fold index may occur in a replaced coordinate subtree.
(defun iv-field-bv ((x node)) str
  (let* ((op (head x)) (s (tag x)))
    (cond ((= s "it") "i") ((= s "u0") "b")
          ((integer? s) (bv (integer s)))
          ((or (iv-math? op) (= op "shl") (= op "shr") (= op "logand"))
           (fold (i 2 (size x)) (value (iv-field-bv (at x 1)))
             (let* ((name (cond ((= op "+") "bvadd") ((= op "*") "bvmul") (else (binary-op op))))
                    (arg-bv (iv-field-bv (at x i))))
               (smt2 name value (if (or (= op "shl") (= op "shr"))
                                   (smt2 "bvand" arg-bv (bv 63)) arg-bv)))))
          (else (error "E_TRANSLATION: unexpected coordinate expression") ""))))
(defun iv-correspond ((old node) (new node) (facts node)) unit
  (if (group? new)
    (progn (require (and (= (head old) (head new)) (= (size old) (size new)))
                    "E_TRANSLATION: expression shape changed")
           (fold (i 1 (size old)) (unused 0)
             (iv-correspond (at old i) (at new i) facts) 0) (progn0))
    (if (group? old)
      (let* ((s (tag new))
             (expected (cond ((= s "side") "side")
                             ((= s "mid") "(bvlshr side one)")
                             ((= s "x") "(bvand (low i) mask)")
                             ((= s "y") "(bvand (bvlshr (low i) b) mask)")
                             ((= s "z") "(high i)")
                             (else (error "E_TRANSLATION: unknown coordinate") ""))))
        (put facts (smt2 "=" (iv-field-bv old) expected)))
      (require (= (tag old) (tag new)) "E_TRANSLATION: leaf changed"))))
(defun iv-fields-proof ((plan node) (qs node) (layout str)) unit
  (let* ((facts (node "")) (range (at plan 5)) (old (at plan 6)))
    (put facts (smt2 "=" (iv-field-bv range) "total"))
    (put facts (smt2 "=" (iv-field-bv (iv-offset (pos (at plan 3)))) "stride"))
    (iv-correspond old (at plan 2) facts)
    (iv-proof qs "source shifts, masks, loop bound and projected stride" layout
        "(and (bvuge b one) (bvule b (_ bv9 64)) (bvult i total))"
        (smt1 "and" (join facts " ")))))

(defun iv-index-proof ((plan node) (qs node)) unit
  (let* ((rank (pos (at plan 3))) (plane-bits (if (= rank 2) "b" "(bvadd b b)"))
         (layout (cat3
          "(set-logic QF_BV)
           (define-sort W () (_ BitVec 64))
           (declare-const b W) (declare-const i W) (declare-const k W) (declare-const j W)
           (define-fun one () W (_ bv1 64))
           (define-fun h () W " plane-bits ")
           (define-fun side () W (bvshl one b))
           (define-fun stride () W (bvshl one h))
           (define-fun total () W (bvshl one (bvadd b h)))
           (define-fun mask () W (bvsub side one))
           (define-fun low ((v W)) W (bvand v (bvsub stride one)))
           (define-fun high ((v W)) W (bvlshr v h))
           (define-fun pack ((p W) (q W)) W (bvor p (bvshl q h)))"))
         (extra (if (= rank 2)
            "(= (bvand (bvlshr i b) mask) (high i))"
            "(= (bvand (bvlshr i b) mask) (bvand (bvlshr (low i) b) mask))")))
    (iv-fields-proof plan qs layout)
    (iv-proof qs "two-sided index bijection, field projection and count bound" layout
      "(and (bvuge b one) (bvule b (_ bv9 64)) (bvult i total) (bvult j stride) (bvult k side))"
      (cat3 "(and (= (pack (low i) (high i)) i) (= (low (pack j k)) j) (= (high (pack j k)) k)
                 (bvult (pack j k) total) (bvult (low i) stride) (bvult (high i) side)
                 (bvule total (_ bv134217728 64)) (= total (bvmul stride side))
                 (= (bvand i mask) (bvand (low i) mask)) " extra ")"))))

(defun iv-proofs ((plan node)) node
  (let* ((groups (at plan 0)) (qs (node "")) (decls (node "")) (geometry (node ""))
         (pred (at plan 2)) (ps (at (at plan 4) 2)))
    (iv-index-proof plan qs)
    (put decls (iv-int-defs))
    (put decls "(declare-const x Int) (declare-const y Int) (declare-const mid Int)")
    (fold (i 0 (size ps)) (n 0)
      (put decls (cat3 "(declare-const " (iv-var i) " Int)")) 0)
    (put geometry (iv-int-defs))
    (put geometry "(declare-const enabled Bool)")
    (let* ((gates (node "")) (raw (node "")) (ranges (node "")))
      (put gates "(> side 0)")
      (put raw (iv-smt (iv-guards plan))) (put ranges "enabled")
      (fold (i 0 (size groups)) (n 0)
        (let* ((g (at groups i)) (inside (= (get g 0) "in"))
               (center (iv-smt (at g 1))) (budget (iv-smt (at g 2)))
               (delta (smt2 "-" "z" center)) (square (smt2 "*" delta delta))
               (c (tag (iv-key "center" i))) (d (tag (iv-key "reach" i))) (t (tag (iv-key "limit" i)))
               (member-test (smt1 "and" (cat4 (smt2 ">=" t "0") " "
                        (smt2 "<=" (smt2 "-" c d) "z") (cat " " (smt2 "<=" "z" (smt2 "+" c d)))))))
          (put raw (smt2 (if inside "<=" ">") square budget))
          (put ranges (if inside member-test (smt1 "not" member-test)))
          (put geometry (cat3 "(declare-const " c " Int)"))
          (put geometry (cat3 "(declare-const " d " Int)"))
          (put geometry (cat3 "(declare-const " t " Int)"))
          (put gates (smt2 ">=" d "0")) 0))
      (iv-proof qs "original normalized predicate equals the discovered grouped constraints"
        (join decls "\n") "true" (smt2 "=" (iv-smt pred) (smt1 "and" (join raw " "))))
      (iv-proof qs "ten-step integer square root invariant"
        "(declare-const x Int) (declare-const r Int) (declare-const bit Int)
         (define-fun trial () Int (+ r bit))
         (define-fun next () Int (ite (<= (* trial trial) x) trial r))"
        "(and (<= 0 x) (< x 1048576) (<= 0 r) (<= r 1023) (<= 1 bit) (<= bit 512)
              (<= (* r r) x) (< x (* (+ r (* 2 bit)) (+ r (* 2 bit)))))"
        "(and (<= (* next next) x) (< x (* (+ next bit) (+ next bit))) (<= next 1023) (< (* trial trial) 2147483648))")
      ; Radicands are exactly representable. Distinct integral squares
      ; differ by at least one. Require correctly rounded binary32 sqrt.
      (iv-proof qs "rounding cannot change the integral part of the CPU root"
        "(set-logic QF_NRA)
         (declare-const floor Real) (declare-const exact Real) (declare-const fp Real)
         (define-fun sq ((v Real)) Real (* v v))"
        "(and (<= 0 floor) (<= floor 1023) (<= floor exact) (< exact (+ floor 1))
              (<= (+ (sq exact) 1) (sq (+ floor 1)))
              (or (and (= exact floor) (= fp exact)) (<= (+ (sq floor) 1) (sq exact)))
              (<= (- exact (/ 1 8192)) fp) (<= fp (+ exact (/ 1 8192))))"
        "(and (<= floor fp) (< fp (+ 1 floor)))")
      (iv-proof qs "squared distance is exactly the inclusive integer interval"
        "(declare-const k Int) (declare-const d Int) (declare-const z Int) (declare-const c Int)"
        "(and (>= d 0) (<= (* d d) (ite (< k 0) 0 k)) (< (ite (< k 0) 0 k) (* (+ d 1) (+ d 1))))"
        "(= (<= (* (- z c) (- z c)) k) (and (>= k 0) (<= (- c d) z) (<= z (+ c d))))")
      (let* ((defs (join geometry "\n")) (domain (smt1 "and" (join gates " ")))
             (prefix (iv-smt (iv-core plan (node "z"))))
             (next (iv-smt (iv-core plan (iv-plus (node "z") (iv-num 1))))))
        (iv-proof qs "prefix base" defs domain (smt2 "=" (iv-smt (iv-core plan (iv-num 0))) "0"))
        (iv-proof qs "each prefix step contributes the original membership bit" defs
          (smt2 "and" domain "(and (<= 0 z) (< z side))")
          (smt2 "=" (smt2 "-" next prefix) (smt3 "ite" (smt1 "and" (join ranges " ")) "1" "0")))
        (iv-proof qs "actual final column expression is bounded by side" defs domain
          (let ((v (iv-smt (iv-core plan (node "side")))))
            (smt2 "and" (smt2 "<=" "0" v) (smt2 "<=" v "side")))))
      qs)))


; Share repeated subexpressions. Only total scalar expressions reach this
; point. Each named operation has the same operands on both backends.
(defun iv-emit ((bindings node) (table node) (x node) (gpu bool)) node
  (if (not (group? x)) x
    (let* ((key (iv-text x)) (old (lookup table key)))
      (if (found old) (at old 0)
        (let* ((op (head x)) (rhs (one "(" (node op))))
          (fold (i 1 (size x)) (n 0)
            (push! rhs (iv-emit bindings table (at x i) gpu)) 0)
          (let* ((name (cat "temp" (decimal (size table))))
                 (expr (cond
                   ((and (not gpu) (= op "isqrt")) (two "(" (node "root20") (at rhs 1)))
                   ((and (not gpu) (or (= op "min") (= op "max")))
                    (iv-if (iv-bin (if (= op "min") "<" ">") (at rhs 1) (at rhs 2))
                           (at rhs 1) (at rhs 2)))
                   (else rhs))))
            (push! bindings (iv-binding name expr))
            (push! table (one key (node name)))
            (node name)))))))
(defun iv-offset ((rank i64)) node
  (iv-bin "shl" (iv-num 1) (iv-bin "*" (iv-num (- rank 1)) (node "u0"))))
(defun iv-step ((plan node) (gpu bool)) node
  (let* ((groups (at plan 0)) (bs (node "(")) (table (node "")) (rank (pos (at plan 3)))
         (gid (node "gid")) (side (node "side")) (bits (node "u0")))
    (push! bs (iv-binding "side" (iv-bin "shl" (iv-num 1) bits)))
    (push! bs (iv-binding "mid" (iv-bin "shr" side (iv-num 1))))
    (push! bs (iv-binding "mask" (iv-minus side (iv-num 1))))
    (push! bs (iv-binding "x" (iv-bin "logand" gid (node "mask"))))
    (if (= rank 3)
      (push! bs (iv-binding "y" (iv-bin "logand" (iv-bin "shr" gid bits) (node "mask"))))
      (progn0))
    (push! bs (iv-binding "enabled" (iv-emit bs table (iv-guards plan) gpu)))
    (fold (i 0 (size groups)) (n 0)
      (let* ((g (at groups i)) (t (iv-key "limit" i)) (d (iv-key "reach" i)) (c (iv-key "center" i)))
        (push! bs (two "(" c (iv-emit bs table (at g 1) gpu)))
        (push! bs (two "(" t (iv-emit bs table (at g 2) gpu)))
        (push! bs (two "(" d (iv-emit bs table (two "(" (node "isqrt") (iv-bin "max" (iv-num 0) t)) gpu))) 0))
    (let* ((answer (iv-emit bs table (iv-core plan side) gpu)))
      ; Obligation nine proves the *unclamped* column is in [0,side].
      ; Expose that identity in the two-hole Metal expression so the
      ; independent bit-vector checker need not rediscover inclusion-
      ; exclusion through all the unrelated nonlinear definitions.
      (let ((output (cond ((not gpu) (iv-plus (node "total") answer))
                          ((= (iv-holes plan) 2) (iv-bin "max" (iv-num 0) (iv-bin "min" side answer)))
                          (else answer))))
        (iv-bin "let*" bs output)))))
(defun iv-minimum ((i i64)) i64 (if (= i 0) 1 -256))
(defun iv-maximum ((i i64)) i64 (if (= i 0) 9 256))
(defun iv-kernel ((plan node)) node
  (let* ((params (at (at plan 4) 2)) (ps (node "(")) (rank (pos (at plan 3)))
         (kernel (two "(" (node "defkernel") (node "projected"))))
    (fold (i 0 (size params)) (n 0)
      (push! ps (add (two "(" (node (iv-var i)) (node "i32")) (iv-num (iv-minimum i))))
      (push! (at ps i) (iv-num (iv-maximum i))) 0)
    (push! kernel (share ps))
    (push! kernel (two "(" (node "sum") (node "i32")))
    (push! kernel (two "(" (node "grid") (iv-offset rank)))
    (push! kernel (two "(" (node "ensures")
      (iv-both (iv-bin ">=" (node "result") (iv-num 0))
               (iv-bin "<=" (node "result") (iv-bin "shl" (iv-num 1) (node "u0"))))))
    (push! kernel (iv-checked-step plan (iv-step plan true) true))
    (iv-check-grid plan (at (at kernel 4) 1))
    (iv-check-domain ps)
    kernel))
(defun iv-version ((plan node)) node
  (let* ((d (at plan 4)) (ps (at d 2)) (renames (node "(")) (test (one "(" (node "and")))
         (range (two "(" (node "gid") (iv-num 0))) (out (copy d)))
    (fold (i 0 (size ps)) (n 0)
      (let ((key (at (at ps i) 0)))
        (push! renames (iv-binding (iv-var i) key))
        (push! test (iv-bin ">=" key (iv-num (iv-minimum i))))
        (push! test (iv-bin "<=" key (iv-num (iv-maximum i)))) 0))
    (push! range (iv-offset (pos (at plan 3))))
    (let* ((counted (add (iv-bin "fold" range (iv-binding "total" (iv-num 0))) (iv-checked-step plan (iv-step plan false) false))))
      (set-at! out 4 (iv-if test (iv-bin "let" renames counted) (at d 4)))
      (iv-check-version plan out) out)))
(defun iv-candidate ((forms node) (export bool) (maximum i64)) node
  ; One entry and, optionally, its exact script argument adapter. Do not
  ; silently erase other top-level effects when exporting a Metal module.
  (if (and (> (size forms) 0) (<= (size forms) 2)
           (iv-arity (at forms 0) "defun" 4) (= (get (at forms 0) 3) "i64"))
    (let* ((d (at forms 0)) (ps (at d 2))
           (adapter (if (= (size forms) 1) true
             (let ((script (at forms 1)))
               (and (iv-arity script "print" 1) (iv-arity (at script 1) (get d 1) (size ps))
                    (fold (i 0 (size ps)) (ok true)
                      (let ((a (at (at script 1) (+ 1 i))))
                        (and ok (iv-arity a "arg-int" 1) (= (get a 1) (decimal i))))))))))
      (if (or adapter
              (and (not export) (iv-arity (at forms 1) "print" 1)
                   (iv-arity (at (at forms 1) 1) (get d 1) (size ps))
                   (fold (i 1 (+ 1 (size ps))) (ok true)
                     (and ok (integer? (get (at (at forms 1) 1) i))))))
        (iv-match d maximum) (missing)))
    (missing)))
(defun iv-queries ((plan node)) str (cat (join (iv-proofs plan) "\n") "\n"))

; Partial projection of a causal integer window. The source step is
; retained verbatim: the range proof need only establish that all the
; omitted iterations leave the carry alone. No call or load is moved.
(defun win-input ((env node) (v node)) bool
  (and (not (group? v)) (or (integer? (tag v)) (found (lookup env (tag v))))))
(defun win-total ((env node) (x node)) bool
  (let ((op (head x)))
    (if (not (group? x)) (or (win-input env x) (= (tag x) "true") (= (tag x) "false"))
      (and (or (iv-math? op) (iv-compare? op) (= op "=") (= op "/=")
               (= op "and") (= op "or") (= op "not") (= op "if")
               (= op "shl") (= op "shr") (= op "logand") (= op "logxor") (= op "logior"))
           (fold (i 1 (size x)) (ok true) (and ok (win-total env (at x i))))))))
(defun win-limit ((predicate node) (idx str)) node
  (cond ((and (iv-arity predicate "<=" 2) (= (get predicate 1) idx)) (at predicate 2))
        ((and (iv-arity predicate ">=" 2) (= (get predicate 2) idx)) (at predicate 1))
        (else (missing))))
(defun win-width ((predicate node) (idx str) (row node)) node
  (let* ((lt (iv-arity predicate "<" 2))
         (diff (if (= (size predicate) 3) (at predicate (if lt 1 2)) (missing))))
    (if (and (or lt (iv-arity predicate ">" 2)) (iv-arity diff "-" 2)
             (= (get diff 1) (tag row)) (= (get diff 2) idx))
      (at predicate (if lt 2 1)) (missing))))
(defun win-match ((env node) (x node)) node
  (let* ((range (at x 1)) (seed (at x 2)) (body (at x 3))
         (idx (head range)) (carry (head seed)) (yes (if (iv-arity body "if" 3) (at body 2) (missing)))
         (in (add (add (copy env) (node idx)) (node carry))))
    (if (and (iv-arity x "fold" 3) (= (get range 1) "0") (win-input env (at range 2))
             (win-input env (at seed 1)) (iv-arity body "if" 3) (= (get body 3) carry)
             (iv-arity yes "+" 2) (or (= (get yes 1) carry) (= (get yes 2) carry))
             (iv-fits body (node "512")) (win-total in body))
      (let ((terms (node "")) (pair (missing)))
        (iv-flatten (at body 1) "and" terms)
        (each terms (lambda ((test node)) unit
          (let ((row (win-limit test idx)))
            (when (and (not (found pair)) (win-input env row) (/= (tag row) idx) (/= (tag row) carry))
              (each terms (lambda ((other node)) unit
                (let ((w (win-width other idx row)))
                  (when (and (not (found pair)) (win-input env w) (/= (tag w) idx) (/= (tag w) carry))
                    (set-tag! pair "window")
                    (push! pair (share x)) (push! pair (share row)) (push! pair (share w))))))))))
        pair)
      (missing))))

; Walk only typed i64 functions and single-expression integer fold
; bodies. An outer fold introduces its own index and immutable current
; carry. Their names cannot stand for an inner induction variable.
(defun win-discover ((out node) (env node) (x node)) unit
  (when (iv-arity x "fold" 3)
    (let ((plan (win-match env x)))
      (if (found plan) (push! out plan)
        (when (and (win-input env (at (at x 2) 1)) (win-input env (at (at x 1) 1))
                   (win-input env (at (at x 1) 2)))
          (let ((inner (copy env)))
            (put inner (head (at x 1))) (put inner (head (at x 2)))
            (win-discover out inner (at x 3))))))))
(defun win-plans ((forms node)) node
  (let ((out (node "windows")))
    (each forms (lambda ((d node)) unit
      (when (and (iv-arity d "defun" 4) (= (get d 3) "i64"))
        (let* ((env (node "")) (ps (at d 2))
               (ints (fold (i 0 (size ps)) (ok true)
                       (put env (head (at ps i))) (and ok (= (get (at ps i) 1) "i64")))))
          (when ints (win-discover out env (at d 4)))))))
    (if (> (size out) 0) out (missing))))
(defun win-plan ((plans node) (x node)) node
  (fold (i 0 (size plans)) (found-plan (missing))
    (if (same-node? x (at (at plans i) 0)) (at plans i) found-plan)))

; Universal, shared by every checked occurrence in the module. Use an
; arbitrary residual Boolean, including the case of a reused document ID.
(defun win-queries () str
  (let* ((qs (node ""))
         (defs "(set-logic QF_BV)
(define-sort W () (_ BitVec 64))
(declare-const n W) (declare-const i W) (declare-const j W) (declare-const w W)
(declare-const residual Bool)
(define-fun zero () W (_ bv0 64))
(define-fun one () W (_ bv1 64))
(define-fun back () W (bvsub w one))
(define-fun lo () W (ite (bvslt i back) zero (bvsub i back)))
(define-fun hi () W (bvadd i one))
(define-fun inside () Bool (and (bvsle lo j) (bvslt j hi)))
(define-fun keep () Bool (and (bvsle j i) (bvslt (bvsub i j) w) residual))")
         (guard "(and (bvsge i zero) (bvslt i n) (bvsgt w zero))")
         (domain (cat3 "(and " guard " (bvsge j zero) (bvslt j n))")))
    (iv-proof qs "signed bounds and exact upper successor" defs guard
      "(and (bvsge lo zero) (bvsle lo i) (bvsgt hi i) (bvsle hi n)
            (= ((_ sign_extend 1) hi) (bvadd ((_ sign_extend 1) i) (_ bv1 65))))")
    (iv-proof qs "exact distance, width decrement and lower endpoint" defs domain
      "(and (= ((_ sign_extend 1) (bvsub i j)) (bvsub ((_ sign_extend 1) i) ((_ sign_extend 1) j)))
            (= ((_ sign_extend 1) back) (bvsub ((_ sign_extend 1) w) (_ bv1 65)))
            (= ((_ sign_extend 1) (bvsub i back)) (bvsub ((_ sign_extend 1) i) ((_ sign_extend 1) back))))")
    (iv-proof qs "every accepted source index lies in the window" defs domain "(=> keep inside)")
    (iv-proof qs "membership throughout the window keeps the residual" defs domain
      "(= keep (and inside residual))")
    (cat (join qs "\n") "\n")))

; Independent source-to-role check. Only descend through conjuncts.
; In particular a match inside an OR is not sufficient.
(defun win-conjunct ((test node) (a node) (b node)) bool
  (if (= (head test) "and")
    (fold (k 1 (size test)) (ok false) (or ok (win-conjunct (at test k) a b)))
    (or (iv-same test a) (iv-same test b))))
(defun win-validate ((plan node) (out node)) unit
  (let* ((x (at plan 0)) (row (at plan 1)) (w (at plan 2)) (r (at x 1)) (j (at r 0))
         (n (at r 2)) (a (at (at x 2) 0)) (step (at x 3)) (test (at step 1))
         (d (iv-bin "-" row j)) (zero (iv-num 0)) (one0 (iv-num 1))
         (back (iv-bin "-" w one0)) (guard (at out 1)) (fast (at out 2)) (range (at fast 1))
         (err "E_TRANSLATION: residual window changed"))
    (require (and (iv-arity x "fold" 3) (= (get r 1) "0") (iv-arity step "if" 3)
                  (= (get step 3) (tag a)) (/= (tag row) (tag a)) (/= (tag row) (tag j))
                  (/= (tag w) (tag a)) (/= (tag w) (tag j))
                  (win-conjunct test (iv-bin "<=" j row) (iv-bin ">=" row j))
                  (win-conjunct test (iv-bin "<" d w) (iv-bin ">" w d))) err)
    (require (and (iv-arity out "if" 3) (same-node? (at out 3) x)
                  (iv-arity guard "and" 3) (iv-same (at guard 1) (iv-bin ">=" row zero))
                  (iv-same (at guard 2) (iv-bin "<" row n)) (iv-same (at guard 3) (iv-bin ">" w zero))
                  (iv-arity fast "fold" 3) (= (size range) 3) (same-node? (at range 0) j)
                  (iv-same (at range 1) (iv-if (iv-bin "<" row back) zero (iv-bin "-" row back)))
                  (iv-same (at range 2) (iv-bin "+" row one0))
                  (same-node? (at fast 2) (at x 2)) (same-node? (at fast 3) step)) err)))
(defun win-version ((plan node)) node
  (let* ((x (at plan 0)) (i (at plan 1)) (w (at plan 2)) (r (at x 1))
         (guard (add (iv-both (iv-bin ">=" i (iv-num 0)) (iv-bin "<" i (at r 2)))
                     (iv-bin ">" w (iv-num 0))))
         (back (iv-minus w (iv-num 1)))
         (lo (iv-if (iv-bin "<" i back) (iv-num 0) (iv-bin "-" i back)))
         (narrow (add (two "(" (at r 0) lo) (iv-bin "+" i (iv-num 1))))
         (fast (copy x)))
    (set-at! fast 1 narrow)
    (let ((out (iv-if guard fast x))) (win-validate plan out) out)))
(defun win-replace ((plans node) (x node) (changed node)) node
  (let ((plan (win-plan plans x)))
    (cond ((found plan) (tick changed) (win-version plan))
          ((iv-arity x "fold" 3)
           (let ((out (copy x))) (set-at! out 3 (win-replace plans (at x 3) changed)) out))
          (else x))))
(defun win-lower ((forms node) (op str) (opts node) (plans node)) str
  (let ((out (copy forms)) (changed (iv-num 0)))
    (fold (i 0 (size forms)) (k 0)
      (let ((d (at forms i)))
        (when (iv-arity d "defun" 4)
          (let ((copy-d (copy d)))
            (set-at! copy-d 4 (win-replace plans (at d 4) changed))
            (set-at! out i copy-d))) 0))
    (require (= (pos changed) (size plans)) "E_TRANSLATION: window plan not tied to its source")
    (let* ((text (repl-source out)) (code (compile-file text out op (copy opts))))
      (if (= op "optimize") text code))))
; Per-request optimizer policy. The tag is a fresh report pathname.
; Never extend compiler-options: its eighth slot conveys authority to
; lower one particular checked loop to narrow arithmetic.
(defun opt-policy () node
  (add (add (add (two "" (node "") (node "")) (node "")) (node "")) (node "pending")))
(defun opt-series ((rule str)) bool
  (or (= rule "series.affine") (= rule "series.quadratic") (= rule "series.cubic")))
(defun opt-known ((rule str)) bool
  (or (= rule "interval.two-exclusions") (= rule "window.residual")
      (= rule "interval.axis-cache") (= rule "bytes.table") (opt-series rule)))
(defun opt-enabled ((policy node) (rule str)) bool
  (found (lookup (at policy 0) rule)))
(defun opt-select ((policy node) (flag str) (value str)) unit
  (let* ((i (if (= flag "--opt-in") 0 1)) (list0 (at policy i)))
    (require (not (found (lookup (at policy (- 1 i)) value))) "E_USAGE: conflicting rule selection")
    (unless (found (lookup list0 value)) (put list0 value))))
(defun opt-choice ((policy node) (flag str) (value str)) unit
  (require (and (/= value "") (not (begins value "-")) (not (repl-contains value "\n"))
                (not (repl-contains value "\r"))) "E_USAGE: invalid optimizer option value")
  (if (= flag "--opt-report")
    (progn (require (not (found policy)) "E_USAGE: duplicate --opt-report") (set-tag! policy value))
    (progn
      (require (opt-known value) (cat "E_USAGE: unknown optimization rule " value))
      (opt-select policy flag value))))
(defun opt-parent ((path str)) str
  (let* ((start (fold (i 0 (bytes path)) (n 0) (if (= (peek path i) 47) (+ i 1) n)))
         (parent (console "realpath" (if (= start 0) "." (slice path 0 start)))))
    (require (and (< start (bytes path)) (/= parent "") (= (console "file-kind" parent) "directory"))
             "E_USAGE: expected an existing output directory")
    (lower (cat3 parent "/" (slice path start (bytes path))))))
(defun opt-check ((policy node) (op str) (src str) (out str) (foreign bool) (mode str) (shared bool)) unit
  (when (or (found policy) (> (size (at policy 0)) 0) (> (size (at policy 1)) 0))
    (require (and (not foreign) (not (mlx-command?))
                  (or (= op "build") (= op "run") (= op "emit-c") (= op "optimize")
                      (= op "emit-proof") (= op "emit-kernel") (= op "emit-metal") (= op "emit-metal-host")))
             "E_USAGE: optimizer options require a Lispect compilation or export")
    (when (> (size (at policy 0)) 0)
      (require (and (not shared) (/= mode "arm64"))
               "E_USAGE: incompatible optimization mode")
      (each (at policy 0) (lambda ((rule node)) unit
        (if (or (opt-series (tag rule)) (= (tag rule) "bytes.table"))
          (require (or (= mode "arm64-opt") (= mode "arm64-no-interval")
                       (and (= op "emit-proof") (= (tag rule) "series.quadratic")))
                   "E_USAGE: series selection requires optimized ARM64")
          (require (and (/= mode "off") (/= mode "arm64-no-interval"))
                   "E_USAGE: interval optimization is disabled"))))
      (when (opt-enabled policy "interval.axis-cache")
        (require (= mode "arm64-opt") "E_USAGE: interval.axis-cache requires optimized ARM64"))
      (when (opt-enabled policy "window.residual")
        (require (not (or (= op "emit-kernel") (begins op "emit-metal")))
                 "E_USAGE: window.residual requires a CPU target")))
    (when (found policy)
      (let ((path (tag policy)))
        (require (and (<= (bytes path) 4095) (/= path src) (= (console "file-kind" path) ""))
                 "E_USAGE: --opt-report requires a new file, distinct from the source")
        (let ((dest (opt-parent path)))
          (require (or (/= op "build") (and (/= out "") (/= dest (opt-parent out))))
                   "E_USAGE: report and build destinations must differ"))))))
(defun opt-target ((op str) (opts node)) str
  (cond ((begins (get opts 6) "arm64") "lispect/arm64")
        ((or (= op "emit-metal") (= op "emit-metal-host") (= op "emit-kernel")) "lispect/metal")
        ((= op "emit-proof") "lispect/smt")
        ((= op "optimize") "lispect/source")
        (else "lispect/c")))
(defun opt-find-folds ((x node) (prefix str) (out node) (counter node)) unit
  (when (and (group? x) (/= (head x) "quote"))
    (when (and (= (head x) "fold") (>= (size x) 4))
      (push! out (one (cat3 prefix "/fold-" (tag counter)) x)) (tick counter))
    (each x (lambda ((term node)) unit (opt-find-folds term prefix out counter)))))
(defun opt-regions ((forms node)) node
  (let ((out (node "")) (index (iv-num 0)) (script (iv-num 0)))
    (each forms (lambda ((form node)) unit
      (if (= (head form) "defun")
        (progn
          (opt-find-folds (at form 4) (cat "function-" (tag index)) out (iv-num 0))
          (tick index))
        (opt-find-folds form "script" out script))))
    (when (= (size out) 0) (put out "module"))
    out))
(defun opt-write ((policy node)) unit
  (let ((rows (at policy 2)))
    (require (> (size rows) 0) "E_TRANSLATION: empty optimization report")
    (let ((json (cat3 "{\"schema\":1,\"regions\":[" (join rows ",") "]}\n")))
      (require (= (console "write-text-new" (cat3 (tag policy) "\n" json)) (decimal (bytes json)))
               "E_BUILD: cannot publish optimization report"))))

; Each successful pair establishes that the premises are satisfiable
; and the negated property is not. An exact byte comparison, including
; the last newline, is the only authorization. Prefix counts are for
; diagnostics and cannot grant permission.
(defun iv-authorized ((answers str)) bool
  (= answers (fold (i 0 9) (s "") (cat s "sat\nunsat\n"))))
(defun opt-passed ((answers str) (required i64)) i64
  (fold (i 0 required) (n 0)
    (if (and (= i n) (>= (bytes answers) (* 10 (+ 1 i)))
             (= (slice answers (* 10 i) (* 10 (+ 1 i))) "sat\nunsat\n")) (+ n 1) n)))
(defun iv-refusal ((answers str) (n i64)) str
  (let* ((offset (* n 10)) (rest (slice answers offset (bytes answers))))
    (cond ((begins rest "sat\nsat\n") "counterexample")
          ((begins rest "unsat\n") "inconsistent_premise")
          ((repl-contains rest "unknown") "solver_unknown")
          (else "invalid_solver_response"))))
(defun iv-holes ((plan node)) i64
  (if (/= (tag plan) "project") 0
    (fold (i 0 (size (at plan 0))) (n 0) (+ n (if (= (get (at (at plan 0) i) 0) "out") 1 0)))))
(defun iv-decision ((forms node) (op str) (opts node) (policy node) (arm bool) (strict bool) (export bool)) node
  (let* ((mode (get opts 6))
         (active (or strict (and (/= mode "off") (/= mode "arm64-no-interval") (/= mode "arm64")
                           (or (= op "build") (= op "run") (= op "emit-c")))))
         ; A report may identify a disabled form without authorizing
         ; it. The gate below precedes proof generation and lowering.
         (maximum (if (or (found policy) (opt-enabled policy "interval.two-exclusions")) 2 1))
         (project (cond ((not active) (missing))
                     ((not arm) (iv-candidate forms export maximum))
                     ((and (> (size forms) 0) (<= (size forms) 2)
                           (or (= (size forms) 1) (not (repl-definition? (at forms 1)))))
                      (iv-candidate (one "(" (at forms 0)) false maximum))
                     (else (missing))))
         (plan (if (and active (not export) (not (found project))
                        (or (found policy) (opt-enabled policy "window.residual")))
                    (win-plans forms) project))
         (window (= (tag plan) "windows"))
         (rule (if window "window.residual" "interval.two-exclusions"))
         (why (cond ((= mode "arm64") "reference") ((not active) "disabled")
                    ((not (found plan)) "unsupported")
                    ((and (or window (= (iv-holes plan) 2)) (not (opt-enabled policy rule)))
                     (if (found (lookup (at policy 1) rule)) "disabled" "opt_in_required"))
                    ((= op "emit-proof") "proof_requested") (else "check")))
         (queries (if (or (= why "check") (= why "proof_requested"))
                      (if window (win-queries) (iv-queries plan)) ""))
         (answers (if (= why "check") (probe-z3 queries) ""))
         (passed (opt-passed answers (if window 4 9)))
         (reason (if (/= why "check") why
                   (if (if window (= answers (fold (i 0 4) (s "") (cat s "sat\nunsat\n")))
                                  (iv-authorized answers))
                     "proved" (iv-refusal answers passed)))))
    (add (two reason plan (iv-num passed)) (node queries))))
(defun opt-status ((why str)) str
  (cond ((= why "proved") "pass")
        ((or (= why "counterexample") (= why "inconsistent_premise")) "fail")
        ((or (= why "solver_unknown") (= why "invalid_solver_response")) "unknown")
        (else "not_run")))
(defun opt-record ((policy node) (region str) (path str) (rule str) (why str)
                    (matched bool) (passed i64) (strict bool) (axis str)) unit
  (let* ((cached (= axis "cached")) (projected (= why "proved"))
         (ok (and projected (or (= axis "") cached)))
         (proof (= why "proof_requested")) (window (= rule "window.residual"))
         (status (opt-status why)) (decision (cond (ok "accepted") (proof "export")
                          (strict "rejected") (else "fallback")))
         (choice (cond (cached "axis-cache") (projected (if window "window" "interval"))
                       (proof "proof") (strict "none") (else "original")))
         (json (node "")))
    (put json (cat3 "{\"rule\":" (va-quote (if (= axis "") rule "interval.axis-cache")) ",\"rule_version\":1"))
    (when (/= axis "")
      (put json (cat ",\"base_rule\":" (va-quote rule)))
      (when cached (put json ",\"axis\":\"x\",\"table_bytes\":2048,\"minimum_side\":4")))
    (put json (cat4 ",\"path\":" (va-quote path) ",\"region\":" (va-quote region)))
    (put json (cat4 ",\"decision\":" (va-quote decision) ",\"reason\":"
                    (va-quote (if (or cached (= axis "")) why axis))))
    (put json (cat4 ",\"matched\":" (va-bool (and matched (or cached (= axis "")))) ",\"authorized\":" (va-bool ok)))
    (put json (cat4 ",\"emitted\":" (va-bool ok) ",\"selected\":" (va-quote choice)))
    (put json ",\"executed\":\"unknown\",\"numerics\":\"bitexact\",\"arithmetic\":\"i64-wrap\"")
    (when matched (put json ",\"domain\":\"signed-half-open\",\"step\":1,\"order\":\"ascending\""))
    (put json (if window ",\"guard\":{\"row\":\"0<=i<n\",\"width\":\"w>0\",\"residual\":\"original\"}"
                        ",\"guard\":{\"bits\":[1,9],\"parameters\":[-256,256]}"))
    (put json (cat4 ",\"obligations\":{\"expected\":" (if window "4" "9") ",\"passed\":" (cat (decimal passed) "}")))
    (put json (cat3 ",\"checks\":[{\"scope\":\"source_to_plan\",\"method\":\"structural\",\"status\":"
                    (va-quote (if matched "pass" "not_run")) "}"))
    (put json (cat3 ",{\"scope\":\"application\",\"method\":\"smt\",\"status\":" (va-quote status) "}"))
    (put json (cat3 ",{\"scope\":\"lowering\",\"method\":\"structural\",\"status\":"
                    (va-quote (if ok "pass" "not_run")) "}"))
    (put json ",{\"scope\":\"machine_code\",\"method\":\"tested\",\"status\":\"not_run\",\"reason\":\"compile_only\"}]")
    (put json (cat3 ",\"trusted\":[\"source-recognizer\",\"range-analysis\",\"z3\","
               (va-quote (cond ((= path "lispect/arm64") "arm64-emitter")
                               ((= path "lispect/metal") "metal-emitter")
                               (window "window-lowering") (else "interval-lowering"))) "]}"))
    (put (at policy 2) (join json ""))))
(defun iv-observe ((forms node) (op str) (opts node) (policy node) (decision node) (strict bool)) unit
  (when (found policy)
    (let* ((plan (at decision 0)) (path (opt-target op opts)) (window (= (tag plan) "windows"))
           (rule (cond ((or window (and (not (found plan)) (opt-enabled policy "window.residual")))
                        "window.residual")
                       ((or (= (iv-holes plan) 2)
                            (and (not (found plan)) (opt-enabled policy "interval.two-exclusions")))
                        "interval.two-exclusions")
                       (else "interval.projection"))))
      (each (opt-regions forms) (lambda ((region node)) unit
        (let* ((first (if window (found (win-plan plan (at region 0)))
                           (or (not (found plan)) (= (tag region) "function-0/fold-0"))))
               (series (if (and (not (and first (found plan))) (> (size region) 0))
                         (ag-find policy (at (at region 0) 3)) (missing))))
          (if (found series)
            (if (= (tag series) "bytes.table")
              (bp-report policy (tag region) path series)
              (ag-report policy (tag region) path series))
            (opt-record policy (tag region) path rule (if first (tag decision) "unsupported")
                        (and first (found plan)) (if first (pos (at decision 1)) 0) strict
                        (if (and first (> (size decision) 3)) (get decision 3) ""))))))
      (opt-write policy))))
(defun iv-dispatch ((src str) (forms node) (op str) (opts node) (policy node)) str
  (if (and (= op "emit-proof") (opt-enabled policy "series.quadratic"))
    (ag-export src forms opts policy)
    (iv-source src forms op opts policy)))
(defun iv-source ((src str) (forms node) (op str) (opts node) (policy node)) str
  (let* ((ordinary (compile-file src forms op opts))
         (export (or (= op "emit-metal") (= op "emit-metal-host") (= op "emit-kernel")))
         (strict (or export (= op "emit-proof") (= op "optimize")))
         (decision (iv-decision forms op opts policy false strict export)) (plan (at decision 0))
         (code (cond
           ((= (tag decision) "proof_requested") (get decision 2))
           ((/= (tag decision) "proved") ordinary)
           ((= (tag plan) "windows") (win-lower forms op opts plan))
           (export
            (let* ((kernel (iv-kernel plan)) (text (gpu-compile (one "(" kernel) op opts)))
              (if (= op "emit-kernel") (iv-text kernel) text)))
           (else
            (let* ((optimized (copy-env forms)))
              (set-at! optimized 0 (iv-version plan))
              (let* ((text (join-forms optimized)) (lower-opts (copy-env opts))
                     (cleared (set-at! lower-opts 1 (node "no")))
                     (version (at (at optimized 0) 4)) (fast-fold (at (at version 2) 2))
                     (authorized (push! lower-opts (at fast-fold 3)))
                     (text-code (compile-file text optimized op lower-opts)))
                (if (= op "optimize") text text-code)))))))
    (iv-observe forms op opts policy decision strict)
    (when (and strict (/= (tag decision) "proved") (/= (tag decision) "proof_requested"))
      (if (= (opt-status (tag decision)) "not_run")
        (error "E_UNSUPPORTED: no eligible pure interval reduction")
        (error "E_PROOF: interval rewrite not established")))
    code))
(defun join-forms ((forms node)) str
  (let ((lines (node "")))
    (each forms (lambda ((f node)) unit (put lines (iv-text f)))) (join lines "\n")))


; Check the target's actual let* bindings against the proved column IR.
; Reconstitute expression trees by substitution. Only recognize a CPU
; min/max select when the comparison and both arms use the same operands.
(defun iv-recover ((x node) (table node)) node
  (if (not (group? x))
    (let ((b (lookup table (tag x)))) (if (found b) (at b 0) x))
    (let* ((op (head x)) (args (one "(" (node (if (= op "root20") "isqrt" op)))))
      (fold (i 1 (size x)) (n 0) (push! args (iv-recover (at x i) table)) 0)
      (if (and (= op "if") (or (= (head (at args 1)) "<") (= (head (at args 1)) ">"))
               (iv-same (at (at args 1) 1) (at args 2)) (iv-same (at (at args 1) 2) (at args 3)))
        (iv-bin (if (= (head (at args 1)) "<") "min" "max") (at args 2) (at args 3))
        args))))
(defun iv-checked-step ((plan node) (step node) (gpu bool)) node
  (let* ((bs (at step 1)) (temps (node "")) (values (node "")) (groups (at plan 0))
         (rank (pos (at plan 3))) (check "E_TRANSLATION: interval specialization mismatch"))
    (fold (i 0 (size bs)) (n 0)
      (let* ((key (get (at bs i) 0)) (val (iv-recover (at (at bs i) 1) temps)))
        (if (begins key "temp") (push! temps (one key val)) (push! values (one key val))) 0))
    (require (= (iv-text (at (lookup values "side") 0)) "(shl 1 u0)") check)
    (require (= (iv-text (at (lookup values "mid") 0)) "(shr side 1)") check)
    (require (= (iv-text (at (lookup values "mask") 0)) "(- side 1)") check)
    (require (= (iv-text (at (lookup values "x") 0)) "(logand gid mask)") check)
    (if (= rank 3)
      (require (= (iv-text (at (lookup values "y") 0)) "(logand (shr gid u0) mask)") check)
      (progn0))
    (require (iv-same (at (lookup values "enabled") 0) (iv-guards plan)) check)
    (fold (i 0 (size groups)) (n 0)
      (let* ((g (at groups i)) (c (tag (iv-key "center" i))) (t (iv-key "limit" i))
             (r (tag (iv-key "reach" i))))
        (require (iv-same (at (lookup values c) 0) (at g 1)) check)
        (require (iv-same (at (lookup values (tag t)) 0) (at g 2)) check)
        (require (= (iv-text (at (lookup values r) 0))
                    (cat3 "(isqrt (max 0 " (tag t) "))")) check) 0))
    (let* ((core (iv-core plan (node "side"))) (actual (iv-recover (at step 2) temps)))
      (if (and gpu (= (iv-holes plan) 2))
        (progn
          ; Recover and compare the operand before checking the
          ; independently justified identity at the Metal boundary.
          (require (and (iv-arity actual "max" 2) (= (get actual 1) "0")
                        (iv-arity (at actual 2) "min" 2) (= (get (at actual 2) 1) "side")) check)
          (require (iv-same (at (at actual 2) 2) core) check))
        (require (iv-same actual (if gpu core (iv-bin "+" (node "total") core))) check)))
    step))


; Audit the range check and grid independently from the emitter. The proof
; covers exactly these bounds. No other code path may opt into W slots.
(defun iv-check-grid ((plan node) (grid node)) unit
  (require (= (iv-text grid)
              (if (= (get plan 3) "3") "(shl 1 (* 2 u0))" "(shl 1 (* 1 u0))"))
    "E_TRANSLATION: unexpected projected grid"))
(defun iv-check-domain ((ps node)) unit
  (fold (i 0 (size ps)) (n 0)
    (require (= (iv-text (at ps i))
                (cat3 "(" (iv-var i) (if (= i 0) " i32 1 9)" " i32 -256 256)")))
      "E_TRANSLATION: kernel input outside proof domain") 0)
  (progn0))
(defun iv-check-version ((plan node) (output node)) unit
  (let* ((d (at plan 4)) (ps (at d 2)) (choice (at output 4)) (bounds (at choice 1))
         (fast (at choice 2)) (params (at fast 1)) (loop (at fast 2)) (r (at loop 1))
         (error-text "E_TRANSLATION: interval entry or fallback changed"))
    (require (and (iv-arity output "defun" 4) (= (get output 1) (get d 1))
                  (iv-same (at output 2) ps) (= (get output 3) "i64")
                  (iv-arity choice "if" 3) (iv-same (at d 4) (at choice 3))
                  (iv-arity bounds "and" (* 2 (size ps))) (iv-arity fast "let" 2)
                  (= (size params) (size ps)) (iv-arity loop "fold" 3)
                  (= (get r 0) "gid") (= (get r 1) "0") (= (iv-text (at loop 2)) "(total 0)"))
      error-text)
    (iv-check-grid plan (at r 2))
    (iv-checked-step plan (at loop 3) false)
    (fold (i 0 (size ps)) (n 0)
      (let ((param (at (at ps i) 0)))
        (require (and (iv-same (at params i) (iv-binding (iv-var i) param))
                      (iv-same (at bounds (+ 1 (* 2 i))) (iv-bin ">=" param (iv-num (if (= i 0) 1 -256))))
                      (iv-same (at bounds (+ 2 (* 2 i))) (iv-bin "<=" param (iv-num (if (= i 0) 9 256)))))
          error-text) 0))
    (progn0)))

; END INTERVAL PASS

; Keep the driver boundary small so its actual request bodies can be
; checked under explicit success-path domains independently of CLI errors.
(defun publish ((code str) (src str) (dest str)) unit
  (if (and (not (= dest "")) (not (= src dest)) (not (= code "")))
    (unsafe (native-build code src dest))
    (error "invalid output or output would overwrite source")))
(defun run-code ((code str) (offset i64)) unit
  (unsafe (native-run code offset)))
(defun write-code ((code str)) unit (print code))
(defun load-source ((path str)) str (read-file path))
; BEGIN REPL
; Serialize reader trees for the next submission and for independent validation.
(defun repl-escape ((s str)) str
  (let ((parts (node "")))
    (fold (i 0 (bytes s)) (n 0)
      (let ((b (byte-at s i)))
        (put parts (cond ((= b 10) "\\n") ((= b 13) "\\r") ((= b 9) "\\t")
                         ((= b 34) "\\\"") ((= b 92) "\\\\")
                         (else (slice s i (+ i 1))))) 0))
    (join parts "")))
(defun repl-text ((x node)) str
  (cond ((group? x) (cat3 "(" (repl-source x) ")"))
        ((= (tag x) "\"") (cat3 "\"" (repl-escape (get x 0)) "\""))
        (else (tag x))))
(defun repl-source ((forms node)) str
  (let ((pieces (node "")))
    (each forms (lambda ((x node)) unit (put pieces (repl-text x))))
    (join pieces " ")))
(defun repl-definition? ((x node)) bool
  (or (= (head x) "defun") (= (head x) "defdata") (= (head x) "defmacro") (= (head x) "defrewrite") (= (head x) "defthm")))
(defun repl-flag ((x node) (key str)) str
  (if (fold (i 4 (size x)) (yes false) (or yes (= (head (at x i)) key))) "true" "false"))
(defun describe-one ((x node) (line-no str) (json bool)) unit
  (let ((sig (iv-text (fold (i 0 4) (s (node "(")) (add s (at x i))))))
    (if json
      (print (cat4 (cat3 "{\"signature\":\"" sig "\",\"line\":") line-no
        (cat4 ",\"requires\":" (repl-flag x "requires") ",\"ensures\":" (repl-flag x "ensures"))
        (cat3 ",\"decreases\":" (repl-flag x "decreases") "}")))
      (print sig))))

; Type variables are shared nodes. Linking a variable constrains every use,
; including the result of a recursive call. Concrete types use the compiler's
; existing type trees. Number unresolved variables locally for :describe.
(defun ri-resolve ((t node)) node
  (if (and (= (tag t) "?") (> (size t) 0)) (ri-resolve (at t 0)) t))
(defun ri-unify ((a node) (b node)) unit
  (let ((x (ri-resolve a)) (y (ri-resolve b)))
    (cond ((same-node? x y) (progn0))
          ((= (tag x) "?") (push! x y))
          ((= (tag y) "?") (push! y x))
          (else (require (iv-same x y)
                  (cat4 "E_TYPE: expected " (iv-text x) ", got " (iv-text y)))))))
(defun ri-display ((t node) (names node)) node
  (let ((x (ri-resolve t)))
    (if (/= (tag x) "?") x
      (let ((id (fold (i 0 (size names)) (n 0) (if (same-node? x (at names i)) (+ i 1) n))))
        (when (= id 0) (push! names x))
        (node (cat "?" (decimal (if (= id 0) (size names) id))))))))
(defun describe-data ((d node) (line-no str) (json bool)) unit
  (if json
    (let ((constructors (node "")))
      (fold (i 2 (size d)) (k 0)
        (let ((c (at d i)) (fields (node "")))
          (fold (j 1 (size c)) (z 0) (put fields (va-quote (get c j))) 0)
          (put constructors (cat4 "{\"name\":" (va-quote (head c)) ",\"fields\":["
                              (cat (join fields ",") "]}"))) 0))
      (print (cat4 "{\"type\":" (va-quote (get d 1)) (cat3 ",\"line\":" line-no ",\"constructors\":[")
                   (cat (join constructors ",") "]}"))))
    (print (iv-text d))))

; A closed sum has one nominal type and module-wide constructor names.
; A data row holds its representation and the constructors in tag order.
; A constructor holds its owner, ordinal and field declaration.
(defun ri-data ((ctx node) (name str)) node (lookup (at ctx 5) name))
(defun ri-constructor ((ctx node) (name str)) node (lookup (at ctx 6) name))
(defun ri-data-index ((ctx node) (forms node) (lines node)) unit
  (each-form forms lines (lambda ((d node)) unit
    (when (= (head d) "defdata")
      (require (>= (size d) 3) "E_DATA: expected a name and at least one constructor")
      (let ((name (get d 1)))
        (require (and (symbol? name) (not (scalar? name)) (/= name "fn")
                      (not (found (ri-data ctx name)))) (cat "E_DATA: invalid or duplicate type " name))
        (push! (at ctx 5) (one name (node "i64")))))))
  (when (> (size (at ctx 5)) 0)
    (available (at ctx 0) "match")
    (each-form forms lines (lambda ((d node)) unit
      (when (= (head d) "defdata")
        (let ((owner (ri-data ctx (get d 1))))
          (fold (i 2 (size d)) (k 0)
            (let* ((decl (at d i)) (name (head decl)))
              (require (and (symbol? name) (/= name "_") (/= name "match") (/= name "defdata")
                            (/= name "size") (not (found (ri-constructor ctx name))))
                       (cat "E_DATA: invalid or duplicate constructor " name))
              (available (at ctx 0) name)
              (when (> (size decl) 1) (set-tag! (at owner 0) "node"))
              (fold (j 1 (size decl)) (n 0)
                (let ((ty (get decl j)))
                  (require (or (= ty "i64") (= ty "bool") (= ty "str") (found (ri-data ctx ty)))
                           (cat "E_DATA: unknown field type " ty))) 0)
              (put owner name)
              (push! (at ctx 6) (add (two name (at d 1) (iv-num (- i 2))) decl)) 0))
          (progn0)))))))
; Keep the source signatures nominal until unification has succeeded.
; Erase only type positions. Arbitrary user nodes cannot enter a sum.
(defun ri-storage ((ctx node) (ty node)) node
  (let ((data (ri-data ctx (tag ty))))
    (cond ((found data) (at data 0))
          ((and (= (head ty) "fn") (= (size ty) 3) (group? (at ty 1)))
           (let ((ps (node "(")))
             (each (at ty 1) (lambda ((p node)) unit (push! ps (ri-storage ctx p))))
             (add (two "(" (node "fn") ps) (ri-storage ctx (at ty 2)))))
          (else ty))))
(defun ri-erase-signature ((ctx node) (x node) (i i64)) unit
  (let ((ps (node "(")))
    (each (at x i) (lambda ((p node)) unit
      (push! ps (two "(" (at p 0) (ri-storage ctx (at p 1))))))
    (set-at! x i ps)
    (unless (= (head x) "defthm") (set-at! x (+ i 1) (ri-storage ctx (at x (+ i 1)))))))
(defun ri-fresh-data ((ctx node)) node
  (let ((budget (at (at ctx 0) 4)))
    (sx-step budget)
    (node (cat3 (get ctx 3) "data-" (tag budget)))))
(defun ri-box-field ((ty str) (v node)) node
  (cond ((= ty "node") (sx-call "share" v))
        ((= ty "str") (sx-call "node" v))
        ((= ty "bool") (sx-call "node" (iv-if v (sx-string "1") (sx-string "0"))))
        (else (sx-call "node" (sx-call "decimal" v)))))
(defun ri-unbox-field ((ty str) (v node)) node
  (cond ((= ty "node") (sx-call "share" v))
        ((= ty "str") (sx-call "tag" v))
        ((= ty "bool") (sx-pair "=" (sx-call "tag" v) (sx-string "1")))
        (else (sx-call "integer" (sx-call "tag" v)))))
(defun ri-construct ((ctx node) (env node) (parent node) (index i64) (ctor node)) node
  (let* ((x (at parent index)) (decl (at ctor 2)) (owner (ri-data ctx (get ctor 0))))
    (arity x (- (size decl) 1))
    (if (= (get owner 0) "i64")
      (set-at! parent index (at ctor 1))
      (let* ((v (ri-fresh-data ctx)) (body (sx-let v (sx-call "node" (sx-string (tag ctor))))))
        (fold (i 1 (size decl)) (n 0)
          (let ((ty (at decl i)))
            (ri-unify ty (ri-at ctx env x i))
            (push! body (sx-pair "push!" v (ri-box-field (tag (ri-storage ctx ty)) (at x i)))) 0))
        (set-at! parent index (add body v))))
    (at ctor 0)))
(defun ri-case ((ctx node) (env node) (v node) (ctor node) (cl node) (ret node)) node
  (let ((p (at cl 0)) (decl (at ctor 2)) (inner (copy env)) (bs (node "(")) (seen (node "")))
    (arity p (- (size decl) 1))
    (fold (j 1 (size p)) (k 0)
      (let ((name (get p j)) (ty (at decl j)))
        (unless (= name "_")
          (name-ok name)
          (require (not (found (lookup seen name))) (cat "E_MATCH: duplicate binding " name))
          (put seen name) (push! inner (one name ty))
          (push! bs (iv-binding name (ri-unbox-field (tag (ri-storage ctx ty))
                       (sx-pair "at" v (iv-num (- j 1))))))) 0))
    (ri-unify ret (ri-body ctx inner cl 1))
    (fold (j 1 (size cl)) (out (sx-call "let" bs)) (add out (at cl j)))))
(defun ri-match ((ctx node) (env node) (parent node) (index i64)) node
  (let* ((x (at parent index)) (v (ri-fresh-data ctx)) (seen (node ""))
         (cases (one "(" (node "cond"))) (ret (node "?")))
    (require (>= (size x) 3) "E_MATCH: expected a value and constructor cases")
    (let ((ty (ri-at ctx env x 1)))
      (fold (i 2 (size x)) (k 0)
        (let ((cl (at x i)))
          (require (and (group? cl) (>= (size cl) 2)) "E_MATCH: invalid case")
          (let* ((name (head (at cl 0))) (ctor (ri-constructor ctx name)))
            (require (found ctor) (cat "E_MATCH: unknown constructor " name))
            (require (not (found (lookup seen name))) (cat "E_MATCH: duplicate case " name))
            (put seen name) (ri-unify (at ctor 0) ty)
            (let ((test (if (= (get (ri-data ctx (get ctor 0)) 0) "i64")
                          (sx-pair "=" v (at ctor 1))
                          (sx-pair "=" (sx-call "tag" v) (sx-string name)))))
              (push! cases (two "(" (if (= (+ i 1) (size x)) (node "else") test)
                                  (ri-case ctx env v ctor cl ret)))) 0)))
      (let ((owner (ri-data ctx (tag (ri-resolve ty)))))
        (fold (i 1 (size owner)) (k 0)
          (require (found (lookup seen (get owner i))) (cat "E_MATCH: missing case " (get owner i))) 0)
        (set-at! parent index (add (sx-let v (if (= (get owner 0) "node")
                                              (sx-call "share" (at x 1)) (at x 1))) cases))))
    ret))

(defun ri-params ((ctx node) (ps node) (env node)) node
  (require (group? ps) "E_SYNTAX: expected parameters")
  (let ((types (node "(")) (seen (node "")))
    (each ps (lambda ((p node)) unit
      (let* ((name (if (group? p) (get p 0) (tag p))) (t (if (group? p) (at p 1) (node "?"))))
        (name-ok name)
        (when (group? p) (arity p 1) (check-type (ri-storage ctx t)))
        (require (not (found (lookup seen name))) "E_SYNTAX: duplicate parameter")
        (put seen name) (push! types (share t)) (push! env (one name t)))))
    types))
(defun ri-apply ((sig node) (args node)) node
  (let ((ps (at sig 1)))
    (require (= (size ps) (size args)) "E_ARITY: wrong arity")
    (fold (i 0 (size ps)) (n 0) (ri-unify (at ps i) (at args i)) 0)
    (at sig 2)))
(defun ri-ground ((sig node)) bool
  (fold (i 0 (size (at sig 1))) (ok (/= (tag (ri-resolve (at sig 2))) "?"))
    (and ok (/= (tag (ri-resolve (at (at sig 1) i))) "?"))))
; Fully typed files keep the direct reader and the original source text.
(defun ri-needed? ((forms node)) bool
  (fold (i 0 (size forms)) (yes false)
    (let ((d (at forms i)))
      (or yes (= (head d) "defdata") (and (= (head d) "defun") (>= (size d) 4) (group? (at d 2))
        (or (and (not (scalar? (get d 3))) (/= (head (at d 3)) "fn"))
            (fold (j 0 (size (at d 2))) (bare false)
              (or bare (not (group? (at (at d 2) j)))))))))))
(defun ri-body ((ctx node) (env node) (x node) (start i64)) node
  (fold (i start (size x)) (t (node "unit"))
    (ri-at ctx env x i)))
(defun ri-function-body ((ctx node) (env node) (x node) (start i64) (ret node)) unit
  (let ((p (node (decimal start))))
    (while (and (< (pos p) (size x)) (clause? (head (at x (pos p)))))
      (let* ((cl (at x (pos p))) (op (head cl)) (scope (copy env)))
        (arity cl 1)
        (when (= op "ensures") (push! scope (one "result" ret)))
        (ri-unify (node (cond ((= op "decreases") "i64") ((= op "emits") "str") (else "bool")))
                  (ri-at ctx scope cl 1))
        (move p (+ (pos p) 1))))
    (require (< (pos p) (size x)) "E_SYNTAX: missing body")
    (ri-unify ret (ri-body ctx env x (pos p)))))
; ctx holds a compiler module, completed instances, and the active functions.
; An instance stores the rewritten form and its signature. A generic call
; receives a fresh instance in the REPL. In a file, all uses constrain
; one signature, including forward references and recursive calls.
(defun ri-instance ((ctx node) (name str) (args node) (root bool)) node
  (let* ((m (at ctx 0)) (defs (at m 7)) (done (at ctx 1)) (active (at ctx 2))
         (edge (lookup active name)) (old (if (found edge) (at edge 0) (missing))) (base (named-lookup (at ctx 4) name)))
    (if (or (found old) (and (found base) (or root (= (tag m) "file") (ri-ground (at base 1)))))
      (let ((inst (if (found old) old base)))
        (unless root (ri-apply (at inst 1) args)) inst)
      (let* ((binding (named-lookup defs name))
             (d (if (= (size binding) 1) (at binding 0) (fail (cat "E_NAME: unknown function " name)))) (x (at (read-all (repl-text d)) 0))
             (env (node "")) (types (ri-params ctx (at x 2) env))
             (explicit (and (> (size x) 4) (or (scalar? (get x 3)) (found (ri-data ctx (get x 3))) (= (head (at x 3)) "fn"))))
             (ret (if explicit (at x 3) (node "?"))) (sig (add (two "(" (node "fn") types) ret))
             (label (node name)) (start (if explicit 4 3)))
        (unless root (ri-apply sig args))
        (unless (or root (= (tag m) "file"))
          (while (or (found (named-lookup defs (tag label))) (found (lookup (at m 4) (tag label))))
            (move done (+ 1 (pos done)))
            (set-tag! label (cat3 name "-repl-" (tag done)))))
        (when explicit (check-type (ri-storage ctx ret)))
        (set-at! x 1 (share label))
        (let ((inst (add (two (tag label) x sig) (node (decimal start)))))
          (set-at! ctx 2 (add (copy active) (one name inst)))
          (ri-function-body ctx env x start ret)
          (set-at! ctx 2 active)
          (name-insert (at ctx 4) inst) (push! done (share inst)) inst)))))
(defun ri-call ((ctx node) (env node) (x node)) node
  (let* ((op (head x)) (m (at ctx 0)) (binding (named-lookup (at m 7) op))
         (args (fold (i 1 (size x)) (ts (node "")) (add ts (ri-at ctx env x i)))))
    (cond
      ; Source definitions hold one form. Primitive rows hold a target and signature.
      ((= (size binding) 1)
       (let ((inst (ri-instance ctx op args false)))
         (set-at! x 0 (node (tag inst))) (at (at inst 1) 2)))
      ((= op "funcall")
       (let ((sig (ri-resolve (at args 0))))
         (require (= (head sig) "fn") "E_TYPE: funcall needs a known closure type")
         (ri-apply sig (fold (i 1 (size args)) (a (node "")) (add a (at args i))))))
      ((or (= op "=") (= op "/="))
       (arity x 2) (ri-unify (at args 0) (at args 1)) (node "bool"))
      ((= op "print") (arity x 1) (node "unit"))
      ((or (= op "+") (= op "*") (= op "list") (and (= op "-") (= (size args) 1))
           (= op "and") (= op "or") (= op "implies") (= op "invariant") (= op "decreases") (= op "requires"))
       (let ((t (node (if (or (= op "+") (= op "-") (= op "*") (= op "list") (= op "decreases")) "i64" "bool"))))
         (each args (lambda ((a node)) unit (ri-unify t a))) (if (= op "list") (node "list") t)))
      ((found binding) (ri-apply (at binding 1) args))
      (else (fail (cat "E_NAME: unknown function " op))))))
; Store the expansion in the caller so specialized generic names reach
; code generation. Give generated bindings a prefix absent from the input.
(defun ri-expanded ((x node) (prefix str)) node
  (cond ((group? x)
         (fold (i 0 (size x)) (out (node "(")) (add out (ri-expanded (at x i) prefix))))
        ((begins (tag x) "@") (node (cat prefix (slice (tag x) 1 (bytes (tag x))))))
        (else x)))
(defun ri-at ((ctx node) (env node) (parent node) (index i64)) node
  (let* ((x (at parent index)) (m (at ctx 0)) (macro (lookup (at m 4) (head x))))
    (if (or (found macro) (sx-form? (head x)))
      (progn (set-at! parent index (ri-expanded
               (if (found macro) (expand-form m x macro) (sx-expand m x)) (get ctx 3)))
             (ri-at ctx env parent index))
      (cond
        ((and (> (size (at ctx 5)) 0) (= (head x) "match")) (ri-match ctx env parent index))
        ((found (ri-constructor ctx (head x))) (ri-construct ctx env parent index (ri-constructor ctx (head x))))
        (else (ri-expr ctx env x))))))
(defun ri-expr ((ctx node) (env node) (x node)) node
  (move ctx (+ 1 (pos ctx)))
  (require (< (pos ctx) 100000) "E_LIMIT: inference budget exceeded")
  (let* ((op (head x)) (s (tag x)))
    (cond
      ((= s "\"") (node "str"))
      ((or (= s "true") (= s "false")) (node "bool"))
      ((integer? s) (node "i64"))
      ((or (= s "nil") (= op "quote") (and (group? x) (= (size x) 0))) (node "list"))
      ((not (group? x))
       (let ((b (lookup env s))) (require (found b) (cat "E_NAME: unbound variable " s)) (at b 0)))
      ((= op "unsafe") (arity x 1) (ri-at ctx env x 1))
      ((or (= op "move!") (= op "share"))
       (arity x 1) (ri-unify (node "node") (ri-at ctx env x 1)) (node "node"))
      ((or (= op "with-borrow") (= op "with-borrow-mut"))
       (let ((b (at x 1)))
         (ri-unify (node "node") (ri-at ctx env b 1))
         (ri-body ctx (add (copy env) (one (head b) (node "node"))) x 2)))
      ((= op "progn") (ri-body ctx env x 1))
      ((= op "if")
       (arity x 3) (ri-unify (node "bool") (ri-at ctx env x 1))
       (let ((yes (ri-at ctx env x 2))) (ri-unify yes (ri-at ctx env x 3)) yes))
      ((= op "cond")
       (let ((t (node "?")))
         (fold (i 1 (size x)) (n 0)
           (let ((cl (at x i)))
             (unless (= (head cl) "else") (ri-unify (node "bool") (ri-at ctx env cl 0)))
             (ri-unify t (ri-body ctx env cl 1)) 0))
         t))
      ((or (= op "when") (= op "unless") (= op "while"))
       (ri-unify (node "bool") (ri-at ctx env x 1))
       (ri-body ctx env x 2) (node "unit"))
      ((or (= op "let") (= op "let*"))
       (let ((inner (copy env)))
         (each (at x 1) (lambda ((p node)) unit
           (push! inner (one (get p 0) (ri-at ctx (if (= op "let") env inner) p 1)))))
         (ri-body ctx inner x 2)))
      ((= op "fold")
       (let* ((r (at x 1)) (a (at x 2)) (inner (copy env)) (t (ri-at ctx env a 1)))
         (ri-unify (node "i64") (ri-at ctx env r 1))
         (ri-unify (node "i64") (ri-at ctx env r 2))
         (push! inner (one (get r 0) (node "i64"))) (push! inner (one (get a 0) t))
         (ri-unify t (ri-body ctx inner x 3)) t))
      ((= op "lambda")
       (let* ((inner (copy env)) (sig (signature (at x 1) (at x 2))))
         (ri-params ctx (at x 1) inner)
         (check-type (ri-storage ctx (at x 2)))
         (ri-function-body ctx inner x 3 (at x 2))
         (when (> (size (at ctx 5)) 0) (ri-erase-signature ctx x 1))
         sig))
      ((= op "function")
       (let ((sig (at (ri-instance ctx (get x 1) (node "") true) 1)))
         (require (ri-ground sig) "E_TYPE: add types before using a generic function as a closure")
         (add (two "(" (node "fn")
           (fold (i 0 (size (at sig 1))) (ps (node "(")) (add ps (ri-resolve (at (at sig 1) i)))))
           (ri-resolve (at sig 2)))))
      (else (ri-call ctx env x)))))
(defun ri-annotate ((inst node)) node
  (let* ((x (at inst 0)) (sig (at inst 1)) (names (node "")) (ps (node "("))
         (out (add (two "(" (node "defun") (at x 1)) ps)))
    (fold (i 0 (size (at x 2))) (n 0)
      (let ((p (at (at x 2) i)))
        (push! ps (two "(" (if (group? p) (at p 0) p) (ri-display (at (at sig 1) i) names))) 0))
    (push! out (ri-display (at sig 2) names))
    (fold (i (pos (at inst 2)) (size x)) (d out) (add d (at x i)))))
; Only insert signatures. Preserve source order, original macro calls,
; contracts and theorem bodies for the normal checker and verifier.
(defun ri-file-forms ((forms node) (done node) (lines node)) node
  (fold (i 0 (size forms)) (out (share forms))
    (let ((x (at forms i)))
      (when (= (head x) "defun")
        (form-where lines x i)
        (let ((inst (named-lookup done (get x 1))))
          (require (ri-ground (at inst 1)) (cat "E_TYPE: explicit types required for " (tag inst)))
          (set-at! inst 0 x)
          (set-at! out i (ri-annotate inst))
          (when (> (size lines) 0) (set-at! (at lines i) 0 (at out i)))))
      out)))
; The inference pass replaced each constructor and match in its private
; instance. Preserve the order of top-level effects and their source lines.
(defun ri-data-forms ((ctx node) (forms node) (rest node) (lines node)) node
  (let ((out (node "(")) (cursor (iv-num 0)))
    (fold (i 0 (size forms)) (k 0)
      (let* ((d (at forms i)) (op (head d)))
        (form-where lines d i)
        (unless (or (= op "defdata") (= op "defmacro"))
          (let ((x (if (= op "defun")
                     (let ((inst (named-lookup (at ctx 4) (get d 1))))
                       (require (ri-ground (at inst 1)) (cat "E_TYPE: explicit types required for " (tag inst)))
                       (ri-annotate inst))
                     (let ((r (at rest (pos cursor)))) (tick cursor) r))))
            (when (> (size lines) 0)
              (let ((row (at lines i)))
                (set-at! row 0 (share x))
                (when (= op "defun") (push! row (copy x)))
                (set-at! lines (size out) row)))
            (when (or (= op "defun") (= op "defthm")) (ri-erase-signature ctx x 2))
            (push! out x))) 0))
    out))
(defun repl-prepare ((forms node) (action str) (lines node)) node
  (let* ((defs (node "")) (m (add (add (two action (library) defs) (node "")) (node "")))
         (ctx (add (two "0" m (node "0")) (node ""))) (rest (node "")) (typed (node "")))
    (push! m (node "0"))
    (push! m (missing)) (push! m (missing))
    (index-library m (size forms))
    (let ((prefix (node "repl-local-")) (source (repl-source forms)))
      (while (repl-contains source (tag prefix)) (set-tag! prefix (cat (tag prefix) "x")))
      (push! ctx prefix))
    (push! ctx (name-table (size forms)))
    (push! ctx (node "")) (push! ctx (node ""))
    (each-form forms lines (lambda ((x node)) unit
      (cond ((= (head x) "defdata") (progn0))
            ((= (head x) "defmacro") (declare-macro m x) (push! typed x))
            ((= (head x) "defun") (available m (get x 1))
             (let ((d (one (get x 1) x)))
               (push! defs (share d)) (name-insert (at m 7) d)))
            (else (push! rest x)))))
    (ri-data-index ctx forms lines)
    (when (= action "describe")
      (each forms (lambda ((d node)) unit
        (when (= (head d) "defdata") (describe-data d "1" (= (tag lines) "json"))))))
    (each defs (lambda ((d node)) unit
      (compiler-where lines (at d 0))
      (let ((inst (ri-instance ctx (tag d) (node "") true)))
        (when (= action "describe") (describe-one (ri-annotate inst) "1" (= (tag lines) "json"))))))
    (fold (i 0 (size rest)) (n 0)
      (compiler-where lines (at rest i))
      (when (= action "file") (set-at! rest i (at (read-all (repl-text (at rest i))) 0)))
      (let ((x (at rest i)) (env (node "")))
        (if (= (head x) "defthm")
          (progn (ri-params ctx (at x 2) env) (ri-body ctx env x 3))
          (ri-at ctx env rest i)) 0))
    (cond
      ((and (= action "file") (> (size (at ctx 5)) 0)) (ri-data-forms ctx forms rest lines))
      ((= action "file") (ri-file-forms forms (at ctx 4) lines))
      (else
        (each (at ctx 1) (lambda ((inst node)) unit
          (if (ri-ground (at inst 1))
            (let ((d (ri-annotate inst)))
              (when (> (size (at ctx 5)) 0) (ri-erase-signature ctx d 2))
              (push! typed d))
            (require (and (/= action "verify")
                          (fold (i 0 (size (at (at inst 1) 1))) (var false)
                            (or var (= (tag (ri-resolve (at (at (at inst 1) 1) i))) "?"))))
                     (cat "E_TYPE: explicit types required for " (tag inst))))))
        (each rest (lambda ((x node)) unit
          (when (and (= (head x) "defthm") (> (size (at ctx 5)) 0)) (ri-erase-signature ctx x 2))
          (push! typed x))) typed))))

; A worker owns the reader, type checker and temporary program for one input.
; Its first line is the candidate definition set. Commit only on exit status 0.
(defun repl-worker ((action str) (json bool)) unit
  (diagnostic-at "<repl>" 1 json)
  (let* ((input (read-file "-")) (sep (scan input 0 true))
         (previous (read-all (slice input 0 sep))) (fresh (read-all (slice input sep (bytes input))))
         (names (node "")) (defs (node "")) (forms (node "")) (options (compiler-options json)))
    (each fresh (lambda ((x node)) unit
      (when (repl-definition? x)
        (require (not (found (lookup names (get x 1)))) "E_SYNTAX: duplicate definition")
        (put names (get x 1)))))
    (each previous (lambda ((x node)) unit
      (unless (found (lookup names (get x 1))) (push! forms x))))
    (each fresh (lambda ((x node)) unit (push! forms x)))
    (each forms (lambda ((x node)) unit (when (repl-definition? x) (push! defs x))))
    (print (repl-source defs))
    (let* ((rules (rw-prepare forms (at options 5)))
           (prepared (repl-prepare forms action (at options 5))) (src (repl-source prepared)))
      (unless (= action "describe")
        (when (native-arm64?) (set-tag! (at options 6) "arm64"))
        (let ((code (compile-file src prepared (if (= action "verify") "verify" "emit-eval") options)))
          (cond ((= action "verify") (compiler-summary options false true rules))
                ((> (pos (at options 4)) 0) (run-code code (argc)))
                (else (progn0))))))))
(defun repl-submit ((state node) (line str) (json bool)) unit
  (let* ((action (cond ((= line ":verify") "verify") ((= line ":describe") "describe") (else "eval")))
         (cmd (two "" (node "--repl-input") (node action)))
         (input (cat3 (tag state) "\n" (if (= action "eval") line ""))))
    (when json (put cmd "--json"))
    (let* ((reply (run-process cmd input)) (out (get reply 0)) (sep (scan out 0 true)))
      (when (< sep (bytes out)) (write (slice out (+ sep 1) (bytes out))))
      (console "stderr" (get reply 1))
      (when (= (tag reply) "0") (set-tag! state (slice out 0 sep))))))

; Lexical scan shared by multiline input and completion. Track the current
; token's byte offset, ignoring parentheses in comments and quoted strings.
(defun repl-scan ((s str)) node
  (let ((p (node "0")) (depth (node "0")) (start (node "0")) (mode (node "")))
    (while (< (pos p) (bytes s))
      (let* ((i (pos p)) (b (byte-at s i)))
        (move p (+ i 1))
        (cond
          ((= (tag mode) "comment") (when (= b 10) (set-tag! mode "") (move start (pos p))))
          ((= (tag mode) "string")
           (when (= b 92) (move p (+ i 2)))
           (when (= b 34) (set-tag! mode "") (move start (pos p))))
          ((= b 59) (set-tag! mode "comment"))
          ((= b 34) (set-tag! mode "string"))
          ((delimiter b)
           (when (= b 40) (move depth (+ 1 (pos depth))))
           (when (= b 41) (move depth (- (pos depth) 1)))
           (move start (pos p)))
          (else (progn0)))))
    (two (tag start) depth mode)))
(defun repl-more? ((s str)) bool
  (let ((info (repl-scan s))) (or (> (pos (at info 0)) 0) (= (get info 1) "string"))))
(defun repl-trim ((s str)) str
  (let ((a (node "0")) (b (node (decimal (bytes s)))))
    (while (and (< (pos a) (pos b)) (<= (byte-at s (pos a)) 32)) (move a (+ (pos a) 1)))
    (while (and (< (pos a) (pos b)) (<= (byte-at s (- (pos b) 1)) 32)) (move b (- (pos b) 1)))
    (slice s (pos a) (pos b))))
; Match a standalone command without parsing invalid input in the REPL process.
(defun repl-quit? ((cmd str)) bool
  (or (= cmd ":quit")
      (and (= (peek cmd 0) 40)
           (let* ((start (skip cmd 1)) (end (scan cmd start false)) (close (skip cmd end)))
             (and (= (lower (slice cmd start end)) "quit") (= (peek cmd close) 41)
                  (= (skip cmd (+ close 1)) (bytes cmd)))))))
(defun repl-commands () str ":quit :verify :describe :reset :help")
(defun repl-complete ((s str) (defs str)) node
  (let* ((info (repl-scan s)) (a (pos info)) (prefix (lower (slice s a (bytes s))))
         (matches (node (tag info))) (words (read-all
          "defkernel defmacro defrewrite defthm defun defdata match if let let* cond when unless progn fold while lambda function funcall list
           implies and or requires ensures decreases invariant print quote quasiquote match-node sexp nil true false else result bool str unit i64")))
    (when (= (get info 1) "")
      (unless (begins prefix ":")
        (progn
          (each (library) (lambda ((x node)) unit (put words (tag x))))
          (each (read-all defs) (lambda ((x node)) unit
            (put words (get x 1))
            (when (= (head x) "defdata")
              (fold (i 2 (size x)) (k 0) (put words (head (at x i))) 0) (progn0))))))
      (each (if (and (begins prefix ":") (= (repl-trim (slice s 0 a)) ""))
                (read-all (repl-commands)) words)
        (lambda ((w node)) unit (when (begins (tag w) prefix) (push! matches w)))))
    matches))
(defun repl-decode ((line str)) str
  (let ((parts (node "")) (i (node "0")))
    (while (< (pos i) (bytes line))
      (let* ((a (pos i)) (b (peek line (+ a 1))))
        (if (and (= (byte-at line a) 92) (or (= b 110) (= b 114) (= b 116) (= b 92) (= b 34)))
          (progn (put parts (unescape b)) (move i (+ a 2)))
          (progn (put parts (slice line a (+ a 1))) (move i (+ a 1))))))
    (join parts "")))
(defun repl-history ((s str)) node
  (let ((history (node "")))
    (each (split-lines (cat s "\n")) (lambda ((x node)) unit
      (unless (or (= (tag x) "") (= (tag x) "#V2")) (put history (repl-decode (tag x))))))
    history))
(defun repl-save ((history node)) str
  (let ((from (- (size history) 1000)) (lines (node "")))
    (put lines "#V2")
    (fold (i (if (> from 0) from 0) (size history)) (n 0)
      (put lines (repl-escape (get history i))) 0)
    (cat (join lines "\n") "\n")))
(defun repl-remember ((history node) (s str)) unit
  (unless (or (= (repl-trim s) "") (repl-quit? (repl-trim s)) (= (peek s 0) 32)
              (and (> (size history) 0) (= (get history (- (size history) 1)) s)))
    (put history s)))
(defun repl-contains ((s str) (part str)) bool
  (let ((n (bytes s)) (m (bytes part)))
    (if (= m 0) true
      (let ((first (peek part 0)))
        (fold (i 0 (+ 1 (- n m))) (ok false)
          (or ok (and (= (peek s i) first) (= (slice s i (+ i m)) part))))))))
; Redraw a multiline entry from the first line rather than echoing old
; lines again on every key. The terminal tracks UTF-8 display widths.
(defun repl-redraw ((s str) (cursor i64) (rows node)) unit
  (let* ((esc (console "escape" "")) (prefix (slice s 0 cursor))
         (lines (fold (i 0 (bytes prefix)) (n 0) (if (= (byte-at prefix i) 10) (+ n 1) n))))
    (when (> (pos rows) 0) (write (cat4 esc "[" (tag rows) "A")))
    (write (cat4 "\r" esc "[Jlispect> " s))
    (when (< cursor (bytes s))
      (let ((after (fold (i cursor (bytes s)) (n 0) (if (= (byte-at s i) 10) (+ n 1) n))))
        (when (> (+ lines after) 0) (write (cat4 esc "[" (decimal (+ lines after)) "A")))
        (write (cat "\rlispect> " prefix))))
    (move rows lines)))
(defun repl-prev ((s str) (i i64)) i64
  (if (and (> i 1) (= (logand (byte-at s (- i 1)) 192) 128)) (repl-prev s (- i 1)) (- i 1)))
(defun repl-next ((s str) (i i64)) i64
  (if (= (logand (peek s (+ i 1)) 192) 128) (repl-next s (+ i 1)) (+ i 1)))
(defun repl-key () str (console "key" ""))
(defun repl-edit ((history node) (defs str) (done node)) str
  (let* ((rows (node "0")) (buf (node "")) (cursor (node "0"))
         (index (node (decimal (size history)))) (draft (node "")) (search (node ""))
         (accepted (node "")) (tab (node "")))
    (while (not (found accepted))
      (let* ((s (tag buf)) (i (pos cursor)) (left (slice s 0 i)) (right (slice s i (bytes s))))
        (repl-redraw s i rows)
        (let* ((key (repl-key)) (b (peek key 0)))
          (unless (= b 9) (set-tag! tab ""))
          (unless (= b 18) (set-tag! search ""))
          (cond
            ((or (< b 0) (and (= b 4) (= s ""))) (set-tag! done "yes") (set-tag! accepted "yes"))
            ((= b 3) (set-tag! buf "") (set-tag! accepted "yes"))
            ((or (= b 10) (= b 13))
             (if (repl-more? s) (progn (set-tag! buf (cat s "\n")) (move cursor (+ (bytes s) 1)))
               (set-tag! accepted "yes")))
            ((= b 1) (move cursor 0))
            ((= b 5) (move cursor (bytes s)))
            ((and (= b 4) (< i (bytes s))) (set-tag! buf (cat left (slice s (repl-next s i) (bytes s)))))
            ((and (or (= b 127) (= b 8)) (> i 0))
             (move cursor (repl-prev s i)) (set-tag! buf (cat (slice s 0 (pos cursor)) right)))
            ((= b 9)
             (let ((matches (repl-complete left defs)))
               (cond ((= (size matches) 1)
                      (let ((new (cat (slice left 0 (pos matches)) (get matches 0))))
                        (set-tag! buf (cat new right)) (move cursor (bytes new))))
                     ((found tab) (print (cat "\n" (join matches "  "))) (move rows 0))
                     (else (set-tag! tab "yes")))))
            ((= b 18)
             (unless (found search) (set-tag! search (cat "?" s)))
             (let* ((q (slice (tag search) 1 (bytes (tag search))))
                    (j (fold (k 0 (pos index)) (best -1) (if (repl-contains (get history k) q) k best))))
               (when (>= j 0) (move index j) (set-tag! buf (get history j)) (move cursor (bytes (tag buf))))))
            ((= b 27)
             (when (= (repl-key) "[")
               (let ((arrow (repl-key)))
                 (cond ((and (= arrow "D") (> i 0)) (move cursor (repl-prev s i)))
                       ((and (= arrow "C") (< i (bytes s))) (move cursor (repl-next s i)))
                       ((or (= arrow "A") (= arrow "B"))
                        (when (= (pos index) (size history)) (set-tag! draft s))
                        (let ((j (+ (pos index) (if (= arrow "A") -1 1))))
                          (when (and (>= j 0) (<= j (size history)))
                            (move index j)
                            (set-tag! buf (if (= j (size history)) (tag draft) (get history j)))
                            (move cursor (bytes (tag buf))))))
                       (else (progn0))))))
            ((>= b 32) (set-tag! buf (cat3 left key right)) (move cursor (+ i 1)))
            (else (progn0))))))
    (repl-redraw (tag buf) (bytes (tag buf)) rows)
    (print "") (repl-remember history (tag buf)) (tag buf)))
(defun repl-pipe ((done node)) str
  (let ((buf (node "")) (more (node "yes")))
    (while (found more)
      (let ((s (console "line" "")))
        (if (= s "")
          (progn (require (= (tag buf) "") "E_INCOMPLETE: incomplete input")
                 (set-tag! done "yes") (set-tag! more ""))
          (progn (set-tag! buf (cat (tag buf) s))
                 (unless (repl-more? (tag buf)) (set-tag! more ""))))))
    (tag buf)))
(defun repl ((json bool)) unit
  (let* ((tty (= (console "tty" "") "yes")) (state (node "")) (done (node ""))
         (history (if tty (repl-history (console "load-history" "")) (node ""))))
    (when tty (print "Lispect 0.17.0   :help for commands"))
    (while (not (found done))
      (let* ((s (if tty (repl-edit history (tag state) done) (repl-pipe done))) (cmd (repl-trim s)))
        (cond ((repl-quit? cmd) (set-tag! done "yes"))
              ((= cmd ":reset") (set-tag! state ""))
              ((= cmd ":help") (print (repl-commands))
               (print "Exit with :quit, (quit) or Ctrl-D on an empty line.")
               (print "Up/Down: history   Ctrl-R: search   Tab: complete   Ctrl-C: cancel"))
              ((/= cmd "") (repl-submit state cmd json))
              (else (progn0)))))
    (when tty (console "save-history" (repl-save history)) (progn0))))
; END REPL

(defun compiler-options ((json bool)) node
  (let ((opts (two "0" (node "1") (node "no"))))
    (put opts "0") (put opts "0") (put opts "0")
    (put opts (if json "json" "plain")) (put opts "auto") opts))
(defun compiler-summary ((opts node) (kernel-mode bool) (proofs bool) (rules i64)) unit
  (when proofs (move opts (+ (pos opts) rules)))
  (if (= (get opts 5) "json")
    (print (cat4 (cat3 (if kernel-mode "{\"ok\":true,\"kernels\":1,\"backend\":\"metal\",\"functions\":"
                  "{\"ok\":true,\"functions\":") (get opts 2) ",\"theorems\":")
                (get opts 3) (cat3 ",\"expressions\":" (get opts 4) ",\"obligations\":")
                (cat (if proofs (tag opts) "null")
                     (if (= rules 0) "}" (cat3 ",\"verified_rewrites\":" (decimal rules) "}")))))
    (progn
      (print (if proofs (cat3 "verified " (tag opts) " obligations") "typechecked"))
      (when (> rules 0) (print (cat "verified rewrites: " (decimal rules)))))))
(defun compiler-read ((src str) (opts node) (describe bool)) node
  (let ((lines (at opts 5)) (json (= (get opts 5) "json")))
    (if (not (or json describe)) (read-all src)
      (let* ((forms (node "(")) (p (node "0")) (line-no (node "1")) (previous (node "0")))
        (when (begins src "#!") (move p (scan src 0 true)))
        (while (< (skip src (pos p)) (bytes src))
          (let ((i (skip src (pos p))))
            (move line-no (fold (j (pos previous) i) (n (pos line-no)) (if (= (byte-at src j) 10) (+ n 1) n)))
            (move previous i)
            (diagnostic-at "" (pos line-no) json)
            (let ((x (read-one src p 0)))
              (push! lines (one (tag line-no) x)) (push! forms x))))
        forms))))
(defun compiler-asm ((code str)) unit
  (let ((cmd (node "clang")))
    (put cmd "-x") (put cmd "c") (put cmd "-std=c11") (put cmd "-O3")
    (put cmd "-march=native") (put cmd "-S") (put cmd "-I")
    (put cmd (console "runtime" "")) (put cmd "-") (put cmd "-o") (put cmd "-")
    (let ((reply (run-process cmd code)))
      (console "stderr" (get reply 1))
      (require (= (tag reply) "0") "E_BUILD: assembly generation failed")
      (write (get reply 0)))))
; BEGIN DIALECTS
; Common Lisp and Emacs Lisp frontends. Each expression produces Lispect
; source of type node. Only numeric literals, escaped strings and compiler-
; generated or validated identifiers enter the output. No reader evaluation.
(defun dialect-cl? ((ctx node)) bool (= (tag ctx) "common-lisp"))
(defun dialect-mode ((ctx node)) str (if (dialect-cl? ctx) "true" "false"))
(defun dialect-literal ((s str)) str (cat3 "\"" (repl-escape s) "\""))
(defun dialect-nil () str "(node \"nil\")")
(defun dialect-true () str "(node \"t\")")
(defun dialect-fresh ((ctx node)) str
  (let ((counter (at ctx 0))) (move counter (+ 1 (pos counter))) (cat "v" (tag counter))))
(defun dialect-call ((op str) (args str)) str (cat4 "(" op " " (cat args ")")))
(defun dialect-binary ((op str) (a str) (b str)) str (dialect-call op (cat3 a " " b)))
(defun dialect-if ((test str) (yes str) (no str)) str
  (dialect-call "if" (cat4 test " " yes (cat " " no))))
(defun dialect-let ((name str) (value str) (body str)) str
  (cat4 "(let ((" name " " (cat4 value ")) " body ")")))
(defun dialect-name ((x node)) str
  (let ((s (tag x)))
    (require (and (not (group? x)) (/= s "\"") (/= s "t") (/= s "nil")
                  (not (dialect-digits? s)) (not (begins s "&")) (not (begins s ":"))
                  (dc-symbol? s))
             (cat "E_SYNTAX: unsupported binding " (repl-text x))) s))
(defun dialect-binding ((env node) (s str)) str
  (let ((b (lookup env s)))
    (require (found b) (cat "E_NAME: unbound variable " s))
    (if (= (size b) 2) (dialect-binary "dl-special" (get (lookup env "#state") 0) (dialect-literal s))
      (get b 0))))
(defun dialect-bind ((ctx node) (env node) (x node)) str
  (let ((id (dialect-fresh ctx))) (push! env (one (dialect-name x) (node id))) id))
(defun dialect-upper ((s str)) str
  (let ((out (node "")))
    (fold (i 0 (bytes s)) (n 0)
      (let ((b (byte-at s i)))
        (put out (if (and (>= b 97) (<= b 122)) (slice "ABCDEFGHIJKLMNOPQRSTUVWXYZ" (- b 97) (- b 96))
                   (slice s i (+ i 1)))) 0))
    (join out "")))
(defun dialect-digits? ((s str)) bool
  (let ((start (if (or (begins s "-") (begins s "+")) 1 0)))
    (and (> (bytes s) start)
         (fold (i start (bytes s)) (ok true)
           (and ok (>= (byte-at s i) 48) (<= (byte-at s i) 57))))))
(defun dialect-decimal ((s str)) str
  (let ((p (node (if (or (begins s "-") (begins s "+")) "1" "0"))))
    (while (and (< (+ 1 (pos p)) (bytes s)) (= (byte-at s (pos p)) 48)) (move p (+ 1 (pos p))))
    (let ((v (slice s (pos p) (bytes s))))
      (dialect-call "node" (dialect-literal (if (and (begins s "-") (/= v "0")) (cat "-" v) v))))))
(defun dialect-data ((ctx node) (env node) (x node) (quoted bool)) str
  (let* ((s (tag x)) (first (peek s 0))
         (fp (if (and (not (dialect-digits? s)) (or (and (>= first 48) (<= first 57))
                              (= first 43) (= first 45) (= first 46))) (dc-float ctx s) "")))
    (cond ((/= fp "") fp)
          ((= (head x) "complex-literal")
           (let ((parts (at x 1)))
             (require (= (size parts) 2) "E_SYNTAX: expected two complex parts")
             (dialect-binary "dl-complex" (dialect-data ctx env (at parts 0) true) (dialect-data ctx env (at parts 1) true))))
          ((= (head x) "vector-literal") (dc-vector-literal ctx env (at x 1)))
          ((group? x)
           (let ((n (fold (i 0 (size x)) (end (size x))
                      (if (= (get x i) ".") (progn (require (and (> i 0) (= i (- (size x) 2))) "E_SYNTAX: dotted list") i) end))))
           (fold (i 0 n) (tail (if (= n (size x)) (dialect-nil) (dialect-data ctx env (at x (+ 1 n)) true)))
             (dialect-binary "dl-pair" (dialect-data ctx env (at x (- (- n i) 1)) true) tail))))
          ((= s "\"") (dialect-call "dl-text" (repl-text x)))
          ((= s "nil") (dialect-nil))
          ((= s "t") (dialect-true))
          ((dialect-digits? s) (dialect-decimal s))
          ((and (dialect-cl? ctx) (begins s "#*")) (dialect-call "dl-bit-vector" (dialect-literal (slice s 2 (bytes s)))))
          ((and (dialect-cl? ctx) (begins s "#\\"))
           (dialect-binary "dl-append" "(node \"char\")" (dialect-call "node" (dialect-literal (dc-character (slice s 2 (bytes s)))))))
          ((and (dialect-cl? ctx) (or (begins s "#b") (begins s "#o") (begins s "#x"))) (dc-radix s))
          ((and (not quoted) (dialect-cl? ctx) (= s "most-positive-fixnum")) (dialect-decimal "9223372036854775807"))
          ((and (not quoted) (dialect-cl? ctx) (= s "most-negative-fixnum")) (dialect-decimal "-9223372036854775808"))
          ((and (dialect-cl? ctx) (> (dc-ratio-slash s) 0))
           (let ((i (dc-ratio-slash s)))
             (dialect-binary "dl-ratio" (dialect-decimal (slice s 0 i)) (dialect-decimal (slice s (+ i 1) (bytes s))))))
          ((and (not quoted) (dialect-cl? ctx) (or (= s "call-arguments-limit") (= s "multiple-values-limit")))
           (dialect-decimal "1024"))
          ((or quoted (begins s ":"))
           (require (or (dc-symbol? s) (and (begins s ":") (dc-symbol? (slice s 1 (bytes s)))))
                    (cat "E_SYNTAX: unsupported symbol " s))
           (dialect-call "dl-append" (cat "(node \"sym\") (node "
             (cat (dialect-literal (if (dialect-cl? ctx) (dialect-upper s) s)) ")"))))
          (else (dialect-call "dl-load" (dialect-binding env s))))))
(defun dialect-body ((ctx node) (env node) (x node) (start i64)) str
  (let ((parts (node "")))
    (fold (i start (size x)) (n 0)
      (when (/= (head (at x i)) "declare")
        (put parts (dialect-many ctx env (at x i)))) 0)
    (cond ((= (size parts) 0) (dialect-nil)) ((= (size parts) 1) (get parts 0))
          (else (dialect-call "progn" (join parts " "))))))
(defun dialect-locals ((ctx node) (env node) (x node)) str
  (require (and (>= (size x) 2) (group? (at x 1))) "E_SYNTAX: expected bindings")
  (let ((inner (copy env)) (seen (node "")) (bindings (node "")) (serial (= (head x) "let*")))
    (each (at x 1) (lambda ((p node)) unit
      (when (group? p) (require (and (> (size p) 0) (<= (size p) 2)) "E_SYNTAX: invalid binding"))
      (let* ((var (if (group? p) (at p 0) (share p))) (name (dialect-name var))
             (value (if (= (size p) 2) (dialect-expr ctx (if serial inner env) (at p 1)) (dialect-nil)))
             (id (dialect-bind ctx inner var)))
        (require (or serial (not (found (lookup seen name)))) "E_SYNTAX: duplicate binding")
        (put seen name) (put bindings (dialect-call id (dialect-call "dl-box" value))))))
    (dialect-binary (head x) (cat3 "(" (join bindings " ") ")") (dc-scope ctx inner x 2 (size env) (missing)))))
(defun dc-write ((ctx node) (env node) (cell str) (value str)) str
  (if (dc-flow? env)
    (let ((v (dialect-fresh ctx)))
      (dialect-let v value (dc-guard env (dialect-binary "dl-store" cell v))))
    (dialect-binary "dl-store" cell value)))
(defun dialect-assign ((ctx node) (env node) (x node)) str
  (let ((op (head x)) (parts (node "")))
    (if (= op "setq")
      (progn
        (require (= (rem (size x) 2) 1) "E_ARITY: expected variable/value pairs")
        (fold (i 0 (/ (size x) 2)) (n 0)
          (let* ((j (+ 1 (* i 2))) (id (dialect-binding env (dialect-name (at x j)))))
            (put parts (dc-write ctx env id (dialect-expr ctx env (at x (+ 1 j))))) 0))
        (if (= (size parts) 0) (dialect-nil) (dialect-call "progn" (join parts " "))))
      (progn
        (require (or (= (size x) 2) (= (size x) 3)) "E_ARITY: expected variable and optional delta")
        (let ((id (dialect-binding env (dialect-name (at x 1))))
              (delta (if (= (size x) 3) (dialect-expr ctx env (at x 2)) "(node \"1\")")))
          (let ((old (dialect-fresh ctx)) (step (dialect-fresh ctx)))
            (dialect-let old (dialect-call "dl-load" id)
              (dialect-let step delta (dc-guard env (dialect-binary "dl-store" id
                (dialect-call "dl-qmath" (cat4 old " " step (if (= op "incf") " \"+\"" " \"-\"")))))))))))))
(defun dialect-logical ((ctx node) (env node) (x node)) str
  (let ((all (= (head x) "and")))
    (fold (i 1 (size x)) (acc (if all (dialect-true) (dialect-nil)))
      (let ((s (if (= i 1) (dialect-many ctx env (at x (- (size x) i)))
                  (dialect-expr ctx env (at x (- (size x) i))))) (id (dialect-fresh ctx)))
        (if (= i 1) s (dialect-let id s
          (dialect-if (dialect-call "dl-truth" id) (if all acc id) (if all id acc))))))))
(defun dialect-cond ((ctx node) (env node) (x node)) str
  (fold (i 1 (size x)) (rest (dialect-nil))
    (let ((clause (at x (- (size x) i))) (id (dialect-fresh ctx)))
      (require (and (group? clause) (> (size clause) 0)) "E_SYNTAX: malformed cond clause")
      (dialect-let id (dialect-expr ctx env (at clause 0))
        (dialect-if (dialect-call "dl-truth" id)
          (if (= (size clause) 1) id (dialect-body ctx env clause 1)) rest)))))
; The iteration cursor is private. Assigning to a dolist variable cannot
; mutate the input list or alter the traversal.
(defun dialect-loop ((ctx node) (env node) (x node)) str
  (require (>= (size x) 2) "E_SYNTAX: missing iteration spec")
  (let ((spec (at x 1)) (inner (copy env)) (count (= (head x) "dotimes")))
    (require (and (group? spec) (or (= (size spec) 2) (= (size spec) 3))) "E_SYNTAX: invalid iteration spec")
    (let* ((id (dialect-bind ctx inner (at spec 0))) (lim (dialect-fresh ctx)) (cursor (dialect-fresh ctx))
           (init (dialect-expr ctx env (at spec 1))) (cur (dialect-call "at" (cat cursor " 0")))
           (base-test (if count (cat4 "(< (dl-cmp " cur " " (cat lim ") 0)")) (dialect-call "dl-truth" cur)))
           (test (if (dc-flow? env) (dialect-binary "and" (dialect-call "not" (dialect-call "dl-pending" (dc-flow env))) base-test) base-test))
           (step (if count (dialect-call "dl-add" (cat cur " (node \"1\")")) (dialect-call "dl-part" (cat cur " 1"))))
           (item (if count cur (dialect-call "dl-part" (cat cur " 0"))))
           (body (dialect-let id (dialect-call "dl-box" item) (dc-scope ctx inner x 2 (size env) (missing))))
           (done (if (= (size spec) 3)
                   (dialect-let id (dialect-call "dl-box" cur) (dc-scope ctx inner x 2 (size env) (at spec 2))) (dialect-nil))))
      (dialect-let lim init
        (dialect-let cursor (dialect-call "dl-box" (if count "(node \"0\")" lim))
          (dialect-binary "progn" (dialect-call "while" (cat4 test " " body
            (cat " " (dialect-binary "dl-store" cursor step)))) done))))))
(defun dialect-format ((ctx node) (env node) (x node)) str
  (let* ((cl (dialect-cl? ctx)) (start (if cl 2 1)))
    (require (> (size x) start) "E_ARITY: expected format string")
    (when cl (require (or (= (get x 1) "t") (= (get x 1) "nil")) "E_SYNTAX: format destination must be t or nil"))
    (let* ((fmt (dialect-expr ctx env (at x start)))
           (args (fold (i (+ 1 start) (size x)) (vs "(node \"args\")")
                   (dialect-binary "dl-append" vs (dialect-expr ctx env (at x i)))))
           (value (dialect-call "dl-format" (cat4 fmt " " args (cat " " (dialect-mode ctx))))))
      (cond ((= (head x) "message") (dialect-call "dl-message" value))
            ((and cl (= (get x 1) "t")) (dialect-call "dl-display" value))
            (else value)))))
(defun dialect-primitive ((ctx node) (x node) (args node)) str
  (let* ((op (head x)) (cl (dialect-cl? ctx)) (s (join args " ")) (mode (dialect-mode ctx)))
    (cond
      ((or (iv-math? op) (= op "min") (= op "max") (and cl (or (= op "/") (= op "gcd") (= op "lcm"))))
       (dialect-binary "dl-math" (dialect-literal op) (dc-pack args "args")))
      ((or (= op "1+") (= op "1-")) (arity x 1)
       (dialect-call "dl-qmath" (cat4 s " (node \"1\") " (dialect-literal (if (= op "1+") "+" "-")) "")))
      ((and cl (or (= op "floor") (= op "ceiling") (= op "round") (= op "truncate")))
       (require (or (= (size args) 1) (= (size args) 2)) "E_ARITY: expected one or two arguments")
       (dialect-binary "dl-quotient" (if (= (size args) 1) (cat s " (node \"1\")") s) (dialect-literal op)))
      ((and cl (or (= op "numerator") (= op "denominator"))) (arity x 1)
       (dialect-call (if (= op "numerator") "dl-num" "dl-den") s))
      ((and cl (= op "characterp")) (arity x 1)
       (dialect-call "dl-bool" (dialect-binary "=" (dialect-call "tag" s) "\"char\"")))
      ((and cl (= op "char-code")) (arity x 1) (dialect-call "dl-char-code" s))
      ((and cl (= op "ash")) (arity x 2) (dialect-call "dl-shift" s))
      ((and cl (= op "expt")) (arity x 2) (dialect-call "dl-qpow" s))
      ((= op "abs") (arity x 1) (dialect-call "dl-abs-real" s))
      ((= op "float")
       (require (or (= (size args) 1) (and cl (= (size args) 2))) "E_ARITY: float")
       (dialect-binary "dl-to-float" (get args 0)
         (if (= (size args) 2) (dialect-call "tag" (get args 1)) (dialect-literal (if cl "single" "double")))))
      ((and cl (= op "complex"))
       (require (or (= (size args) 1) (= (size args) 2)) "E_ARITY: complex")
       (dialect-call "dl-complex" (if (= (size args) 1) (cat s " (node \"0\")") s)))
      ((and cl (or (= op "realpart") (= op "imagpart") (= op "rational")))
       (arity x 1) (dialect-call (if (= op "rational") "dl-exact" (cat "dl-" op)) s))
      ((or (= op "numberp") (= op "floatp") (and cl (or (= op "rationalp") (= op "realp") (= op "complexp"))))
       (arity x 1)
       (dialect-call "dl-bool" (if (= op "complexp") (dialect-binary "=" (dialect-call "tag" s) "\"complex\"")
         (dialect-call (cond ((= op "numberp") "dl-numeric?") ((= op "floatp") "dl-float?")
                             ((= op "realp") "dl-real?") (else "dl-rational?")) s))))
      ((or (iv-compare? op) (= op "=") (= op "/="))
       (dialect-binary "dl-comparison" (dc-pack args "args") (dialect-literal op)))
      ((and cl (= op "values")) (dc-pack args "values"))
      ((and cl (= op "values-list")) (arity x 1) (dialect-binary "dl-pack" "(node \"values\")" s))
      ((or (= op "identity") (= op "copy-tree") (= op "copy-list") (= op "list-length"))
       (arity x 1) (cond ((= op "identity") s) ((= op "copy-tree") (dialect-call "dl-copy-tree" s))
                         ((= op "list-length") (dialect-call "dl-length" s)) (else (dialect-call "dl-list-copy" s))))
      ((= op "vector") (dialect-call "dl-vector" (dc-pack args "args")))
      ((= op "make-vector") (arity x 2) (dialect-call "dl-make-vector" s))
      ((or (= op "typep") (= op "cl-typep")) (arity x 2)
       (dialect-call "dl-bool" (dialect-call (if (and (iv-arity (at x 2) "quote" 1)
                (found (lookup (at ctx 6) (get (at x 2) 1)))) "dl-instance-p" "dl-typep") s)))
      ((and cl (= op "coerce")) (arity x 2) (dialect-call "dl-cast" s))
      ((and cl (= op "slot-value")) (arity x 2) (dialect-call "dl-load" (dialect-call "dl-slot" s)))
      ((and cl (= op "slot-boundp")) (arity x 2)
       (dialect-call "dl-bool" (dialect-binary "/=" (dialect-call "tag" (dialect-binary "at" (dialect-call "dl-slot" s) "0")) "\"unbound\"")))
      ((and cl (= op "class-of")) (arity x 1) (dialect-call "dl-class" (dialect-call "dl-class-of" s)))
      ((and cl (= op "class-name")) (arity x 1) (dialect-call "dl-class-name" s))
      ((and cl (= op "find-class")) (arity x 1) (dialect-call "dl-class" s))
      ((and cl (= op "no-applicable-method")) "(progn (error \"no applicable method\") (node \"nil\"))")
      ((and cl (found (lookup (at ctx 7) op))) (arity x 1)
       (dialect-call "dl-load" (dialect-binary "dl-slot" s
                   (dialect-data ctx (node "") (at (lookup (at ctx 7) op) 0) true))))
      ((or (= op "functionp") (= op "vectorp") (= op "keywordp") (= op "arrayp") (= op "sequencep"))
       (arity x 1)
       (dialect-call "dl-bool" (dialect-binary "dl-typep" s
         (dialect-data ctx (node "") (node (if (and (not cl) (= op "vectorp")) "simple-vector"
                                         (slice op 0 (- (bytes op) 1)))) true))))
      ((= op "copy-seq") (arity x 1) (dialect-call "dl-seq-copy" s))
      ((= op "symbol-name") (arity x 1) (dialect-call "dl-text" (dialect-call "dl-symbol-name" s)))
      ((and (= op "aref") (/= (size args) 2))
       (require (> (size args) 0) "E_ARITY: missing array")
       (dialect-binary "dl-array-get" (get args 0) (dc-pack (dx-tail args 1) "indices")))
      ((or (= op "aref") (= op "elt") (= op "char") (= op "schar")) (arity x 2)
       (let ((v (dialect-fresh ctx)) (idx (dialect-fresh ctx)))
         (dialect-let v (get args 0) (dialect-let idx (get args 1)
           (dialect-if (dialect-binary "=" (dialect-call "tag" v) "\"text\"")
             (dialect-call "dl-char-at" (cat4 v " " idx (cat " " mode)))
             (dialect-binary (if (= op "elt") "dl-elt" "dl-aref") v idx))))))
      ((or (= op "subseq") (= op "substring"))
       (require (or (= (size args) 2) (= (size args) 3)) "E_ARITY: invalid subsequence")
       (dialect-call "dl-subseq" (if (= (size args) 2) (cat3 s " " (dialect-nil)) s)))
      ((= op "aset") (arity x 3) (dialect-call "dl-aset" s))
      ((or (= op "member") (= op "memq") (= op "assoc") (= op "assq"))
       (arity x 2) (dialect-call "dl-member" (cat4 s " "
          (if (or cl (= op "memq") (= op "assq")) "\"eq\"" "\"equal\"")
          (if (or (= op "assoc") (= op "assq")) " true" " false"))))
      ((= op "list*") (dialect-binary "dl-tail-list" (dc-pack args "args") "true"))
      ((= op "nthcdr") (arity x 2) (dialect-call "dl-nthcdr" s))
      ((= op "last") (require (or (= (size args) 1) (= (size args) 2)) "E_ARITY: last")
       (dialect-call "dl-last" (if (= (size args) 1) (cat s " (node \"1\")") s)))
      ((or (= op "setcar") (= op "setcdr") (= op "rplaca") (= op "rplacd"))
       (arity x 2) (dialect-call "dl-mutate" (cat4 (get args 0)
          (if (or (= op "setcar") (= op "rplaca")) " 0 " " 1 ") (get args 1)
          (if (or (= op "rplaca") (= op "rplacd")) " true" " false"))))
      ((= op "eql") (arity x 2) (dialect-call "dl-bool" (dialect-call "dl-eq" s)))
      ((dc-accessor? op) (arity x 1) (dc-accessor op s))
      ((= op "expt") (arity x 2) (dialect-call "dl-expt" s))
      ((or (= op "/") (= op "mod") (and cl (= op "rem")) (and (not cl) (= op "%")))
       (arity x 2)
       (dialect-binary "dl-div" s (dialect-literal
         (cond ((= op "/") (if cl "exact" "truncate")) ((= op "mod") "mod") (else "rem")))))
      ((or (= op "zerop") (and cl (or (= op "plusp") (= op "minusp"))))
       (arity x 1) (dialect-call "dl-bool" (dialect-binary
         (cond ((= op "zerop") "=") ((= op "plusp") ">") (else "<"))
         (dialect-call "dl-qcmp" (cat s " (node \"0\")")) "0")))
      ((or (= op "null") (= op "not") (and cl (= op "endp")))
       (arity x 1) (dialect-call "dl-bool" (dialect-call "not" (dialect-call "dl-truth" s))))
      ((= op "integerp") (arity x 1)
       (dialect-call "dl-bool" (dialect-call "dl-number?" s)))
      ((or (= op "stringp") (= op "symbolp") (= op "consp") (= op "atom") (= op "listp"))
       (arity x 1) (dialect-call "dl-bool" (dialect-binary "dl-kind" s (dialect-literal op))))
      ((and (not cl) (= op "equal")) (arity x 2)
       (dialect-call "dl-bool" (dialect-call "dl-el-equal" s)))
      ((or (= op "equal") (= op "eq")) (arity x 2)
       (dialect-call "dl-bool" (dialect-call (if (= op "eq") "dl-eq" "dl-equal") s)))
      ((= op "string=") (arity x 2)
       (dialect-call "dl-bool" (dialect-binary "=" (dialect-call "dl-string" (get args 0))
                                        (dialect-call "dl-string" (get args 1)))))
      ((= op "list")
       (fold (i 0 (size args)) (tail (dialect-nil))
         (dialect-binary "dl-pair" (get args (- (- (size args) i) 1)) tail)))
      ((= op "cons") (arity x 2) (dialect-call "dl-pair" s))
      ((= op "nth") (arity x 2) (dialect-call "dl-nth" s))
      ((= op "reverse") (arity x 1) (dialect-call "dl-reverse" s))
      ((= op "append") (dialect-call "dl-concat-lists" (dc-pack args "args")))
      ((or (= op "car") (= op "cdr") (and cl (or (= op "first") (= op "rest"))))
       (arity x 1) (dialect-binary "dl-part" s (if (or (= op "car") (= op "first")) "0" "1")))
      ((= op "length") (arity x 1) (dialect-call "dl-vlength" s))
      ((and (not cl) (= op "number-to-string")) (arity x 1) (dialect-call "dl-text" (dialect-call "dl-number" s)))
      ((and (not cl) (= op "concat"))
       (dialect-call "dl-text" (fold (i 0 (size args)) (acc "\"\"")
         (dialect-binary "cat" acc (dialect-call "dl-string" (get args i))))))
      ((or (= op "print") (= op "princ") (= op "prin1"))
       (arity x 1) (dialect-call "dl-output" (cat4 s " " mode (cat " " (dialect-literal op)))))
      ((= op "terpri") (arity x 0) (dialect-binary "progn" "(write \"\\n\")" (if cl (dialect-nil) (dialect-true))))
      (else (error (cat4 "E_NAME: unsupported " (tag ctx) " function " op)) ""))))
; A declared special variable travels as a hidden box argument. A let
; binding of that name temporarily replaces the box seen by callees.
(defun dialect-invoke ((ctx node) (env node) (x node) (args node)) str
  (let ((fn (lookup (at ctx 1) (head x))) (local (lookup env (cat "fn:" (head x)))))
    (cond
      ((found local) (dialect-binary "dl-invoke" (dialect-call "dl-load" (get local 0)) (dc-pack args "args")))
      ((> (size fn) 3) (dc-packed-invoke ctx env fn (dc-pack args "args")))
      ((found fn)
      (progn
        (arity x (pos (at fn 1)))
        (each (at ctx 2) (lambda ((g node)) unit (put args (dialect-binding env (tag g)))))
        (dialect-call (get fn 0) (join args " "))))
      (else (dialect-primitive ctx x args)))))
(defun dialect-expr ((ctx node) (env node) (x node)) str
  (let ((v (dialect-many ctx env x)))
    (if (and (dialect-cl? ctx) (group? x)) (dialect-call "dl-primary" v) v)))
(defun dialect-many ((ctx node) (env node) (x node)) str
  ; In a mixed expression (e.g. a format argument) cross back into the
  ; boxed representation only at the boundary of a closed numeric call.
  (let ((v (if (and (found (at ctx 3)) (not (found (lookup env (cat "fn:" (head x)))))
                    (found (lookup (at ctx 1) (head x))))
             (dt-infer (at ctx 3) (node "") x) (missing))))
    (cond ((= (tag v) "i64") (dialect-call "node" (dialect-call "decimal" (repl-text (at v 0)))))
          ((= (tag v) "bool") (dialect-call "dl-bool" (repl-text (at v 0))))
          (else (dc-guard env (dialect-boxed ctx env x))))))
(defun dialect-boxed ((ctx node) (env node) (x node)) str
  (let ((op (head x)) (cl (dialect-cl? ctx)))
    (cond
      ((or (not (group? x)) (= (size x) 0) (= op "vector-literal") (= op "complex-literal")) (dialect-data ctx env x false))
      ((or (= op "catch") (and cl (= op "block"))) (dc-land ctx env x))
      ((or (= op "throw") (and cl (or (= op "return") (= op "return-from")))) (dc-exit ctx env x))
      ((and cl (= op "tagbody")) (dc-tagbody ctx env x))
      ((and cl (= op "go"))
       (arity x 1)
       (dialect-call "dl-raise" (cat4 (dc-flow env) " " (dialect-binding env (cat "#go:" (get x 1)))
          (cat3 " (node " (dialect-literal (dialect-binding env (cat "#pc:" (get x 1)))) ") \"go\""))))
      ((= op "unwind-protect") (dc-protect ctx env x))
      ((or (= op "ignore-errors") (and cl (= op "handler-case")) (and (not cl) (= op "condition-case")))
       (dc-handler ctx env x))
      ((= op "error")
       (require (> (size x) 1) "E_ARITY: expected error message")
       (dialect-call "dl-raise" (cat4 (dc-flow env) " (node \"simple-error\") "
                  (dialect-expr ctx env (at x 1)) " \"error\"")))
      ((= op "random") (arity x 1)
       (dialect-binary "dl-random" (dialect-binding env "#random") (dialect-expr ctx env (at x 1))))
      ((and cl (= op "psetq"))
       (require (= (rem (size x) 2) 1) "E_ARITY: expected variable/value pairs")
       (let ((parts (node "")) (writes (node "")))
         (fold (i 0 (/ (size x) 2)) (k 0)
           (let* ((j (+ 1 (* 2 i))) (id (dialect-binding env (dialect-name (at x j)))) (tmp (dialect-fresh ctx)))
             (put parts (dialect-call tmp (dialect-expr ctx env (at x (+ 1 j)))))
             (put writes (dialect-binary "dl-store" id tmp)) 0))
         (put writes (dialect-nil))
         (dialect-binary "let*" (cat3 "(" (join parts " ") ")") (dc-guard env (dialect-call "progn" (join writes " "))))))
      ((= op "lambda") (dc-closure ctx env x))
      ((= op "function") (arity x 1) (dc-function ctx env x))
      ((and (= op "(") (= (head (at x 0)) "lambda"))
       (dc-apply ctx env (fold (i 0 (size x)) (call (one "(" (node "funcall"))) (add call (at x i)))))
      ((and cl (or (= op "flet") (= op "labels"))) (dc-flet ctx env x))
      ((and cl (= op "multiple-value-list")) (arity x 1)
       (dialect-binary "dl-suffix" (dialect-call "dl-values" (dialect-many ctx env (at x 1))) "0"))
      ((and cl (or (= op "multiple-value-bind") (= op "multiple-value-setq"))) (dc-mv-bind ctx env x))
      ((and cl (= op "nth-value")) (arity x 2)
       (let ((n (dialect-fresh ctx)))
         (dialect-let n (dialect-call "integer" (dialect-call "dl-number" (dialect-expr ctx env (at x 1))))
           (dialect-binary "dl-get" (dialect-call "dl-values" (dialect-many ctx env (at x 2))) n))))
      ((or (= op "prog1") (and cl (or (= op "prog2") (= op "multiple-value-prog1"))))
       (let ((i (if (= op "prog2") 2 1)) (id (dialect-fresh ctx)))
         (require (> (size x) i) "E_ARITY: missing result form")
         (dialect-binary "progn" (if (= i 1) (dialect-nil) (dialect-expr ctx env (at x 1)))
           (dialect-let id (if (= op "multiple-value-prog1") (dialect-many ctx env (at x i)) (dialect-expr ctx env (at x i)))
             (dialect-binary "progn" (dialect-body ctx env x (+ i 1)) id)))))
      ((= op "setf") (dc-setf ctx env x))
      ((and cl (or (= op "make-array") (= op "make-list"))) (dc-array ctx env x))
      ((and cl (= op "make-instance")) (dc-construct ctx env x))
      ((or (and cl (= op "loop")) (and (not cl) (= op "cl-loop"))) (dialect-many ctx env (dx-loop x)))
      ((or (= op "defmacro") (= op "defun")
           (= op "declare") (= op "interactive") (= op "in-package")
           (= op "quasiquote") (= op "unquote") (= op "eval") (= op "require") (= op "provide"))
       (error (cat4 "E_SYNTAX: unsupported " (tag ctx) " form " op)) "")
      ((= op "quote") (arity x 1) (dialect-data ctx env (at x 1) true))
      ((= op "progn") (dialect-body ctx env x 1))
      ((= op "locally") (dc-scope ctx env x 1 (size env) (missing)))
      ((or (= op "push") (= op "pop")) (dc-stack-op ctx env x))
      ((and (= op "symbol-value") (iv-arity x op 1) (iv-arity (at x 1) "quote" 1))
       (let* ((name (get (at x 1) 1)) (g (lookup (at ctx 2) name)))
         (dialect-call "dl-load" (if (found g) (dialect-binding env name)
           (dialect-binary "dl-special" (dialect-binding env "#state") (dialect-literal name))))))
      ((= op "if")
       (require (and (>= (size x) 3) (or (not cl) (<= (size x) 4))) "E_ARITY: invalid if")
       (dialect-if (dialect-call "dl-truth" (dialect-expr ctx env (at x 1)))
                   (dialect-many ctx env (at x 2)) (dialect-body ctx env x 3)))
      ((or (= op "when") (= op "unless") (and (not cl) (= op "while")))
       (require (>= (size x) 2) "E_ARITY: missing condition")
       (let ((test (dialect-call "dl-truth" (dialect-expr ctx env (at x 1)))) (body (dialect-body ctx env x 2)))
         (if (= op "while") (dialect-binary "progn" (dialect-binary "while" test body) (dialect-nil))
           (dialect-if (if (= op "when") test (dialect-call "not" test)) body (dialect-nil)))))
      ((or (= op "dotimes") (= op "dolist"))
       (if (and cl (dc-flow? env))
         (let* ((id (dialect-fresh ctx)) (inner (add (copy env) (one "#block:nil" (node id)))))
           (dialect-let id "(node \"target\")" (dialect-call "dl-land"
             (cat4 (dc-flow env) " " id (cat " \"return\" " (dialect-loop ctx inner x))))))
         (dialect-loop ctx env x)))
      ((or (= op "let") (= op "let*")) (dialect-locals ctx env x))
      ((or (= op "setq") (and cl (or (= op "incf") (= op "decf")))) (dialect-assign ctx env x))
      ((or (= op "and") (= op "or")) (dialect-logical ctx env x))
      ((= op "cond") (dialect-cond ctx env x))
      ((= op "mapcar") (dc-map ctx env x))
      ((or (= op "funcall") (= op "apply") (and cl (= op "multiple-value-call")))
       (require (>= (size x) 2) "E_ARITY: missing function") (dc-apply ctx env x))
      ((or (= op "format") (and (not cl) (= op "message"))) (dialect-format ctx env x))
      (else
       (let ((args (node "")) (bindings (node "")))
         (fold (i 1 (size x)) (n 0)
           (let ((v (dialect-expr ctx env (at x i))))
             (if (dc-flow? env)
               (let ((id (dialect-fresh ctx)))
                 (put args id) (put bindings (dialect-call id v)))
               (put args v)) 0))
         (let ((expr (dialect-invoke ctx env x args)))
           (if (= (size bindings) 0) expr
             (dialect-binary "let*" (cat3 "(" (join bindings " ") ")") (dc-guard env expr)))))))))
(defun dialect-function ((ctx node) (x node)) str
  (let* ((env (copy (at ctx 2))) (seen (node "")) (ps (node "")) (bindings (node "")) (fn (lookup (at ctx 1) (get x 1)))
         (start (if (and (> (size x) 4) (= (get x 3) "\"")) 4 3)))
    (each (at x 2) (lambda ((p node)) unit
      (require (not (found (lookup seen (tag p)))) "E_SYNTAX: duplicate parameter")
      (put seen (tag p))
      (let ((id (dialect-bind ctx env p)) (param (dialect-fresh ctx)))
        (put ps (dialect-call param "node"))
        (put bindings (dialect-call id (dialect-call "dl-box" param))))))
    (each (at ctx 2) (lambda ((g node)) unit (put ps (dialect-call (get g 0) "node"))))
    (cat4 "(defun " (get fn 0) (cat3 " (" (join ps " ") ") node\n  ")
      (cat (dialect-binary "let" (cat3 "(" (join bindings " ") ")")
             (dc-block-body ctx env x start (size (at ctx 2)) (get x 1))) ")"))))
; Resolve helper dependencies at translation time. Native executables neither
; read the original source nor require the compiler or an external Lisp.
(defun dialect-mark ((x node) (helpers node) (used node)) unit
  (when (group? x)
    (let* ((op (head x)) (def (named-lookup helpers op)))
      (when (and (found def) (not (found (named-lookup used op))))
        (put (name-bucket used op) op) (dialect-mark (at def 0) helpers used)))
    (each x (lambda ((child node)) unit (dialect-mark child helpers used)))))
(defun dialect-global? ((ctx node) (op str)) bool
  (or (= op "defvar") (and (dialect-cl? ctx) (= op "defparameter"))))
(defun dialect-link ((output node) (generated node) (script node) (boxes node)) str
  (let ((helpers (node "")) (used (name-index (node ""))) (prelude (node ""))
        (body (cond ((= (size script) 0) (join output "\n"))
                    ((= (size boxes) 0) (join script "\n"))
                    (else (dialect-binary "let" (cat3 "(" (join boxes " ") ")") (join script "\n"))))))
    ; A function can have typed and dynamic callers in the same program.
    ; Link just the reachable versions. Keep declaration-only files intact.
    (unless (= (tag script) "typed")
      (when (> (size script) 0)
        (each (read-all (join output "\n")) (lambda ((f node)) unit (push! helpers (one (get f 1) f)))))
      (each (read-all (dialect-runtime)) (lambda ((f node)) unit (push! helpers (one (get f 1) f)))))
    (each generated (lambda ((f node)) unit (push! helpers (one (get f 1) f))))
    (dialect-mark (read-all body) (name-index helpers) used)
    (each helpers (lambda ((h node)) unit
      (when (found (named-lookup used (tag h))) (put prelude (repl-text (at h 0))))))
    (cat3 (join prelude "\n") "\n" body)))
(defun dialect-translate ((src str) (lang str) (json bool)) str
  (let* ((p (one "0" (node lang))) (defs (node "")) (globals (node ""))
         (ctx (add (two lang (node "0") defs) globals)) (script (node "")) (boxes (node ""))
         (lines (node "")) (output (node "")) (previous (node "0")) (line (node "1"))
         (roots (node "")) (generated (node "")) (macros (one lang (node "100000"))))
    (push! ctx (missing)) (push! ctx (share generated)) (push! ctx (node ""))
    (push! ctx (node "")) (push! ctx (node "")) (push! ctx (node "")) (push! ctx (dp-init))
    (when (begins src "#!") (move p (scan src 0 true)))
    (while (< (skip src (pos p)) (bytes src))
      (let ((i (skip src (pos p))))
        (move line (fold (j (pos previous) i) (n (pos line)) (if (= (byte-at src j) 10) (+ n 1) n)))
        (move previous i) (diagnostic-at "" (pos line) json)
        (let* ((raw (read-one src p 0))
               (original (if (dialect-cl? ctx) (dp-form (at ctx 9) raw) raw))
               (x (if (= (head original) "defmacro")
                     (progn (dx-macro macros original 1) (missing))
                     (if (or (> (size macros) 1) (dt-uses original "macrolet")
                             (dt-uses original (if (dialect-cl? ctx) "loop" "cl-loop")))
                       (dx-expand macros original 0) original))))
          (when (and (dialect-cl? ctx) (= (head x) "defconstant")) (set-at! x 0 (node "defparameter")))
          (when (dialect-global? ctx (head x))
            (require (or (= (size x) 3) (and (= (size x) 4) (= (get x 3) "\"")))
                     "E_SYNTAX: expected initialized variable")
            (require (not (found (lookup globals (get x 1)))) "E_NAME: duplicate global")
            (put boxes (dialect-call (dialect-bind ctx globals (at x 1)) "(dl-box (node \"unbound\"))")))
          (when (= (head x) "defun")
            (require (and (>= (size x) 4) (group? (at x 2))) "E_SYNTAX: malformed defun")
            (let ((name (dialect-name (at x 1))))
              (require (not (found (lookup defs name))) (cat "E_NAME: duplicate function " name))
              (let ((fn (add (two name (node (cat3 "user-" (decimal (size defs)) "-fn"))
                            (node (decimal (size (at x 2))))) x)))
                (when (dc-flex? (at x 2)) (put fn "variadic"))
                (push! defs fn))))
          (cond ((and (dialect-cl? ctx) (= (head x) "defclass")) (dc-class-decl ctx x))
                ((and (dialect-cl? ctx) (= (head x) "defmethod")) (dc-method ctx x))
                ((and (dialect-cl? ctx) (= (head x) "defgeneric"))
                 (require (and (= (size x) 3) (group? (at x 2))) "E_METHOD: unsupported generic declaration"))
                (else (when (found x) (push! lines (one (tag line) x))))))))
    (each (at ctx 8) (lambda ((g node)) unit
      (let ((d (dc-generic g)))
        (require (not (found (lookup defs (tag g)))) "E_NAME: duplicate generic")
        (push! defs (add (two (tag g) (node (dialect-fresh ctx)) (iv-num (size (at d 2)))) d))
        (push! lines (one "1" d)))))
    (when (and (dialect-cl? ctx) (fold (i 0 (size lines)) (has false)
                  (or has (dt-uses (at (at lines i) 0) "declare") (dt-uses (at (at lines i) 0) "symbol-value"))))
      (push! globals (one "#state" (node "dynstate")))
      (put boxes "(dynstate (dl-box (node \"empty\")))"))
    (when (fold (i 0 (size lines)) (has false) (or has (dt-uses (at (at lines i) 0) "random")))
      (push! globals (one "#random" (node "rng")))
      (put boxes "(rng (dl-random-state))"))
    (when (fold (i 0 (size lines)) (has false) (or has (dc-control? (at (at lines i) 0))))
      (push! globals (one "#flow" (node "transfer")))
      (put boxes "(transfer (dl-box (node \"nil\")))"))
    (each lines (lambda ((entry node)) unit
      (diagnostic-at "" (pos entry) json)
      (let ((x (at entry 0)))
        (cond ((= (head x) "defun")
               (let ((fn (lookup defs (get x 1))))
                 (put output (if (> (size fn) 3) (dc-flex-function ctx x (get fn 0)) (dialect-function ctx x)))))
              ((dialect-global? ctx (head x))
               (put script (dialect-binary "dl-store" (dialect-binding globals (get x 1))
                             (dialect-expr ctx globals (at x 2)))))
              (else (push! roots entry) (put script (dialect-expr ctx globals x)))))))
    ; All forms, including forward references, have been validated. Dynamic
    ; special bindings need their original hidden arguments and boxes.
    (when (and (= (size globals) 0) (> (size roots) 0))
      (let ((types (dt-context defs generated lang)))
        (set-tag! script "typed")
        (set-at! ctx 3 (share types))
        (fold (i 0 (size roots)) (n 0)
          (let* ((entry (at roots i)) (x (at entry 0)))
            (diagnostic-at "" (pos entry) json)
            (let ((v (dt-statement types (node "") x)))
              (if (found v) (set-at! script i (node (repl-text (at v 0))))
                (progn
                  (set-tag! script "mixed")
                  (when (and (> (size defs) 0) (= (size (at ctx 5)) 0))
                    (set-at! script i (node (dialect-expr ctx globals x))))))) 0))))
    (when (and (dc-flow? globals) (> (size script) 0)) (put script "(dl-finish transfer)"))
    (when (> (size (at ctx 5)) 0) (push! generated (dc-dispatch ctx)))
    (dialect-link output generated script boxes)))
(defun dialect-suffix ((s str) (ext str)) bool
  (and (>= (bytes s) (bytes ext)) (= (slice s (- (bytes s) (bytes ext)) (bytes s)) ext)))
(defun dialect-select ((flag str) (path str)) str
  (cond ((= flag "cl") "common-lisp") ((= flag "emacs-lisp") "elisp")
        ((/= flag "") flag)
        ((dialect-suffix path ".el") "elisp")
        ((dialect-suffix path ".cl") "common-lisp")
        (else "lispect")))
; Specialize closed calls from their actual argument ranges. A value holds
; its typed AST, inclusive integer bounds and (for lists) maximum length.
; Missing means that the original dynamic translation must be retained.
(defun dt-int ((code node) (lo i64) (hi i64)) node
  (add (two "i64" code (iv-num lo)) (iv-num hi)))
(defun dt-constant ((n i64)) node (dt-int (iv-num n) n n))
(defun dt-lo ((v node)) i64 (pos (at v 1)))
(defun dt-hi ((v node)) i64 (pos (at v 2)))
(defun dt-length ((v node)) i64 (pos (at v 3)))
(defun dt-list ((code node) (elem node) (n i64)) node
  (add (add (two "list" code (at elem 1)) (at elem 2)) (iv-num n)))
(defun dt-code ((v node) (code node)) node
  ; A producer is local to its binding. Never transfer it across a call.
  (if (= (tag v) "list") (dt-list code v (dt-length v))
    (let ((out (copy v))) (set-at! out 0 code) out)))
(defun dt-var ((env node) (name str)) node
  (let ((b (lookup env name))) (if (found b) (at b 0) (missing))))
(defun dt-both-int ((a node) (b node)) bool (and (= (tag a) "i64") (= (tag b) "i64")))
(defun dt-min ((a i64) (b i64)) i64 (if (< a b) a b))
(defun dt-max ((a i64) (b i64)) i64 (if (> a b) a b))
(defun dt-merge ((a node) (b node) (code node)) node
  (cond ((dt-both-int a b) (dt-int code (dt-min (dt-lo a) (dt-lo b)) (dt-max (dt-hi a) (dt-hi b))))
        ((and (= (tag a) "bool") (= (tag b) "bool")) (one "bool" code))
        (else (missing))))
; Check each endpoint before using wrapped machine arithmetic as a bound.
; In particular min-i64 / -1 wraps, so test that product separately.
(defun dt-add-ok ((a i64) (b i64)) bool
  (or (/= (< a 0) (< b 0)) (= (< a 0) (< (+ a b) 0))))
(defun dt-sub-ok ((a i64) (b i64)) bool
  (or (= (< a 0) (< b 0)) (= (< a 0) (< (- a b) 0))))
(defun dt-mul-ok ((a i64) (b i64)) bool
  (or (= a 0) (and (not (and (= a -1) (= b -9223372036854775808))) (= (/ (* a b) a) b))))
(defun dt-arith ((op str) (a node) (b node)) node
  (if (not (dt-both-int a b)) (missing)
    (let ((l (dt-lo a)) (h (dt-hi a)) (u (dt-lo b)) (v (dt-hi b))
          (code (iv-bin op (at a 0) (at b 0))))
      (cond ((= op "+") (if (and (dt-add-ok l u) (dt-add-ok h v))
                          (dt-int code (+ l u) (+ h v)) (missing)))
            ((= op "-") (if (and (dt-sub-ok l v) (dt-sub-ok h u))
                          (dt-int code (- l v) (- h u)) (missing)))
            ((and (= op "*") (dt-mul-ok l u) (dt-mul-ok l v) (dt-mul-ok h u) (dt-mul-ok h v))
             (dt-int code (dt-min (dt-min (* l u) (* l v)) (dt-min (* h u) (* h v)))
                          (dt-max (dt-max (* l u) (* l v)) (dt-max (* h u) (* h v)))))
            (else (missing))))))
(defun dt-cons ((a node) (b node)) node
  (if (and (= (tag a) "i64") (= (tag b) "list") (< (dt-length b) 9223372036854775807))
    (dt-list (iv-bin "cons" (at a 0) (at b 0))
      (if (= (dt-length b) 0) a (dt-int (missing) (dt-min (dt-lo a) (dt-lo b)) (dt-max (dt-hi a) (dt-hi b))))
      (+ 1 (dt-length b))) (missing)))
(defun dt-primitive ((op str) (args node)) node
  (let ((n (size args)) (a (if (> (size args) 0) (at args 0) (missing)))
        (b (if (> (size args) 1) (at args 1) (missing))))
    (cond
      ((and (iv-math? op) (>= n 2))
       (fold (i 1 n) (v a) (dt-arith op v (at args i))))
      ((and (= n 1) (= op "-")) (dt-arith "-" (dt-constant 0) a))
      ((and (= n 1) (or (= op "1+") (= op "1-")))
       (dt-arith (if (= op "1+") "+" "-") a (dt-constant 1)))
      ((and (= n 2) (or (iv-compare? op) (= op "=") (= op "/=")) (dt-both-int a b))
       (one "bool" (iv-bin op (at a 0) (at b 0))))
      ((and (= n 1) (= op "zerop") (= (tag a) "i64"))
       (one "bool" (iv-bin "=" (at a 0) (iv-num 0))))
      ((and (= n 1) (= op "not") (= (tag a) "bool")) (one "bool" (iv-binding "not" (at a 0))))
      ((and (= n 2) (= op "cons")) (dt-cons a b))
      ((= op "list")
       (fold (i 0 n) (v (dt-list (node "nil") (dt-constant 0) 0))
         (dt-cons (at args (- (- n 1) i)) v)))
      ((and (= n 1) (= op "length") (= (tag a) "list"))
       (dt-int (iv-binding "length" (at a 0)) 0 (dt-length a)))
      (else (missing)))))

; State: fresh name counter, definitions, generated functions, active
; calls, dialect, work budget and a cache keyed by abstract arguments.
(defun dt-context ((defs node) (generated node) (lang str)) node
  (let ((c (two "0" defs generated)))
    (push! c (node "")) (put c lang) (put c "20000") (push! c (node "")) c))
(defun dt-id ((c node)) node
  (move c (+ 1 (pos c))) (node (cat "local-" (tag c))))
(defun dt-uses ((x node) (op str)) bool
  (and (group? x) (or (= (head x) op)
    (fold (i 0 (size x)) (yes false) (or yes (dt-uses (at x i) op))))))
(defun dt-def ((name node) (params node) (v node)) node
  (add (add (add (two "(" (node "defun") name) params) (node (tag v))) (at v 0)))
(defun dt-call-code ((name node) (args node)) node
  (fold (i 0 (size args)) (call (one "(" name)) (add call (at (at args i) 0))))
; For a guarded descending recursion, prove a result interval for each
; prefix [0,k]. Back edges must land in a previously established prefix.
; Emit one recursive function with its original guard, never an unrolled tree.
(defun dt-cutoff ((test node) (param str)) i64
  (cond ((and (iv-arity test "zerop" 1) (= (get test 1) param)) 1)
        ((and (= (size test) 3) (group? test) (= (get test 1) param) (integer? (get test 2)))
         (let ((k (integer (get test 2))))
           (cond ((= (head test) "<") k) ((= (head test) "<=") (+ k 1))
                 ((and (= (head test) "=") (= k 0)) 1) (else 0))))
        (else 0)))
(defun dt-recursive ((c node) (env node) (edge node) (body node) (param str)) node
  (let* ((argval (dt-var env param)) (table (at edge 1))
         (cut (if (iv-arity body "if" 3) (dt-cutoff (at body 1) param) 0)))
    (if (or (/= (tag argval) "i64") (< (dt-lo argval) 0) (> (dt-hi argval) 128)
            (<= cut 0) (> cut 128) (found (lookup (at c 0) (head (at body 1))))) (missing)
      (let* ((id (at argval 0)) (test (dt-infer c env (at body 1)))
             (base-env (add (copy env) (one param (dt-int id 0 (- cut 1)))))
             (base (dt-infer c base-env (at body 2))))
        (cond ((or (/= (tag base) "i64") (/= (tag test) "bool")) (missing))
              ((< (dt-hi argval) cut) base)
              (else
            (fold (i 0 cut) (n 0) (push! table (share base)) 0)
            (fold (k cut (+ (dt-hi argval) 1)) (v (share base))
              (if (not (found v)) (missing)
                (let* ((inner (add (copy env) (one param (dt-int id cut k))))
                       (step (dt-infer c inner (at body 3))))
                  (if (/= (tag step) "i64") (missing)
                    (let ((next (dt-merge base step (iv-if (at test 0) (at base 0) (at step 0)))))
                      (push! table (share next)) next)))))))))))
(defun dt-specialize ((c node) (fn node) (args node)) node
  (let* ((d (at fn 2)) (ps (at d 2)) (start (if (and (> (size d) 4) (= (get d 3) "\"")) 4 3))
         (env (node "")) (params (node "(")) (active (at c 2))
         (id (node (cat4 "typed-" (tag (dt-id c)) "-" (get fn 0))))
         (edge (two (tag fn) id (node ""))))
    (fold (i 0 (size ps)) (n 0)
      (let ((p (dt-id c)) (a (at args i)))
        (push! env (one (get ps i) (dt-code a p)))
        (push! params (two "(" p (node (tag a)))) 0))
    (set-at! c 2 (add (copy active) edge))
    (let* ((body (at d start))
           (v (if (and (= (size ps) 1) (= (size d) (+ start 1)) (dt-uses body (tag fn)))
                (dt-recursive c env edge body (get ps 0))
                (dt-seq c env d start false))))
      (set-at! c 2 active)
      (if (not (found v)) (missing)
        (progn (push! (at c 1) (dt-def id params v))
               (dt-code v (dt-call-code id args)))))))
(defun dt-instance ((c node) (fn node) (args node)) node
  (let* ((key (fold (i 0 (size args)) (s (tag fn))
                (let ((a (at args i)))
                  (fold (j 1 (size a)) (k (cat3 s ":" (tag a))) (cat3 k ":" (get a j))))))
         (cache (at c 5)) (entry (lookup cache key)))
    (if (found entry)
      (let ((v (at entry 0))) (dt-code v (dt-call-code (at (at v 0) 0) args)))
      (let ((v (dt-specialize c fn args)))
        (when (found v) (push! cache (one key v))) v))))
(defun dt-invoke ((c node) (op str) (args node)) node
  (let* ((fn (lookup (at c 0) op)) (stack (at c 2)) (edge (lookup stack op)))
    (cond ((not (found fn)) (dt-primitive op args))
          ((> (size fn) 3) (missing))
          ((/= (pos (at fn 1)) (size args)) (missing))
          ((found edge)
           (if (and (same-node? edge (at stack (- (size stack) 1))) (= (size args) 1)
                    (= (get args 0) "i64") (>= (dt-lo (at args 0)) 0)
                    (< (dt-hi (at args 0)) (size (at edge 1))))
             (dt-code (at (at edge 1) (dt-hi (at args 0))) (dt-call-code (at edge 0) args))
             (missing)))
          ((>= (size stack) 16) (missing))
          (else (dt-instance c fn args)))))

; Summarize every prefix of a reduction, including zero iterations.
(defun dt-reduce-range ((op str) (seed node) (delta node) (count i64)) node
  (cond
    ((and (= op "cons") (= (tag seed) "list") (= (tag delta) "i64")
          (dt-add-ok (dt-length seed) count))
     (let ((v (dt-cons delta seed)))
       (if (found v) (dt-list (missing) v (+ (dt-length seed) count)) (missing))))
    ((and (or (= op "+") (= op "-")) (dt-both-int seed delta))
     (dt-arith op seed (dt-arith "*" (dt-int (missing) 0 count) delta)))
    (else (missing))))
; Normalize a single accumulator assignment. Hiding the old binding while
; inferring the delta rejects dependencies other than the explicit carry.
(defun dt-update ((c node) (step node)) node
  (let ((op (head step)))
    (cond
      ((iv-arity step "setq" 2)
       (let ((name (get step 1)) (rhs (at step 2)))
         (if (or (not (group? rhs)) (/= (size rhs) 3) (found (lookup (at c 0) (head rhs)))) (missing)
           (cond ((and (or (= (head rhs) "+") (= (head rhs) "-")) (= (get rhs 1) name))
                  (two name (at rhs 0) (at rhs 2)))
                 ((and (or (= (head rhs) "+") (= (head rhs) "cons")) (= (get rhs 2) name))
                  (two name (at rhs 0) (at rhs 1)))
                 (else (missing))))))
      ((and (= (get c 3) "common-lisp") (or (= op "incf") (= op "decf"))
            (or (= (size step) 2) (= (size step) 3)))
       (two (get step 1) (node (if (= op "incf") "+" "-")) (if (= (size step) 2) (iv-num 1) (at step 2))))
      (else (missing)))))
(defun dt-combine ((op str) (acc node) (value node)) node
  (if (= op "cons") (iv-bin op value acc) (iv-bin op acc value)))
(defun dt-counted ((c node) (env node) (spec node) (update node) (seed node)) node
  (let ((limit (dt-infer c env (at spec 1))) (idx (dt-id c)) (acc (dt-id c)) (op (get update 0)))
    (if (/= (tag limit) "i64") (missing)
      (let* ((n (dt-max 0 (dt-hi limit))) (inner (copy env))
             (item (dt-int idx 0 (dt-max 0 (- n 1)))))
        (push! inner (one (tag update) (missing)))
        (push! inner (one (head spec) item))
        (let* ((delta (dt-infer c inner (at update 1)))
               (v (dt-reduce-range op seed delta n)))
          (if (not (found v)) (missing)
            (let* ((range (add (two "(" idx (iv-num 0)) (at limit 0)))
                   (code (add (iv-bin "fold" range (two "(" acc (at seed 0)))
                              (dt-combine op acc (at delta 0))))
                   (out (dt-code v code)))
              (when (and (= op "cons") (= (dt-length seed) 0))
                (push! out (two "producer" range (at delta 0))))
              out)))))))
; Fuse a pure unary map into the consumer without reordering elements.
; Only the item is in scope in the generated helper. Free variables or
; effects in the callback make this plan ineligible.
(defun dt-map-item ((c node) (f node) (item node)) node
  (let* ((ref (or (iv-arity f "function" 1) (iv-arity f "quote" 1))) (fn (if ref (at f 1) f)))
    (cond ((and ref (not (group? fn))) (dt-invoke c (tag fn) (one "" item)))
          ((and (iv-arity fn "lambda" 2) (group? (at fn 1)) (= (size (at fn 1)) 1))
           (dt-infer c (one "" (one (get (at fn 1) 0) item)) (at fn 2)))
          (else (missing)))))
(defun dt-each ((c node) (env node) (spec node) (update node) (seed node)) node
  (let* ((src (at spec 1)) (map (iv-arity src "mapcar" 2))
         (xs (dt-infer c env (if map (at src 2) src))) (op (get update 0)))
    (if (or (/= (tag xs) "list") (/= (tag seed) "i64")) (missing)
      (let* ((fn (dt-id c)) (rest (dt-id c)) (acc (dt-id c))
             (stream (= (size xs) 5))
             (head-val (dt-int (if stream rest (iv-binding "car" rest)) (dt-lo xs) (dt-hi xs)))
             (item (if map (dt-map-item c (at src 1) head-val) head-val))
             (delta (dt-infer c (one "" (one (head spec) item)) (at update 1)))
             (v (dt-reduce-range op seed delta (dt-length xs))))
        (cond
          ((or (not (found item)) (not (found v))) (missing))
          ; Prepending reverses traversal. For a pure addition/subtraction
          ; reduction the result is order independent, and dt-reduce-range
          ; has checked every prefix in either order. Evaluate each producer
          ; element once and skip allocating the temporary list.
          (stream
           (let* ((producer (at xs 4))
                  (binding (one "(" (two "(" rest (at producer 1))))
                  (step (iv-bin "let" binding (dt-combine op acc (at delta 0)))))
             (dt-code v (add (iv-bin "fold" (at producer 0) (two "(" acc (at seed 0))) step))))
          (else
          (let* ((params (two "(" (two "(" rest (node "list")) (two "(" acc (node "i64"))))
                 (step (iv-bin (tag fn) (iv-binding "cdr" rest) (dt-combine op acc (at delta 0))))
                 (body (iv-if (iv-binding "endp" rest) acc step)))
            (push! (at c 1) (dt-def fn params (dt-code v body)))
            (dt-code v (iv-bin (tag fn) (at xs 0) (at seed 0))))))))))
(defun dt-loop ((c node) (env node) (x node) (update node)) node
  (let* ((spec (at x 1)) (seed (dt-var env (tag update))))
    (cond ((or (not (found seed)) (= (head spec) (tag update))) (missing))
          ((= (head x) "dotimes") (dt-counted c env spec update seed))
          (else (dt-each c env spec update seed)))))
(defun dt-locals ((c node) (env node) (x node) (discard bool)) node
  (let* ((inner (copy env)) (pairs (at x 1)) (bindings (node "("))
         (ok (fold (i 0 (size pairs)) (valid true)
           (let* ((p (at pairs i)) (name (if (group? p) (head p) (tag p)))
                  (rhs (if (= (size p) 2) (at p 1) (node "nil")))
                  (v (dt-infer c (if (= (head x) "let") env inner) rhs)) (id (dt-id c)))
             (when (found v)
               (push! inner (one name (dt-code v id)))
               (push! bindings (two "(" id (at v 0))))
             (and valid (found v))))))
    (if (not ok) (missing)
      (let ((v (dt-seq c inner x 2 discard)))
        (if (not (found v)) (missing)
          (dt-code v (iv-bin (head x) bindings (at v 0))))))))
(defun dt-infer ((c node) (env node) (x node)) node
  (let ((op (head x)) (s (tag x)) (budget (at c 4)))
    (move budget (- (pos budget) 1))
    (cond
      ((< (pos budget) 0) (missing))
      ((and (dialect-digits? s) (integer? s)) (dt-constant (integer s)))
      ((or (= s "nil") (and (group? x) (= (size x) 0))) (dt-list (node "nil") (dt-constant 0) 0))
      ((= s "t") (one "bool" (node "true")))
      ((not (group? x)) (dt-var env s))
      ((or (= op "let") (= op "let*")) (dt-locals c env x false))
      ((iv-arity x "if" 3)
       (let ((test (dt-infer c env (at x 1))) (a (dt-infer c env (at x 2))) (b (dt-infer c env (at x 3))))
         (if (and (= (tag test) "bool") (found a) (found b))
           (dt-merge a b (iv-if (at test 0) (at a 0) (at b 0))) (missing))))
      ((and (iv-arity x "quote" 1) (group? (at x 1)))
       (let ((items (at x 1)))
         (fold (i 0 (size items)) (v (dt-list (node "nil") (dt-constant 0) 0))
           (let ((a (get items (- (- (size items) 1) i))))
             (if (integer? a) (dt-cons (dt-constant (integer a)) v) (missing))))))
      ((or (iv-math? op) (iv-compare? op) (= op "=") (= op "/=") (= op "zerop")
           (= op "1+") (= op "1-") (= op "not") (= op "cons") (= op "list")
           (= op "length") (found (lookup (at c 0) op)))
        (let* ((args (node ""))
               (ok (fold (i 1 (size x)) (valid true)
                     (and valid (let ((v (dt-infer c env (at x i)))) (push! args (share v)) (found v))))))
          (if ok (dt-invoke c op args) (missing))))
      (else (missing)))))
; Statements with observable effects are allowed only in discarded-value
; positions. In a value context print/princ must return their argument.
(defun dt-output ((c node) (env node) (x node)) node
  (let ((cl (= (get c 3) "common-lisp")) (op (head x)))
    (if (= op "terpri") (one "unit" (iv-binding "write" (one "\"" (node "\n"))))
      (let ((v (dt-infer c env (at x 1))))
        (if (not (or (= (tag v) "i64") (= (tag v) "bool"))) (missing)
          (let* ((s (if (= (tag v) "i64") (iv-binding "decimal" (at v 0))
                      (iv-if (at v 0) (one "\"" (node (if cl "T" "t"))) (one "\"" (node (if cl "NIL" "nil"))))))
                 (out (iv-binding "write" s)))
            (one "unit" (if (/= op "print") out
              (add (iv-bin "progn" (iv-binding "write" (one "\"" (node "\n"))) out)
                   (iv-binding "write" (one "\"" (node (if cl " " "\n")))))))))))))
(defun dt-statement ((c node) (env node) (x node)) node
  (let ((op (head x)))
    (cond
      ((or (= op "let") (= op "let*")) (dt-locals c env x true))
      ((and (or (= op "princ") (= op "print") (= op "prin1") (= op "terpri"))
            (not (found (lookup (at c 0) op)))) (dt-output c env x))
      ((and (= op "dotimes") (= (size (at x 1)) 2))
       (let* ((spec (at x 1)) (bound (dt-infer c env (at spec 1))) (id (dt-id c)))
         (if (/= (tag bound) "i64") (missing)
           (let* ((item (dt-int id 0 (- (dt-max 1 (dt-hi bound)) 1)))
                  (inner (add (copy env) (one (head spec) item)))
                  (body (dt-seq c inner x 2 true)))
             (if (not (found body)) (missing)
               (one "unit" (add (add (iv-bin "fold" (add (two "(" id (iv-num 0)) (at bound 0))
                                             (two "(" (dt-id c) (iv-num 0))) (at body 0)) (iv-num 0))))))))
      (else (dt-infer c env x)))))
; Rebinding a carry as an immutable result is sound only if its mutation
; cannot be observed outside the sequence that owns the variable.
(defun dt-owned ((x node) (name str)) bool
  (let ((op (head x)))
    (and (or (= op "let") (= op "let*") (= op "defun"))
         (let ((ps (at x (if (= op "defun") 2 1))))
           (fold (i 0 (size ps)) (yes false)
             (let ((p (at ps i))) (or yes (= name (if (group? p) (head p) (tag p))))))))))
(defun dt-refs ((x node) (start i64) (name str)) i64
  (if (group? x)
    (fold (i start (size x)) (n 0) (if (> n 1) n (+ n (dt-refs (at x i) 0 name))))
    (if (= (tag x) name) 1 0)))
(defun dt-rebind ((c node) (env node) (x node) (start i64) (discard bool) (name str) (v node)) node
  (let* ((id (dt-id c)) (local (dt-code v id)) (inner (add (copy env) (one name local)))
         (single (and (= (tag v) "list") (= (size v) 5) (= (dt-refs x start name) 1))))
    (when single (push! local (at v 4)))
    (let ((rest (dt-seq c inner x start discard)))
      (cond ((not (found rest)) (missing))
            ((and single (= (dt-refs (at rest 0) 0 (tag id)) 0)) rest)
            (else (dt-code rest (iv-bin "let" (one "(" (two "(" id (at v 0))) (at rest 0))))))))
(defun dt-seq ((c node) (env node) (x node) (start i64) (discard bool)) node
  (if (or (>= start (size x)) (> (- (size x) start) 64)) (missing)
    (let* ((a (at x start)) (last (= (+ start 1) (size x)))
           (loop (and (= (size a) 3) (or (= (head a) "dotimes") (= (head a) "dolist"))))
           (update (if loop (dt-update c (at a 2)) (missing))))
      (cond
        ((and (found update) (dt-owned x (tag update))
              (or (= (size (at a 1)) 2) (= (get (at a 1) 2) (tag update))))
         (let ((v (dt-loop c env a update)))
           (cond ((not (found v)) (missing))
                 (last (if (or discard (= (size (at a 1)) 3)) v (missing)))
                 (else (dt-rebind c env x (+ start 1) discard (tag update) v)))))
        (last (if discard (dt-statement c env a) (dt-infer c env a)))
        (discard
          (let ((v (dt-statement c env a)) (rest (dt-seq c env x (+ start 1) true)))
            (if (and (found v) (found rest)) (dt-code rest (iv-bin "progn" (at v 0) (at rest 0))) (missing))))
        (else (missing))))))
; Common frontend for compile-time templates and lexical macro definitions.
; Templates operate on syntax only. No subprocesses or source evaluation.
(defun dx-tail ((x node) (i i64)) node
  (fold (j i (size x)) (r (node "(")) (add r (at x j))))
(defun dx-template ((ctx node) (env node) (x node)) node
  (cond ((not (group? x)) x)
        ((= (head x) "unquote") (arity x 1) (dx-macro-value ctx env (at x 1)))
        ((= (head x) "quasiquote") (fail "E_SYNTAX: nested macro template"))
        (else
         (let ((r (node "(")))
           (each x (lambda ((elem node)) unit
             (if (= (head elem) "unquote-splicing")
               (let ((v (dx-macro-value ctx env (at elem 1))))
                 (require (or (group? v) (= (tag v) "nil")) "E_TYPE: splice requires list")
                 (each v (lambda ((e node)) unit (push! r e))))
               (push! r (dx-template ctx env elem)))))
           r))))
(defun dx-macro-value ((ctx node) (env node) (x node)) node
  (let ((op (head x)) (b (lookup env (tag x))))
    (cond
      ((found b) (at b 0))
      ((or (= (tag x) "nil") (= (tag x) "t") (= (tag x) "\"") (integer? (tag x)) (begins (tag x) ":")) x)
      ((iv-arity x "quote" 1) (at x 1))
      ((iv-arity x "quasiquote" 1) (dx-template ctx env (at x 1)))
      ((or (iv-arity x "not" 1) (iv-arity x "null" 1))
       (let ((v (dx-macro-value ctx env (at x 1))))
         (node (if (or (= (tag v) "nil") (and (group? v) (= (size v) 0))) "t" "nil"))))
      ((iv-arity x "eq" 2)
       (let ((a (dx-macro-value ctx env (at x 1))) (b (dx-macro-value ctx env (at x 2))))
         (node (if (or (same-node? a b) (and (not (group? a)) (/= (tag a) "\"") (= (tag a) (tag b)))) "t" "nil"))))
      ((or (iv-arity x "let" 2) (iv-arity x "let*" 2))
       (let ((inner (copy env)))
         (each (at x 1) (lambda ((p node)) unit
           (arity p 1) (push! inner (one (get p 0) (dx-macro-value ctx (if (= op "let") env inner) (at p 1))))))
         (dx-macro-value ctx inner (at x 2))))
      ((= op "list") (fold (i 1 (size x)) (v (node "(")) (add v (dx-macro-value ctx env (at x i)))))
      ((iv-arity x "cons" 2)
       (let ((r (one "(" (dx-macro-value ctx env (at x 1)))) (ys (dx-macro-value ctx env (at x 2))))
         (require (or (group? ys) (= (tag ys) "nil")) "E_TYPE: expected syntax list")
         (each ys (lambda ((e node)) unit (push! r e))) r))
      ((and (or (= op "car") (= op "cdr") (= op "cadr")) (= (size x) 2))
       (let ((v (dx-macro-value ctx env (at x 1))))
         (cond ((= op "cdr") (dx-tail v 1))
               ((= (size v) 0) (node "nil"))
               (else (at v (if (= op "car") 0 1))))))
      ((and (= op "macroexpand") (or (= (size x) 2) (= (size x) 3)))
       (dx-expand ctx (dx-macro-value ctx env (at x 1)) 1))
      ((iv-arity x "if" 3)
       (let ((v (dx-macro-value ctx env (at x 1))))
         (dx-macro-value ctx env (at x (if (or (= (tag v) "nil") (and (group? v) (= (size v) 0))) 3 2)))))
      (else (fail (cat "E_SYNTAX: unsupported macro expression " (repl-text x)))))))
(defun dx-macro ((ctx node) (x node) (i i64)) unit
  (require (and (group? x) (>= (size x) (+ i 3)) (group? (at x (+ i 1)))) "E_SYNTAX: malformed macro")
  (let ((body (- (size x) 1)))
    (fold (j (+ i 2) body) (n 0)
      (require (or (= (get x j) "\"") (= (head (at x j)) "declare")) "E_SYNTAX: multiple macro forms") 0)
    (push! ctx (two (get x i) (at x (+ i 1)) (at x body)))))
(defun dx-expand ((ctx node) (x node) (depth i64)) node
  (require (and (< depth 96) (> (pos (at ctx 0)) 0)) "E_LIMIT: macro expansion")
  (move (at ctx 0) (- (pos (at ctx 0)) 1))
  (let* ((op (head x)) (m (lookup ctx op)))
    (cond
      ((or (not (group? x)) (= op "quote") (= op "vector-literal")) x)
      ((and (or (= op "let") (= op "let*") (= op "flet") (= op "labels"))
            (> (size x) 1) (group? (at x 1)))
       (let* ((fn (or (= op "flet") (= op "labels"))) (inner (copy ctx)) (bindings (node "(")))
         (when fn
           (each (at x 1) (lambda ((b node)) unit
             (require (>= (size b) 2) "E_SYNTAX: local function binding")
             (put inner (get b 0)))))
         (each (at x 1) (lambda ((b node)) unit
           (push! bindings
             (fold (k 0 (size b)) (binding (node (tag b)))
               (add binding (if (< k (if fn 2 1)) (at b k)
                 (dx-expand (if (= op "labels") inner ctx) (at b k) (+ depth 1))))))))
         (fold (i 2 (size x)) (r (two "(" (at x 0) bindings))
           (add r (dx-expand inner (at x i) (+ depth 1))))))
      ((or (= op "lambda") (= op "defun") (= op "multiple-value-bind"))
       (fold (i 0 (size x)) (r (node "("))
         (add r (if (< i (if (= op "defun") 3 2)) (at x i) (dx-expand ctx (at x i) (+ depth 1))))))
      ((= op "macrolet")
       (require (and (> (size x) 1) (group? (at x 1))) "E_SYNTAX: macrolet bindings")
       (let ((inner (copy ctx)))
         (each (at x 1) (lambda ((def node)) unit (dx-macro inner def 0)))
         (dx-expand inner (fold (i 2 (size x)) (v (one "(" (node "locally"))) (add v (at x i))) (+ depth 1))))
      ((and (found m) (= (size m) 2))
       (dx-expand ctx (dx-macro-value ctx (dx-bind-macro ctx m x) (at m 1)) (+ depth 1)))
      ((or (and (= (tag ctx) "common-lisp") (= op "loop"))
           (and (= (tag ctx) "elisp") (= op "cl-loop")))
       (dx-expand ctx (dx-loop x) (+ 1 depth)))
      (else
        (fold (i 0 (size x)) (r (node "("))
          (add r (dx-expand ctx (at x i) (+ depth 1))))))))

(defun dx-pattern ((ctx node) (env node) (pattern node) (value node)) unit
  (if (not (group? pattern))
    (progn (require (not (begins (tag pattern) "&")) "E_SYNTAX: expected macro variable")
           (push! env (one (tag pattern) value)))
    (progn
      (require (or (group? value) (= (tag value) "nil")) "E_TYPE: macro destructuring expects a list")
      (dx-params ctx env pattern value 0))))
(defun dx-params ((ctx node) (env node) (ps node) (x node) (first i64)) unit
  (let ((mode (node "req")) (idx (iv-num first)) (rest (node "")) (keys (node ""))
        (allow (node "")) (pending (node "")))
    (each ps (lambda ((p node)) unit
      (let ((s (tag p)))
        (cond
          ((found pending)
           (dx-pattern ctx env p (if (= (tag pending) "&whole") x (node "environment")))
           (set-tag! pending ""))
          ((or (= s "&whole") (= s "&environment")) (set-tag! pending s))
          ((or (= s "&optional") (= s "&key") (= s "&aux")) (set-tag! mode s))
          ((= s "&allow-other-keys") (set-tag! allow "t"))
          ((or (= s "&rest") (= s "&body")) (set-tag! mode "rest"))
          ((= (tag mode) "rest")
           (dx-pattern ctx env p (dx-tail x (pos idx))) (set-tag! rest "t") (set-tag! mode "done"))
          ((= (tag mode) "req")
           (require (< (pos idx) (size x)) "E_ARITY: missing macro argument")
           (dx-pattern ctx env p (at x (pos idx))) (move idx (+ 1 (pos idx))))
          (else
            (require (and (/= (tag mode) "done") (or (not (group? p)) (and (> (size p) 0) (<= (size p) 3))))
                     "E_SYNTAX: malformed macro parameter")
            (let* ((raw (if (group? p) (at p 0) (share p))) (key (= (tag mode) "&key"))
                   (alias (and key (group? raw) (= (size raw) 2)))
                   (var (if alias (at raw 1) (share raw))) (name (if alias (head raw) (cat ":" (tag raw))))
                   (i (cond (key (fold (j 0 (/ (- (size x) (pos idx)) 2)) (n -1)
                                   (let ((k (+ (pos idx) (* 2 j)))) (if (and (< n 0) (= (get x k) name)) (+ k 1) n))))
                            ((and (= (tag mode) "&optional") (< (pos idx) (size x))) (pos idx))
                            (else -1)))
                   (init (cond ((>= i 0) (at x i))
                               ((and (group? p) (>= (size p) 2)) (dx-macro-value ctx env (at p 1)))
                               (else (node "nil")))))
              (when key (put keys name))
              (dx-pattern ctx env var init)
              (when (= (size p) 3) (dx-pattern ctx env (at p 2) (node (if (>= i 0) "t" "nil"))))
              (when (and (>= i 0) (not key)) (move idx (+ 1 (pos idx))))))))))
    (require (and (/= (tag mode) "rest") (not (found pending))) "E_SYNTAX: incomplete macro parameters")
    (if (or (= (tag mode) "&key") (> (size keys) 0))
      (progn
        (require (= 0 (rem (- (size x) (pos idx)) 2)) "E_ARITY: odd macro keywords")
        (fold (i 0 (/ (- (size x) (pos idx)) 2)) (k 0)
          (let ((j (+ (pos idx) (* i 2))))
            (when (and (= (get x j) ":allow-other-keys") (/= (get x (+ j 1)) "nil")) (set-tag! allow "t")) 0))
        (fold (i 0 (/ (- (size x) (pos idx)) 2)) (k 0)
          (let ((name (get x (+ (pos idx) (* i 2)))))
            (require (or (found allow) (= name ":allow-other-keys") (found (lookup keys name)))
                     (cat "E_ARITY: unknown macro keyword " name)) 0)) (progn0))
      (require (or (found rest) (= (pos idx) (size x))) "E_ARITY: excess macro arguments"))))
(defun dx-bind-macro ((ctx node) (m node) (x node)) node
  (let ((env (node ""))) (dx-params ctx env (at m 0) x 1) env))

; Translate count and list drivers into the same binding and iteration
; forms used by both frontends. The accumulator is fresh for this tree.
(defun dx-fresh ((x node) (id str)) node
  (let ((name (node (cat "generated-loop-" id))) (s (repl-text x)))
    (while (repl-contains s (tag name)) (set-tag! name (cat (tag name) "x"))) name))
; Separate computed FOR clauses from the one sequence/count driver.
; Re-evaluate dependent initializers left to right on each iteration.
(defun dx-loop ((form node)) node
  (let ((x (one "(" (at form 0))) (bindings (node "(")) (i (iv-num 1)))
    (while (and (< (pos i) (size form)) (or (= (get form (pos i)) "for") (= (get form (pos i)) "as")
                                             (= (get form (pos i)) "repeat")))
      (let* ((j (pos i)) (rep (= (get form j) "repeat"))
             (kind (if (or rep (>= (+ j 2) (size form))) "" (get form (+ j 2))))
             (end (+ j (cond (rep 2) ((or (= kind "from") (= kind "downfrom")) 6) (else 4)))))
        (require (<= end (size form)) "E_SYNTAX: missing loop bound")
        (if (= kind "=")
          (push! bindings (two "(" (at form (+ j 1)) (at form (+ j 3))))
          (progn
            (require (and (= (size x) 1) (or rep (= (size bindings) 0))) "E_SYNTAX: parallel loop drivers")
            (fold (k j end) (dummy 0) (push! x (at form k)) 0) (progn0)))
        (move i end)))
    (if (and (= (pos i) 1) (fold (k 1 (size form)) (ok true) (and ok (group? (at form k)))))
      (let* ((label (dx-fresh form "again")) (body (two "(" (node "tagbody") label)))
        (fold (k 1 (size form)) (dummy 0) (push! body (at form k)) 0)
        (iv-bin "block" (node "nil") (add body (iv-binding "go" label))))
      (progn
        (fold (k (pos i) (size form)) (dummy 0) (push! x (at form k)) 0)
        (dx-driver x bindings form)))))
(defun dx-driver ((x node) (bindings node) (source node)) node
  (let* ((n (size x)) (repeat (and (> n 2) (= (get x 1) "repeat")))
         (var (if repeat (dx-fresh source "index") (if (> n 2) (at x 2) (missing))))
         (driver (if repeat "below" (if (> n 3) (get x 3) "")))
         (list-mode (= driver "in")) (from (or (= driver "from") (= driver "downfrom")))
         (end (if repeat 3 (if from 7 5)))
         (bound (if (and from (> n 5)) (get x 5) driver))
         (down (or (= bound "downto") (= bound "above")))
         (acc (dx-fresh source "acc")) (counter (dx-fresh source "counter")) (base (dx-fresh source "base")))
    (require (and (or repeat (and (>= n 7) (or (= (get x 1) "for") (= (get x 1) "as"))))
                  (or list-mode (= bound "to") (= bound "below") down) (>= n (+ end 2)))
             "E_SYNTAX: unsupported loop driver")
    (let* ((guard (get x end)) (filtered (or (= guard "when") (= guard "unless") (= guard "if")))
           (i (if filtered (+ end 2) end)) (op (if (< i n) (get x i) ""))
           (collect (or (= op "collect") (= op "collecting")))
           (sum (or (= op "sum") (= op "summing"))) (count (or (= op "count") (= op "counting")))
           (trailing (and (> n (+ i 3)) (= (get x (+ i 2)) "do")))
           (lo (if from (at x 4) (iv-num 0))) (hi (at x (- end 1))))
      (require (and (or (= n (+ i 2)) trailing) (or collect sum count (= op "do"))) "E_SYNTAX: unsupported loop clause")
      (let* ((value (at x (+ i 1)))
             (step (cond (collect (iv-bin "setq" acc (iv-bin "cons" value acc)))
                         (sum (iv-bin "setq" acc (iv-bin "+" acc value)))
                         (count (iv-bin "when" value (iv-bin "setq" acc (iv-binding "1+" acc))))
                         (else value)))
             (guarded (if filtered (iv-bin (if (= guard "unless") "unless" "when") (at x (+ end 1)) step) step))
             (effect (if trailing (fold (k (+ i 3) n) (r (iv-binding "progn" guarded)) (add r (at x k))) guarded))
             (action (if (= (size bindings) 0) effect (iv-bin "let*" bindings effect)))
             (initial (if (or count sum) (iv-num 0) (node "nil")))
             (result-form (if collect (iv-binding "reverse" acc) (share acc)))
             (locals (one "(" (two "(" acc initial)))
             (early (or (dt-uses action "return") (dt-uses action "return-from"))))
        (cond
          (list-mode (dx-loop-body locals "dolist" (two "(" var hi) action result-form early))
          ((and (= (tag lo) "0") (= bound "below"))
           (dx-loop-body locals "dotimes" (two "(" var hi) action result-form early))
          (else
            (push! locals (two "(" base lo))
            (let* ((distance (if down (iv-bin "-" base hi) (iv-bin "-" hi base)))
                   (length0 (if (or (= bound "to") (= bound "downto")) (iv-binding "1+" distance) distance))
                   (item (iv-bin (if down "-" "+") base counter))
                   (body (iv-bin "let" (one "(" (two "(" var item)) action)))
              (dx-loop-body locals "dotimes" (two "(" counter length0) body result-form early))))))))

(defun dx-loop-body ((locals node) (op str) (spec node) (action node) (result-form node) (early bool)) node
  (if early
    (iv-bin "let" locals (iv-bin op (add spec result-form) action))
    (add (iv-bin "let" locals (iv-bin op spec action)) result-form)))
; Native calling convention for variadic functions and closures. Lexical
; environments contain shared boxes. Function objects are labels plus
; captures, dispatched by generated, statically checked Lispect calls.
(defun dc-symbol? ((s str)) bool
  (and (> (bytes s) 0)
       (fold (i 0 (bytes s)) (ok true)
         (let ((b (byte-at s i)))
           (and ok (or (and (>= b 65) (<= b 90)) (and (>= b 97) (<= b 122))
                       (and (>= b 48) (<= b 57)) (repl-contains "_+*/!?<>=-%.$&~" (slice s i (+ 1 i)))))))))
(defun dc-ratio-slash ((s str)) i64
  (if (and (> (bytes s) 2) (repl-contains s "/"))
    (fold (i 1 (- (bytes s) 1)) (p -1)
      (if (and (= (byte-at s i) 47) (dialect-digits? (slice s 0 i)) (dialect-digits? (slice s (+ i 1) (bytes s)))) i p)) -1))
(defun dc-pack ((args node) (name str)) str
  (fold (i 0 (size args)) (s (dialect-call "node" (dialect-literal name)))
    (dialect-binary "dl-append" s (get args i))))
(defun dc-vector-literal ((ctx node) (env node) (x node)) str
  (let ((args (node "")))
    (each x (lambda ((item node)) unit (put args (dialect-data ctx env item true))))
    (dc-pack args "vector")))
(defun dc-accessor? ((s str)) bool
  (and (>= (bytes s) 3) (<= (bytes s) 6) (= (peek s 0) 99) (= (byte-at s (- (bytes s) 1)) 114)
       (fold (i 1 (- (bytes s) 1)) (ok true)
         (and ok (or (= (byte-at s i) 97) (= (byte-at s i) 100))))))
(defun dc-accessor ((s str) (v str)) str
  (fold (i 2 (bytes s)) (a v)
    (dialect-binary "dl-part" a (if (= (byte-at s (- (bytes s) i)) 97) "0" "1"))))
(defun dc-flex? ((ps node)) bool
  (fold (i 0 (size ps)) (yes false) (or yes (begins (get ps i) "&") (group? (at ps i)))))
(defun dc-bind ((ctx node) (env node) (bindings node) (seen node) (var node) (value str)) unit
  (require (not (found (lookup seen (tag var)))) "E_SYNTAX: duplicate parameter")
  (put seen (tag var))
  (put bindings (dialect-call (dialect-bind ctx env var) (dialect-call "dl-box" value))))
(defun dc-parameters ((ctx node) (env node) (ps node) (bindings node) (argv str)) str
  (let ((mode (node "req")) (n (node "0")) (required (node "0")) (seen (node "")) (keys (node ""))
        (allow (node "false")) (key-mode (node "")) (variable (node "")))
    (each ps (lambda ((p node)) unit
      (let ((s (tag p)) (state1 (tag mode)))
        (cond
          ((= s "&optional")
           (require (= state1 "req") "E_SYNTAX: misplaced &optional") (set-tag! mode "opt"))
          ((= s "&rest")
           (require (or (= state1 "req") (= state1 "opt")) "E_SYNTAX: misplaced &rest")
           (set-tag! mode "rest") (set-tag! variable "yes"))
          ((and (= s "&key") (dialect-cl? ctx))
           (require (or (= state1 "req") (= state1 "opt") (= state1 "done")) "E_SYNTAX: misplaced &key")
           (set-tag! mode "key") (set-tag! variable "yes") (set-tag! key-mode "yes"))
          ((and (= s "&allow-other-keys") (= state1 "key")) (set-tag! allow "true") (set-tag! mode "done"))
          ((and (= s "&aux") (dialect-cl? ctx)) (set-tag! mode "aux"))
          ((= state1 "rest")
           (dc-bind ctx env bindings seen p (dialect-binary "dl-suffix" argv (tag n))) (set-tag! mode "done"))
          ((= state1 "req")
           (dc-bind ctx env bindings seen p (dialect-binary "at" argv (tag n)))
           (move n (+ 1 (pos n))) (move required (pos n)))
          (else
            (require (and (/= state1 "done")
                          (or (not (group? p)) (and (dialect-cl? ctx) (>= (size p) 1)
                               (<= (size p) (if (= state1 "aux") 2 3))))) "E_SYNTAX: unsupported binding")
            (let* ((first (if (group? p) (at p 0) (share p)))
                   (key (= state1 "key"))
                   (alias (and key (group? first) (= (size first) 2)))
                   (var (if alias (at first 1) (share first)))
                   (kw (dialect-upper (if alias (get first 0) (cat ":" (tag var)))))
                   (idx (if key (dialect-fresh ctx) (tag n)))
                   (have (if key (dialect-binary ">=" idx "0") (dialect-binary "<" idx (dialect-call "size" argv))))
                   (init (if (and (group? p) (> (size p) 1)) (dialect-expr ctx env (at p 1)) (dialect-nil))))
              (when key
                (put keys (dialect-call "node" (dialect-literal kw)))
                (put bindings (dialect-call idx (dialect-call "dl-key-index"
                  (cat4 argv " " (tag n) (cat " " (dialect-literal kw)))))))
              (dc-bind ctx env bindings seen var (if (= state1 "aux") init
                (dialect-if have (dialect-binary "at" argv idx) init)))
              (when (and (group? p) (= (size p) 3))
                (dc-bind ctx env bindings seen (at p 2) (dialect-call "dl-bool" have)))
              (when (= state1 "opt") (move n (+ 1 (pos n))))))))))
    (require (/= (tag mode) "rest") "E_SYNTAX: missing rest parameter")
    (cat (dialect-call "dl-require-arity" (cat4 argv " " (tag required) (cat " " (if (found variable) "-1" (tag n)))))
         (if (found key-mode)
           (cat " " (dialect-call "dl-keys" (cat4 argv (cat3 " " (tag n) " ") (dc-pack keys "keys") (cat " " (tag allow))))) ""))))
(defun dc-flex-function ((ctx node) (x node) (name str)) str
  (let* ((env (copy (at ctx 2))) (bindings (node "")) (argv (dialect-fresh ctx))
         (guard (dc-parameters ctx env (at x 2) bindings argv)) (ps (one "" (node (dialect-call argv "node"))))
         (start (if (and (> (size x) 4) (= (get x 3) "\"")) 4 3)))
    (each (at ctx 2) (lambda ((g node)) unit (put ps (dialect-call (get g 0) "node"))))
    (cat4 "(defun " name (cat3 " (" (join ps " ") ") node ")
      (cat4 guard " " (dialect-binary "let*" (cat3 "(" (join bindings " ") ")")
                         (dc-block-body ctx env x start (size (at ctx 2)) (get x 1))) ")"))))
(defun dc-closure ((ctx node) (env node) (fn node)) str
  (let* ((label (dialect-fresh ctx)) (captures (node "")) (inner (node "")) (bindings (node ""))
         (builtin (not (group? fn))) (name (tag fn))
         (def (lookup (at ctx 1) name)))
    (put captures (dialect-call "node" (dialect-literal label)))
    (each env (lambda ((binding node)) unit
      (if (or (= (size binding) 2) (begins (tag binding) "#pc:"))
        (push! inner binding)
        (let ((id (dialect-fresh ctx)))
          (put bindings (dialect-call id (dialect-binary "at" "closure" (decimal (size captures)))))
          (put captures (get binding 0))
          (push! inner (one (tag binding) (node id)))))))
    (let* ((body (cond
                   ((not builtin)
                    (require (and (= (head fn) "lambda") (>= (size fn) 3) (group? (at fn 1))) "E_SYNTAX: expected lambda")
                    (let* ((params (node "")) (outer (size inner)) (guard (dc-parameters ctx inner (at fn 1) params "argv")))
                      (dialect-binary "progn" guard (dialect-binary "let*" (cat3 "(" (join params " ") ")")
                        (dc-scope ctx inner fn 2 outer (missing))))))
                   ((and (not (found def)) (or (iv-math? name) (= name "/") (= name "gcd") (= name "lcm")
                        (= name "list") (= name "list*") (= name "append") (= name "values") (= name "min") (= name "max")))
                    (dialect-binary "dl-apply-builtin" (dialect-literal name) "argv"))
                   (else
                     (let* ((n (if (found def) (pos (at def 1))
                                  (if (or (= name "cons") (= name "eq") (= name "eql") (= name "equal")
                                          (iv-compare? name) (= name "=") (= name "mod")) 2 1)))
                            (call (one "(" fn)) (args (node "")))
                       (fold (i 0 n) (unused 0)
                         (put call "dummy") (put args (dialect-binary "at" "argv" (decimal i))) 0)
                       (if (and (found def) (> (size def) 3))
                         (dc-packed-invoke ctx inner def "argv")
                         (dialect-binary "progn" (dialect-call "dl-require-arity"
                             (cat4 "argv " (decimal n) " " (decimal n))) (dialect-invoke ctx inner call args)))))))
           (code (dialect-binary "let*" (cat3 "(" (join bindings " ") ")") body)))
      (put (at ctx 5) (cat4 "((= key " (dialect-literal label) ") " (cat code ")")))
      (dc-pack captures "closure"))))
(defun dc-dispatch ((ctx node)) node
  (let ((branches (at ctx 5)))
    (at (read-all (cat4 "(defun dl-invoke ((closure node) (argv node)) node
        (unless (= (tag closure) \"closure\") (error \"expected function\"))
        (let ((key (tag (at closure 0)))) (cond " (join branches " ")
        " (else (error \"unknown function\") (node \"nil\"))))" ")")) 0)))
(defun dc-packed-invoke ((ctx node) (env node) (fn node) (args str)) str
  (let ((values (one "" (node args))))
    (each (at ctx 2) (lambda ((g node)) unit (put values (dialect-binding env (tag g)))))
    (dialect-call (get fn 0) (join values " "))))
(defun dc-function ((ctx node) (env node) (f node)) str
  (let* ((ref (or (iv-arity f "function" 1) (iv-arity f "quote" 1)))
         (fn (if ref (at f 1) (share f))) (local (lookup env (cat "fn:" (tag fn)))))
    (cond ((and (= (head f) "quote") (not (group? fn)))
           (dc-closure ctx (fold (i 0 (size env)) (scope (node ""))
                             (if (begins (get env i) "fn:") scope (add scope (at env i)))) fn))
          ((and ref (found local)) (dialect-call "dl-load" (get local 0)))
          ((or ref (= (head f) "lambda")) (dc-closure ctx env fn))
          (else (dialect-expr ctx env f)))))
(defun dc-apply ((ctx node) (env node) (x node)) str
  (let* ((op (head x)) (spread (= op "apply")) (multi (= op "multiple-value-call"))
         (fn (dc-function ctx env (at x 1))) (limit (if spread (- (size x) 1) (size x)))
         (args (fold (i 2 limit) (a "(node \"args\")")
                 (if multi (dialect-binary "dl-packet-append" a (dialect-many ctx env (at x i)))
                   (dialect-binary "dl-append" a (dialect-expr ctx env (at x i)))))))
    (when spread (require (>= (size x) 3) "E_ARITY: apply requires a final argument list"))
    (dialect-binary "dl-invoke" fn (if spread
      (dialect-binary "dl-pack" args (dialect-expr ctx env (at x limit))) args))))
(defun dc-map ((ctx node) (env node) (x node)) str
  (arity x 2)
  (let* ((fn (dialect-fresh ctx)) (id (dialect-fresh ctx))
         (call (dialect-binary "dl-invoke" fn (dialect-binary "dl-append" "(node \"args\")" id)))
         (lam (cat4 "(lambda ((" id " node)) node " (cat (dialect-call "dl-primary" call) ")"))))
    (dialect-let fn (dc-function ctx env (at x 1))
      (dialect-binary "dl-map" lam (dialect-expr ctx env (at x 2))))))
(defun dc-flet ((ctx node) (env node) (x node)) str
  (require (and (>= (size x) 2) (group? (at x 1))) "E_SYNTAX: expected local functions")
  (let ((inner (copy env)) (bindings (node "")) (forms (node "")) (seen (node "")))
    (each (at x 1) (lambda ((fn node)) unit
      (require (and (group? fn) (>= (size fn) 3) (group? (at fn 1))) "E_SYNTAX: local function")
      (let ((key (cat "fn:" (dialect-name (at fn 0)))) (id (dialect-fresh ctx)))
        (require (not (found (lookup seen key))) "E_NAME: duplicate local function")
        (put seen key) (push! inner (one key (node id)))
        (put bindings (dialect-call id "(dl-box (node \"unbound\"))")))))
    (each (at x 1) (lambda ((fn node)) unit
      (let ((lambda-form (if (dc-flow? env)
                           (add (two "(" (node "lambda") (at fn 1))
                             (fold (i 2 (size fn)) (body (two "(" (node "block") (at fn 0))) (add body (at fn i))))
                           (copy fn))) (id (dialect-binding inner (cat "fn:" (head fn)))))
        (set-at! lambda-form 0 (node "lambda"))
        (put forms (dialect-binary "dl-store" id
                     (dc-closure ctx (if (= (head x) "labels") inner env) lambda-form))))))
    (put forms (dc-scope ctx inner x 2 (size inner) (missing)))
    (dialect-binary "let" (cat3 "(" (join bindings " ") ")") (join forms " "))))
(defun dc-mv-bind ((ctx node) (env node) (x node)) str
  (require (and (>= (size x) 3) (group? (at x 1))) "E_SYNTAX: multiple value variables")
  (let* ((vs (at x 1)) (values (dialect-fresh ctx)) (inner (copy env)) (parts (node ""))
         (assign (= (head x) "multiple-value-setq")))
    (fold (i 0 (size vs)) (n 0)
      (let ((v (dialect-binary "dl-get" values (decimal i))))
        (put parts (if assign (dialect-binary "dl-store" (dialect-binding env (get vs i)) v)
                     (dialect-call (dialect-bind ctx inner (at vs i)) (dialect-call "dl-box" v)))) 0))
    (dialect-let values (dialect-call "dl-values" (dialect-many ctx env (at x 2)))
      (if assign
        (dialect-binary "progn" (join parts " ") (dialect-binary "dl-get" values "0"))
        (dialect-binary "let" (cat3 "(" (join parts " ") ")") (dc-scope ctx inner x 3 (size env) (missing)))))))
(defun dc-place ((ctx node) (env node) (p node) (v str)) str
  (cond ((not (group? p)) (dc-write ctx env (dialect-binding env (dialect-name p)) v))
        ((or (iv-arity p "car" 1) (iv-arity p "cdr" 1) (iv-arity p "first" 1) (iv-arity p "rest" 1))
         (dialect-call "dl-mutate" (cat4 (dialect-expr ctx env (at p 1))
             (if (or (= (head p) "car") (= (head p) "first")) " 0 " " 1 ") v " false")))
        ((iv-arity p "slot-value" 2)
         (dialect-call "dl-slot-store" (cat4 (dialect-expr ctx env (at p 1)) " "
                                      (dialect-expr ctx env (at p 2)) (cat " " v))))
        ((and (= (size p) 2) (found (lookup (at ctx 7) (head p))))
         (let ((info (lookup (at ctx 7) (head p))))
           (require (= (get info 1) ":accessor") "read-only slot")
           (dialect-call "dl-slot-store" (cat4 (dialect-expr ctx env (at p 1)) " "
                                       (dialect-data ctx env (at info 0) true) (cat " " v)))))
        ((iv-arity p "aref" 2)
         (dialect-call "dl-aset" (cat4 (dialect-expr ctx env (at p 1)) " "
                                 (dialect-expr ctx env (at p 2)) (cat " " v))))
        ((and (= (head p) "aref") (> (size p) 1))
         (let ((coords (node "")))
           (fold (i 2 (size p)) (n 0) (put coords (dialect-expr ctx env (at p i))) 0)
           (dialect-call "dl-array-set" (cat4 (dialect-expr ctx env (at p 1)) " "
                                                (dc-pack coords "indices") (cat " " v)))))
        ((iv-arity p "nth" 2)
         (dialect-call "dl-mutate" (cat4 (dialect-binary "dl-nthcdr" (dialect-expr ctx env (at p 1))
                              (dialect-expr ctx env (at p 2))) " 0 " v " false")))
        (else (error (cat "E_SYNTAX: unsupported place " (head p))) "")))
(defun dc-setf ((ctx node) (env node) (x node)) str
  (require (= (rem (size x) 2) 1) "E_ARITY: expected place/value pairs")
  (let ((out (node "")))
    (fold (i 0 (/ (size x) 2)) (k 0)
      (let ((j (+ 1 (* i 2))))
        (put out (dc-place ctx env (at x j) (dialect-expr ctx env (at x (+ 1 j))))) 0))
    (if (= (size out) 0) (dialect-nil) (dialect-call "progn" (join out " ")))))

(defun dc-specials ((x node) (start i64)) node
  (let ((out (node "")))
    (fold (i start (size x)) (n 0)
      (let ((decl (at x i)))
        (when (= (head decl) "declare")
          (each decl (lambda ((part node)) unit
            (when (= (head part) "special")
              (fold (j 1 (size part)) (k 0) (put out (get part j)) 0))))) 0))
    out))
(defun dc-scope ((ctx node) (env node) (x node) (start i64) (outer i64) (result-form node)) str
  (let ((specials (dc-specials x start)))
    (if (= (size specials) 0)
      (if (found result-form) (dialect-many ctx env result-form) (dialect-body ctx env x start))
      (let* ((state-box (dialect-binding env "#state")) (scope (copy env)) (pre (node ""))
             (restore (dialect-fresh ctx)) (value (dialect-fresh ctx)))
        (each specials (lambda ((s node)) unit
          (let ((local (fold (i outer (size env)) (v (missing)) (if (= (tag s) (get env i)) (at env i) v))))
            (when (found local)
              (put pre (dialect-call "dl-special-push" (cat4 state-box " " (dialect-literal (tag s)) (cat " " (get local 0))))))
            (push! scope (two (tag s) (node "marker") (node "special"))))))
        (let ((body (if (found result-form) (dialect-many ctx scope result-form) (dialect-body ctx scope x start))))
          (dialect-let restore (dialect-call "dl-load" state-box)
            (dialect-binary "progn" (join pre " ")
              (dialect-let value body (dialect-binary "progn" (dialect-binary "dl-store" state-box restore) value)))))))))
(defun dc-stack-op ((ctx node) (env node) (x node)) str
  (let ((push (= (head x) "push")))
    (arity x (if push 2 1))
    (let* ((id (dialect-binding env (dialect-name (at x (if push 2 1)))))
           (value (dialect-call "dl-load" id)) (old (dialect-fresh ctx)))
      (if push (dialect-binary "dl-store" id (dialect-binary "dl-pair" (dialect-expr ctx env (at x 1)) value))
        (dialect-let old value (dialect-binary "progn" (dialect-binary "dl-store" id (dialect-binary "dl-part" old "1"))
                                  (dialect-binary "dl-part" old "0")))))))
(defun dc-array ((ctx node) (env node) (x node)) str
  (require (and (>= (size x) 2) (= (rem (size x) 2) 0)) "E_ARITY: expected array dimensions and keyword pairs")
  (let ((init (node (dialect-nil))) (contents (node (dialect-nil))) (supplied (node "false")) (ty (node "t")))
    (fold (j 1 (/ (size x) 2)) (n 0)
      (let* ((i (* 2 j)) (key (get x i)) (v (at x (+ 1 i))))
        (cond ((= key ":initial-element") (set-tag! init (dialect-expr ctx env v)))
              ((= key ":initial-contents") (set-tag! supplied "true") (set-tag! contents (dialect-expr ctx env v)))
              ((and (= key ":element-type") (or (= (tag v) "t") (= (tag v) "nil") (iv-arity v "quote" 1)))
               (set-tag! ty (if (group? v) (get v 1) (tag v))))
              (else (error (cat "E_SYNTAX: unsupported array keyword " key)))) 0))
    (let ((len (dialect-expr ctx env (at x 1))))
      (if (= (head x) "make-list") (dialect-binary "dl-make-list" len (tag init))
        (dialect-binary "dl-typed-array" (cat4 len " " (tag init) (cat4 " " (tag contents) " " (tag supplied)))
                        (dialect-literal (tag ty)))))))
(defun dc-radix ((s str)) str
  (let* ((letter (peek s 1)) (base (cond ((= letter 98) 2) ((= letter 111) 8) (else 16)))
         (v (fold (i 2 (bytes s)) (n 0)
              (let* ((b (byte-at s i)) (digit (if (and (>= b 48) (<= b 57)) (- b 48)
                      (if (and (>= b 97) (<= b 102)) (- b 87) -1))))
                (require (and (>= digit 0) (< digit base) (<= n (/ (- 9223372036854775807 digit) base)))
                         "E_SYNTAX: invalid or out-of-range radix literal")
                (+ digit (* base n))))))
    (dialect-decimal (decimal v))))

(defun dc-float ((ctx node) (s str)) str
  (let* ((a (lower s)) (size0 (bytes s))
         (ex (fold (i 0 size0) (pos0 size0)
               (if (and (= pos0 size0) (repl-contains (if (dialect-cl? ctx) "eflsd" "e") (slice a i (+ i 1)))) i pos0)))
         (marker (peek a ex)) (mant (slice a 0 ex))
         (dot (fold (i 0 ex) (n ex) (if (= (byte-at a i) 46) i n)))
         (digits (if (< dot ex) (cat (slice mant 0 dot) (slice mant (+ 1 dot) ex)) mant)))
    (if (or (not (dialect-digits? digits)) (and (= ex size0) (= mant digits))
            (and (< ex size0) (not (integer? (slice a (+ 1 ex) size0))))) ""
      (let* ((shift (if (< dot ex) (- (+ 1 dot) ex) 0))
             (exp (if (= ex size0) 0 (integer (slice a (+ 1 ex) size0))))
             (kind (if (or (not (dialect-cl? ctx)) (= marker 100) (= marker 108)) "double" "single")))
        (require (and (<= -350 exp) (<= exp 350) (>= shift -350)) "E_LIMIT: float literal exponent")
        (if (and (dialect-cl? ctx) (= ex size0) (= (+ dot 1) ex)) (dialect-decimal digits)
          (dialect-call "dl-decimal-float" (cat4 (dialect-call "tag" (dialect-decimal digits)) " "
                    (decimal (+ exp shift)) (cat " " (dialect-literal kind)))))))))

(defun dc-character ((s str)) str
  (let ((name (lower s)))
    (cond ((= name "space") " ") ((= name "newline") "\n") ((= name "return") "\r") ((= name "tab") "\t")
          (else
            (require (and (> (bytes s) 0) (fold (i 1 (bytes s)) (ok true)
                         (and ok (= (logand (byte-at s i) 192) 128)))) "E_SYNTAX: unknown character name") s))))
; Static package resolution for a single compilation unit. Internal
; identifiers are independent of package spelling and generated only
; after validating imports and exports.
(defun dp-name ((x node)) str
  (let* ((s (if (= (tag x) "\"") (lower (get x 0))
             (if (iv-arity x "quote" 1) (get x 1) (tag x))))
         (v (slice s (cond ((begins s "#:") 2) ((begins s ":") 1) (else 0)) (bytes s))))
    (require (dc-symbol? v) (cat "E_PACKAGE: invalid designator " s)) v))
(defun dp-init () node
  (let ((out (node "cl-user")))
    (each (read-all "cl-user cl") (lambda ((s node)) unit
      (push! out (add (two (tag s) (node "") (node "")) (node ""))))) out))
(defun dp-pkg ((pkgs node) (name str)) node
  (let ((p (lookup pkgs (cond ((= name "common-lisp") "cl") ((= name "common-lisp-user") "cl-user") (else name)))))
    (require (found p) (cat "E_PACKAGE: unknown package " name)) p))
(defun dp-intern ((p node) (s str)) str
  (let* ((entries (at p 1)) (old (lookup entries s)))
    (if (or (= (tag p) "cl") (= (tag p) "cl-user")) s
      (if (found old) (get old 0)
        (let ((id (cat4 "pkg-" (tag p) "-" s)))
          (push! entries (one s (node id))) id)))))
(defun dp-declare ((pkgs node) (x node)) unit
  (require (> (size x) 1) "E_PACKAGE: missing package")
  (let* ((name (dp-name (at x 1))) (p (add (two name (node "") (node "")) (node ""))))
    (require (not (found (lookup pkgs name))) "E_PACKAGE: duplicate package")
    (push! pkgs (share p))
    (fold (i 2 (size x)) (n 0)
      (let* ((spec (at x i)) (op (head spec)))
        (require (or (= op ":use") (= op ":export") (= op ":intern") (= op ":documentation")
                     (= op ":shadow") (= op ":import-from")) (cat "E_PACKAGE: unsupported option " op))
        (unless (= op ":documentation")
          (fold (j (if (= op ":import-from") 2 1) (size spec)) (k 0)
            (let ((s (dp-name (at spec j))))
              (cond ((= op ":use") (push! (at p 2) (dp-pkg pkgs s)))
                    ((= op ":import-from")
                     (let ((from (dp-pkg pkgs (dp-name (at spec 1)))))
                       (push! (at p 1) (one s (node (dp-intern from s))))))
                    (else (dp-intern p s) (when (= op ":export") (put (at p 0) s)))) 0)))
        0)) (progn0)))
(defun dp-resolve ((pkgs node) (p node) (s str)) str
  (let ((colon (fold (i 0 (bytes s)) (n -1) (if (and (< n 0) (= 58 (byte-at s i))) i n))))
    (if (> colon 0)
      (let* ((owner (dp-pkg pkgs (slice s 0 colon))) (internal (= (peek s (+ 1 colon)) 58))
             (name (slice s (+ colon (if internal 2 1)) (bytes s))))
        (require (or internal (= (tag owner) "cl") (found (lookup (at owner 0) name)))
                 (cat "E_PACKAGE: symbol is not exported: " s))
        (dp-intern owner name))
      (let ((entry (lookup (at p 1) s)))
        (if (found entry) (get entry 0)
          (fold (i 0 (size (at p 2))) (v s)
            (let ((other (at (at p 2) i)))
              (if (found (lookup (at other 0) s)) (dp-intern other s) v))))))))
(defun dp-rewrite ((pkgs node) (p node) (x node)) node
  (cond ((group? x) (fold (i 0 (size x)) (r (node "(")) (add r (dp-rewrite pkgs p (at x i)))))
        ((or (= (tag x) "\"") (begins (tag x) ":") (integer? (tag x))) x)
        (else (node (dp-resolve pkgs p (tag x))))))
(defun dp-form ((pkgs node) (x node)) node
  (let ((op (head x)))
    (cond
      ((= op "defpackage") (dp-declare pkgs x) (missing))
      ((= op "in-package") (arity x 1) (set-tag! pkgs (tag (dp-pkg pkgs (dp-name (at x 1))))) (missing))
      ((and (= (size pkgs) 2) (not (repl-contains (repl-text x) "cl:"))) x)
      (else
        (let ((p (dp-pkg pkgs (tag pkgs))))
          (when (and (> (size x) 1) (or (= op "defun") (= op "defmacro") (= op "defvar") (= op "defparameter")
                                       (= op "defconstant") (= op "defclass") (= op "defgeneric")))
            (dp-intern p (get x 1)))
          (dp-rewrite pkgs p x))))))
; A class descriptor holds its ancestry, effective slot definitions
; and the labels of generated accessors. Only single inheritance is
; accepted: reject ambiguous class layouts at compile time.
(defun dc-slot-opt ((spec node) (option str)) node
  (fold (i 0 (/ (size spec) 2)) (v (missing))
    (let ((j (+ 1 (* 2 i))))
      (if (= (get spec j) option) (at spec (+ j 1)) v))))
(defun dc-class-decl ((ctx node) (x node)) unit
  (require (and (= (size x) 4) (group? (at x 2)) (group? (at x 3)) (<= (size (at x 2)) 1))
           "E_CLASS: expected class name, zero or one parent, and slots")
  (let* ((name (dialect-name (at x 1))) (parent (lookup (at ctx 6) (head (at x 2))))
         (lineage (one "(" (node name))) (slots (node "")))
    (require (not (found (lookup (at ctx 6) name))) "E_CLASS: duplicate class")
    (when (> (size (at x 2)) 0)
      (require (found parent) "E_CLASS: unknown superclass")
      (each (at parent 0) (lambda ((s node)) unit (push! lineage s))))
    (each (at x 3) (lambda ((slot node)) unit
      (let* ((spec (if (group? slot) slot (one "(" slot))))
        (require (and (= (rem (size spec) 2) 1) (dc-symbol? (head spec))) "E_CLASS: malformed slot")
        (fold (i 0 (/ (size spec) 2)) (n 0)
          (let ((k (+ 1 (* 2 i))))
            (let ((op (get spec k)))
              (cond ((or (= op ":accessor") (= op ":reader"))
                     (push! (at ctx 7) (two (dialect-name (at spec (+ k 1))) (at spec 0) (node op))))
                    ((or (= op ":initarg") (= op ":initform") (= op ":documentation")) (progn0))
                    (else (error (cat "E_CLASS: unsupported slot option " op)))) 0)))
        (push! slots (one (head spec) spec)))))
    (when (found parent)
      (each (at parent 1) (lambda ((s node)) unit
        (unless (found (lookup slots (tag s))) (push! slots s)))))
    (push! (at ctx 6) (two name lineage slots))))
(defun dc-construct ((ctx node) (env node) (x node)) str
  (require (and (>= (size x) 2) (iv-arity (at x 1) "quote" 1)) "E_CLASS: expected a quoted class")
  (let* ((model (lookup (at ctx 6) (get (at x 1) 1))) (args (node "")) (keys (node ""))
         (vs (dialect-fresh ctx)) (slots (node (dialect-nil))))
    (require (found model) "E_CLASS: unknown class")
    (fold (i 2 (size x)) (n 0) (put args (dialect-expr ctx env (at x i))) 0)
    (each (at model 1) (lambda ((field node)) unit
      (let* ((spec (at field 0)) (key (dc-slot-opt spec ":initarg")) (init (dc-slot-opt spec ":initform"))
             (idx (dialect-fresh ctx)) (kw (dialect-literal (dialect-upper (tag key))))
             (default (if (found init) (dialect-expr ctx env init) "(node \"unbound\")"))
             (v (if (not (found key)) default
                  (dialect-let idx (dialect-call "dl-key-index" (cat3 vs " 0 " kw))
                    (dialect-if (dialect-binary "<" idx "0") default (dialect-binary "at" vs idx)))))
             (pair (dialect-binary "dl-pair" (dialect-data ctx env (at spec 0) true) (dialect-call "dl-box" v))))
        (when (found key) (put keys (dialect-call "node" kw)))
        (set-tag! slots (dialect-binary "dl-pair" pair (tag slots))))))
    (dialect-let vs (dc-pack args "args")
      (dialect-binary "progn" (dialect-call "dl-keys" (cat4 vs " 0 " (dc-pack keys "keys") " false"))
        (dialect-binary "dl-instance" (dialect-data ctx env (at model 0) true) (tag slots))))))
(defun dc-method ((ctx node) (x node)) unit
  (require (and (>= (size x) 4) (group? (at x 2)) (> (size (at x 2)) 0)) "E_METHOD: primary methods only")
  (let* ((name (dialect-name (at x 1))) (generics (at ctx 8)) (g (lookup generics name))
         (group (if (found g) (share g) (node name))) (ps (at x 2)) (first (at ps 0))
         (ty (if (group? first) (progn (arity first 1) (at first 1)) (node "t")))
         (class (lookup (at ctx 6) (tag ty)))
         (rank (cond ((found class) (+ 10 (size (at class 0)))) ((= (tag ty) "t") 0)
                     ((= (tag ty) "number") 1) ((= (tag ty) "real") 2) ((= (tag ty) "rational") 3) (else 4))))
    (unless (found g) (push! generics (share group)))
    (when (> (size group) 0)
      (require (= (size ps) (size (at (at (at group 0) 0) 2))) "E_METHOD: inconsistent arity"))
    (fold (i 1 (size ps)) (n 0)
      (require (not (group? (at ps i))) "E_METHOD: only the first argument may specialize") 0)
    (push! group (two (decimal rank) x ty))))
(defun dc-generic ((g node)) node
  (let* ((ps (at (at (at g 0) 0) 2)) (params (node "(")) (choices (one "(" (node "cond")))
         (highest (fold (k 0 (size g)) (rank 0) (dt-max rank (pos (at g k))))))
    (fold (i 0 (size ps)) (n 0) (put params (cat "generic-param-" (decimal i))) 0)
    (fold (k 0 (+ 1 highest)) (dummy 0)
      (fold (j 1 (+ 1 (size g))) (unused 0)
        (let* ((entry (at g (- (size g) j))) (x (at entry 0)) (ty (at entry 1))
               (vars (copy (at x 2))))
          (when (= (pos entry) (- highest k))
            (when (group? (at vars 0)) (set-at! vars 0 (at (at vars 0) 0)))
            (let* ((lam (fold (i 3 (size x)) (v (two "(" (node "lambda") vars)) (add v (at x i))))
                   (call (fold (i 0 (size params)) (v (one "(" lam)) (add v (at params i))))
                   (test (if (= (tag ty) "t") ty (iv-bin "typep" (at params 0) (iv-binding "quote" ty)))))
              (push! choices (two "(" test call)))) 0)) 0)
    (push! choices (two "(" (node "t") (one "(" (node "no-applicable-method"))))
    (add (add (two "(" (node "defun") (node (tag g))) params) choices)))
; The lexical target of a block or tagbody is a fresh node per activation.
; Catch tags instead use EQL, so separately constructed tags may match.
(defun dc-control? ((x node)) bool
  (let ((op (head x)))
    (and (group? x) (/= op "quote")
      (or (= op "throw") (= op "return") (= op "return-from") (= op "catch")
          (= op "go") (= op "tagbody") (= op "block") (= op "unwind-protect")
          (= op "error") (= op "ignore-errors") (= op "handler-case") (= op "condition-case")
          (fold (i 0 (size x)) (yes false) (or yes (dc-control? (at x i))))))))
(defun dc-flow? ((env node)) bool (found (lookup env "#flow")))
(defun dc-flow ((env node)) str (dialect-binding env "#flow"))
(defun dc-guard ((env node) (expr str)) str
  (if (dc-flow? env) (dialect-if (dialect-call "dl-pending" (dc-flow env)) (dialect-nil) expr) expr))
(defun dc-protect ((ctx node) (env node) (x node)) str
  (require (> (size x) 1) "E_ARITY: expected protected form")
  (let ((state-cell (dc-flow env)) (id (dialect-fresh ctx)) (saved (dialect-fresh ctx)))
    (dialect-let id (dialect-many ctx env (at x 1))
      (dialect-let saved (dialect-binary "at" state-cell "0")
        (dialect-call "progn" (cat4 (dialect-binary "dl-store" state-cell (dialect-nil)) " "
          (dialect-body ctx env x 2)
          (cat " " (dialect-call "dl-restore-exit" (cat4 state-cell " " saved (cat " " id))))))))))
(defun dc-land ((ctx node) (env node) (x node)) str
  (require (> (size x) 1) "E_ARITY: missing control tag")
  (let* ((catching (= (head x) "catch")) (id (dialect-fresh ctx)) (inner (copy env))
         (tag-value (if catching (dialect-expr ctx env (at x 1)) "(node \"target\")")))
    (unless catching (push! inner (one (cat "#block:" (get x 1)) (node id))))
    (dialect-let id tag-value
      (dialect-call "dl-land" (cat4 (dc-flow env) " " id
        (cat (if catching " \"throw\" " " \"return\" ") (dialect-body ctx inner x 2)))))))
(defun dc-exit ((ctx node) (env node) (x node)) str
  (let* ((op (head x)) (throwing (= op "throw")) (named (= op "return-from"))
         (index (if (= op "return") 1 2)))
    (require (and (>= (size x) index) (<= (size x) (+ 1 index))
                  (or (not throwing) (not (dialect-cl? ctx)) (= (size x) 3))) "E_ARITY: invalid exit")
    (let ((key (if throwing (dialect-expr ctx env (at x 1))
                  (dialect-binding env (cat "#block:" (if named (get x 1) "nil")))))
          (value (if (> (size x) index) (dialect-many ctx env (at x index)) (dialect-nil))))
      (dialect-call "dl-raise" (cat4 (dc-flow env) " " key
        (cat3 " " value (if throwing " \"throw\"" " \"return\"")))))))
(defun dc-block-body ((ctx node) (env node) (x node) (start i64) (outer i64) (name str)) str
  (if (and (dialect-cl? ctx) (dc-flow? env))
    (let* ((id (dialect-fresh ctx)) (inner (add (copy env) (one (cat "#block:" name) (node id)))))
      (dialect-let id "(node \"target\")"
        (dialect-call "dl-land" (cat4 (dc-flow env) " " id (cat " \"return\" " (dc-scope ctx inner x start outer (missing)))))))
    (dc-scope ctx env x start outer (missing))))
(defun dc-tagbody ((ctx node) (env node) (x node)) str
  (let* ((token (dialect-fresh ctx)) (pc (dialect-fresh ctx)) (cell (dc-flow env)) (inner (copy env))
         (blocks (one "" (node "("))) (cases (node "")))
    (fold (i 1 (size x)) (k 0)
      (let ((form (at x i)))
        (if (group? form) (push! (at blocks (- (size blocks) 1)) form)
          (progn
            (push! inner (one (cat "#go:" (tag form)) (node token)))
            (push! inner (one (cat "#pc:" (tag form)) (iv-num (size blocks))))
            (push! blocks (node "(")))) 0))
    (fold (i 0 (size blocks)) (k 0)
      (put cases (cat4 "((= (integer (tag " pc (cat3 ")) " (decimal i) ") ")
                   (cat (dialect-body ctx inner (at blocks i) 0) ")"))) 0)
    (let* ((branch (dialect-call "cond" (cat (join cases " ") " (else (node \"nil\"))")))
           (test (cat4 "(and (not (dl-pending " cell ")) (< (integer (tag " (cat4 pc ")) " (decimal (size blocks)) "))")))
           (step (cat4 "(if (dl-exit-p " cell " \"go\" "
             (cat4 token (cat4 ") (set-tag! " pc " (tag (dl-take-exit " cell)
                    (cat4 "))) (set-tag! " pc " (decimal (+ 1 (integer (tag " pc) "))))))"))))
      (dialect-let token "(node \"label\")" (dialect-let pc "(node \"0\")"
        (dialect-binary "progn" (dialect-call "while" (cat4 test " " branch (cat " " step))) (dialect-nil)))))))
(defun dc-handler ((ctx node) (env node) (x node)) str
  (let* ((ignore (= (head x) "ignore-errors")) (el (= (head x) "condition-case"))
         (p (if el 2 1)) (cell (dc-flow env)) (v (dialect-fresh ctx)) (err (dialect-fresh ctx)))
    (require (> (size x) p) "E_ARITY: missing protected form")
    (let* ((body (if ignore (dialect-body ctx env x 1) (dialect-many ctx env (at x p))))
           (end (if ignore
                  (dialect-if (dialect-binary "dl-match-condition" cell "\"error\"")
                    (if (dialect-cl? ctx)
                      (dialect-binary "dl-append" "(dl-append (node \"values\") (node \"nil\"))"
                        (dialect-call "dl-take-exit" cell))
                      (dialect-binary "progn" (dialect-call "dl-take-exit" cell) (dialect-nil))) v) v)))
      (dialect-let v body
        (if ignore end
          (fold (i (+ p 1) (size x)) (rest end)
            (let* ((cl (at x (- (+ (size x) p) i))) (inner (copy env)))
              (require (and (group? cl) (>= (size cl) 2)
                       (or el (and (group? (at cl 1)) (<= (size (at cl 1)) 1)))) "E_SYNTAX: handler clause")
              (let ((param (if el (get x 1) (head (at cl 1)))))
                (when (and (/= param "") (/= param "nil")) (push! inner (one param (node err))))
                (dialect-if (dialect-binary "dl-match-condition" cell (dialect-literal (head cl)))
                  (dialect-let err (dialect-call "dl-box" (dialect-call "dl-take-exit" cell))
                    (dialect-body ctx inner cl (if el 1 2))) rest)))))))))
(defun dialect-runtime () str "
; Native helpers for translated programs. Only reachable definitions are linked.
; Integers use canonical decimal tags. Other tags are nil, t, text, sym and pair.
(defun dl-truth ((v node)) bool (/= (tag v) \"nil\"))
(defun dl-bool ((b bool)) node (node (if b \"t\" \"nil\")))
(defun dl-box ((v node)) node (let ((box (node \"box\"))) (push! box v) box))
(defun dl-store ((box node) (v node)) node (set-at! box 0 (share v)) v)
(defun dl-load ((box node)) node
  (when (= (tag (at box 0)) \"unbound\") (error \"unbound global variable\")) (at box 0))
(defun dl-text ((s str)) node (let ((v (node \"text\"))) (push! v (node s)) v))
(defun dl-string ((v node)) str
  (unless (= (tag v) \"text\") (error \"expected string\")) (tag (at v 0)))
(defun dl-pair ((x node) (y node)) node
  (let ((v (node \"pair\"))) (push! v x) (push! v y) v))
(defun dl-part ((v node) (i i64)) node
  (if (dl-truth v)
    (progn (unless (= (tag v) \"pair\") (error \"expected list\")) (at v i)) v))
(defun dl-map ((fn (fn (node) node)) (xs node)) node
  (let* ((p (dl-box xs)) (end (node \"nil\")) (head (dl-pair end end)) (tail (dl-box head)))
    (while (dl-truth (at p 0))
      (let ((cell (dl-pair (funcall fn (dl-part (at p 0) 0)) end)))
        (set-at! (at tail 0) 1 (share cell))
        (dl-store tail cell)
        (dl-store p (dl-part (at p 0) 1))))
    (at head 1)))
(defun dl-rev-onto ((xs node) (ys node)) node
  (let ((p (dl-box xs)) (out (dl-box ys)))
    (while (dl-truth (at p 0))
      (dl-store out (dl-pair (dl-part (at p 0) 0) (at out 0)))
      (dl-store p (dl-part (at p 0) 1)))
    (at out 0)))
(defun dl-nth ((idx node) (xs node)) node
  (dl-part (dl-nthcdr idx xs) 0))
(defun dl-equal ((a node) (b node)) bool
  (if (and (= (tag a) \"pair\") (= (tag b) \"pair\"))
    (let ((p (dl-box a)) (q (dl-box b)) (ok (node \"yes\")))
      (while (and (= (tag (at p 0)) \"pair\") (= (tag (at q 0)) \"pair\")
                  (not (same-node? (at p 0) (at q 0))) (= (tag ok) \"yes\"))
        (unless (dl-equal (at (at p 0) 0) (at (at q 0) 0)) (set-tag! ok \"no\"))
        (dl-store p (at (at p 0) 1)) (dl-store q (at (at q 0) 1)))
      (and (= (tag ok) \"yes\") (or (same-node? (at p 0) (at q 0)) (dl-equal-value (at p 0) (at q 0)))))
    (dl-equal-value a b)))
(defun dl-equal-value ((a node) (b node)) bool
  (and (= (tag a) (tag b))
       (cond ((dl-float? a) (dl-equal (at a 0) (at b 0)))
             ((or (= (tag a) \"ratio\") (= (tag a) \"complex\"))
              (and (dl-equal (at a 0) (at b 0)) (dl-equal (at a 1) (at b 1))))
             ((= (tag a) \"bits\") (dl-vector-equal a b))
             ((or (= (tag a) \"vector\") (= (tag a) \"array\") (= (tag a) \"instance\")
                  (= (tag a) \"closure\")) (same-node? a b))
             ((= (size a) 1) (= (tag (at a 0)) (tag (at b 0))))
             (else true))))
(defun dl-eq ((a node) (b node)) bool
  (if (or (= (tag a) \"pair\") (= (tag a) \"text\") (= (tag a) \"closure\") (= (tag a) \"bits\")
          (= (tag a) \"vector\")) (same-node? a b) (dl-equal a b)))
(defun dl-kind ((v node) (op str)) bool
  (cond ((= op \"stringp\") (= (tag v) \"text\"))
        ((= op \"symbolp\") (or (= (tag v) \"nil\") (= (tag v) \"t\") (= (tag v) \"sym\")))
        ((= op \"consp\") (= (tag v) \"pair\"))
        ((= op \"atom\") (/= (tag v) \"pair\"))
        (else (or (= (tag v) \"nil\") (= (tag v) \"pair\")))))
(defun dl-length ((v node)) node
  (if (= (tag v) \"text\")
    (let ((s (dl-string v)))
      (node (decimal (fold (i 0 (bytes s)) (n 0)
        (if (= (logand (byte-at s i) 192) 128) n (+ n 1))))))
    (let ((p (dl-box v)) (n (node \"0\")))
      (while (dl-truth (at p 0))
        (dl-store p (dl-part (at p 0) 1))
        (set-tag! n (decimal (+ 1 (integer (tag n))))))
      n)))

; Use machine arithmetic when representable. On overflow, operate on magnitudes.
(defun dl-number? ((v node)) bool
  (let ((b (byte-at (tag v) 0))) (or (= b 45) (and (>= b 48) (<= b 57)))))
(defun dl-number ((v node)) str
  (unless (dl-number? v) (error \"expected integer\")) (tag v))
(defun dl-neg? ((s str)) bool (= (byte-at s 0) 45))
(defun dl-mag ((s str)) str (if (dl-neg? s) (slice s 1 (bytes s)) s))
(defun dl-sign ((s str) (neg bool)) str (if (and neg (/= s \"0\")) (cat \"-\" s) s))
(defun dl-mag-cmp ((a str) (b str)) i64
  (if (/= (bytes a) (bytes b)) (- (bytes a) (bytes b))
    (fold (i 0 (bytes a)) (diff 0)
      (if (= diff 0) (- (byte-at a i) (byte-at b i)) diff))))
(defun dl-cmp ((x node) (y node)) i64
  (let ((a (dl-number x)) (b (dl-number y)))
    (cond ((/= (dl-neg? a) (dl-neg? b)) (if (dl-neg? a) -1 1))
          ((dl-neg? a) (dl-mag-cmp (dl-mag b) (dl-mag a)))
          (else (dl-mag-cmp a b)))))
(defun dl-digit ((s str) (i i64)) i64
  (if (< i (bytes s)) (- (byte-at s (- (- (bytes s) 1) i)) 48) 0))
; Decimal limbs keep products and carries below 10^18 in signed i64.
(defun dl-limb ((s str) (k i64)) i64
  (let ((end (- (bytes s) (* k 9))))
    (if (<= end 0) 0 (integer (slice s (if (< end 9) 0 (- end 9)) end)))))
(defun dl-pad ((digits str)) str (cat (slice \"000000000\" (bytes digits) 9) digits))
(defun dl-combine ((a str) (b str) (factor i64)) str
  (let* ((digits (node \"\")) (n (/ (+ 8 (if (> (bytes a) (bytes b)) (bytes a) (bytes b))) 9))
         (carry (fold (i 0 n) (c 0)
           (let ((v (+ c (dl-limb a i) (* factor (dl-limb b i)))))
             (push! digits (node (decimal (rem (+ v 1000000000) 1000000000))))
             (if (< v 0) -1 (/ v 1000000000))))))
    (fold (i 0 n) (acc (decimal carry))
      (let ((d (tag (at digits (- (- n 1) i)))))
        (if (= acc \"0\") d (cat acc (dl-pad d)))))))
(defun dl-add ((x node) (y node)) node
  (let ((a (dl-number x)) (b (dl-number y)))
    (if (and (integer? a) (integer? b)
             (or (/= (dl-neg? a) (dl-neg? b))
                 (= (< (+ (integer a) (integer b)) 0) (dl-neg? a))))
      (node (decimal (+ (integer a) (integer b))))
      (let ((u (dl-mag a)) (v (dl-mag b)))
        (node (cond ((= (dl-neg? a) (dl-neg? b)) (dl-sign (dl-combine u v 1) (dl-neg? a)))
                    ((>= (dl-mag-cmp u v) 0) (dl-sign (dl-combine u v -1) (dl-neg? a)))
                    (else (dl-sign (dl-combine v u -1) (dl-neg? b)))))))))
(defun dl-neg ((x node)) node
  (let ((a (dl-number x))) (node (dl-sign (dl-mag a) (not (dl-neg? a))))))
(defun dl-sub ((x node) (y node)) node (dl-add x (dl-neg y)))
(defun dl-min ((x node) (y node)) node (if (<= (dl-cmp x y) 0) x y))
(defun dl-max ((x node) (y node)) node (if (>= (dl-cmp x y) 0) x y))
(defun dl-mul ((x node) (y node)) node
  (let ((a (dl-number x)) (b (dl-number y)))
    (cond ((or (= a \"0\") (= b \"0\")) (node \"0\"))
          ((= a \"1\") y) ((= b \"1\") x)
          ((= a \"-1\") (dl-neg y)) ((= b \"-1\") (dl-neg x))
          ((and (integer? a) (integer? b)
                (= (/ (* (integer a) (integer b)) (integer a)) (integer b)))
           (node (decimal (* (integer a) (integer b)))))
          (else (let* ((u (dl-mag a)) (v (dl-mag b)) (n (/ (+ (bytes v) 8) 9))
                       (product (fold (i 0 n) (p \"0\")
                                  (dl-combine (if (= p \"0\") p (cat p \"000000000\")) u (dl-limb v (- (- n 1) i))))))
                  (node (dl-sign product (/= (dl-neg? a) (dl-neg? b)))))))))
(defun dl-expt ((x node) (y node)) node
  (let ((n (integer (dl-number y))))
    (dl-number x)
    (when (< n 0) (error \"negative exponent is unsupported\"))
    (if (= n 0) (node \"1\")
      (let* ((half (dl-expt x (node (decimal (/ n 2))))) (sq (dl-mul half half)))
        (if (= (rem n 2) 0) sq (dl-mul sq x))))))
(defun dl-div ((x node) (y node) (op str)) node
  (cond ((= op \"truncate\")
         (if (or (dl-float? x) (dl-float? y)) (dl-qmath x y \"/\") (at (dl-divmod x y) 0)))
        ((= op \"mod\") (at (dl-quotient x y \"floor\") 1))
        (else (at (dl-quotient x y \"truncate\") 1))))

(defun dl-quoted ((s str)) str
  (cat (fold (i 0 (bytes s)) (out \"\\\"\")
         (let ((b (byte-at s i)))
           (cat out (cat (if (or (= b 34) (= b 92)) \"\\\\\" \"\") (slice s i (+ 1 i)))))) \"\\\"\"))
(defun dl-show ((v node) (cl bool) (escape bool)) str
  (cond ((= (tag v) \"text\") (if escape (dl-quoted (dl-string v)) (dl-string v)))
        ((dl-float? v) (dl-float-show v cl))
        ((= (tag v) \"complex\")
         (cat \"#C(\" (cat (dl-show (at v 0) cl escape) (cat \" \" (cat (dl-show (at v 1) cl escape) \")\")))))
        ((= (tag v) \"char\")
         (let ((c (tag (at v 0))))
           (if escape (cat \"#\\\\\" (cond ((= c \" \") \"Space\") ((= c \"\\n\") \"Newline\")
                   ((= c \"\\t\") \"Tab\") ((= c \"\\r\") \"Return\") (else c))) c)))
        ((= (tag v) \"bits\") (dl-bit-show v))
        ((= (tag v) \"ratio\") (cat (tag (at v 0)) (cat \"/\" (tag (at v 1)))))
        ((= (tag v) \"vector\")
         (let ((items (node \"\")))
           (fold (i 0 (size v)) (n 0) (push! items (node (dl-show (at v i) cl escape))) 0)
           (cat (if cl \"#(\" \"[\") (cat (join items \" \") (if cl \")\" \"]\")))))
        ((= (tag v) \"sym\") (tag (at v 0)))
        ((= (tag v) \"pair\")
         (let ((p (dl-box v)) (items (node \"\")))
           (while (= (tag (at p 0)) \"pair\")
             (push! items (node (dl-show (at (at p 0) 0) cl escape)))
             (dl-store p (at (at p 0) 1)))
           (when (dl-truth (at p 0))
             (push! items (node \".\")) (push! items (node (dl-show (at p 0) cl escape))))
           (cat \"(\" (cat (join items \" \") \")\"))))
        ((and cl (= (tag v) \"t\")) \"T\")
        ((and cl (= (tag v) \"nil\")) \"NIL\")
        (else (tag v))))
(defun dl-output ((v node) (cl bool) (op str)) node
  (let ((s (dl-show v cl (/= op \"princ\"))))
    (when (= op \"print\") (write \"\\n\"))
    (write s)
    (when (= op \"print\") (write (if cl \" \" \"\\n\"))) v))
(defun dl-append ((vs node) (v node)) node (push! vs v) vs)
(defun dl-format ((fmt node) (vs node) (cl bool)) node
  (let* ((s (dl-string fmt)) (marker (if cl 126 37)) (out (node \"\")) (k (node \"0\"))
         (start (fold (i 0 (bytes s)) (from 0)
           (if (or (< i from) (/= (byte-at s i) marker)) from
             (let ((j (+ i 1)))
               (when (>= j (bytes s)) (error \"incomplete format directive\"))
               (push! out (node (slice s from i)))
               (let* ((raw (slice s j (+ j 1))) (op (if cl (lower raw) raw)))
                 (cond ((= (byte-at s j) marker) (push! out (node raw)))
                       ((and cl (= op \"%\")) (push! out (node \"\\n\")))
                       (else
                        (let ((idx (integer (tag k))))
                          (when (>= idx (size vs)) (error \"missing format argument\"))
                          (set-tag! k (decimal (+ idx 1)))
                          (let ((v (at vs idx)))
                            (push! out (node
                              (cond ((= op \"d\") (dl-number v))
                                    ((= op (if cl \"a\" \"s\")) (dl-show v cl false))
                                    ((= op (if cl \"s\" \"S\")) (dl-show v cl true))
                                    (else (error (cat \"unsupported format directive \" op)) \"\")))))))))
               (+ j 1))))))
    (push! out (node (slice s start (bytes s)))) (dl-text (join out \"\"))))
(defun dl-message ((v node)) node (console \"stderr\" (cat (dl-string v) \"\\n\")) v)
(defun dl-display ((v node)) node (write (dl-string v)) (node \"nil\"))
; Runtime shared by the two standalone dialects. A result packet carries
; zero or several CL values. Ordinary single values need no wrapper.
(defun dl-primary ((v node)) node
  (if (= (tag v) \"values\") (if (= (size v) 0) (node \"nil\") (at v 0)) v))
(defun dl-values ((v node)) node
  (if (= (tag v) \"values\") v (dl-append (node \"values\") v)))
(defun dl-get ((args node) (i i64)) node
  (if (< i (size args)) (at args i) (node \"nil\")))
(defun dl-pack ((out node) (xs node)) node
  (let ((p (dl-box xs)))
    (while (dl-truth (at p 0))
      (push! out (dl-part (at p 0) 0))
      (dl-store p (dl-part (at p 0) 1))) out))
(defun dl-suffix ((args node) (start i64)) node
  (fold (i start (size args)) (tail (node \"nil\"))
    (dl-pair (at args (- (- (size args) 1) (- i start))) tail)))
(defun dl-packet-append ((out node) (v node)) node
  (if (= (tag v) \"values\")
    (fold (i 0 (size v)) (args out) (dl-append args (at v i)))
    (dl-append out v)))
(defun dl-require-arity ((args node) (lo i64) (hi i64)) unit
  (when (or (< (size args) lo) (and (>= hi 0) (> (size args) hi)))
    (error \"E_ARITY: wrong number of arguments\")))
(defun dl-key-index ((args node) (start i64) (key str)) i64
  (fold (j 0 (/ (- (size args) start) 2)) (found-index -1)
    (let* ((i (+ start (* 2 j))) (k (at args i)))
      (if (and (< found-index 0) (= (tag k) \"sym\") (= (tag (at k 0)) key)) (+ i 1) found-index))))
(defun dl-keys ((args node) (start i64) (keys node) (allow bool)) unit
  (when (> (size args) start)
    (unless (= 0 (rem (- (size args) start) 2)) (error \"E_ARITY: unpaired keyword\"))
    (let ((a (dl-key-index args start \":ALLOW-OTHER-KEYS\")))
      (unless (or allow (and (>= a 0) (dl-truth (at args a))))
        (fold (j 0 (/ (- (size args) start) 2)) (n 0)
          (let ((k (at args (+ start (* j 2)))))
            (unless (and (= (tag k) \"sym\")
                         (or (= (tag (at k 0)) \":ALLOW-OTHER-KEYS\")
                             (fold (i 0 (size keys)) (ok false)
                               (or ok (= (tag (at keys i)) (tag (at k 0)))))))
              (error \"E_ARITY: unknown keyword\")) 0))))))
(defun dl-rplac ((pair node) (index i64) (value node)) node
  (unless (= (tag pair) \"pair\") (error \"expected cons\"))
  (set-at! pair index value) pair)
(defun dl-copy-tree ((v node)) node
  (if (= (tag v) \"pair\") (dl-pair (dl-copy-tree (at v 0)) (dl-copy-tree (at v 1))) v))
(defun dl-nthcdr ((n node) (xs node)) node
  (let ((p (dl-box xs)) (i (node \"0\")))
    (when (dl-neg? (dl-number n)) (error \"negative list index\"))
    (while (and (dl-truth (at p 0)) (< (dl-cmp i n) 0))
      (dl-store p (dl-part (at p 0) 1))
      (set-tag! i (decimal (+ 1 (integer (tag i))))))
    (at p 0)))
(defun dl-member ((item node) (xs node) (test str) (assoc bool)) node
  (let ((p (dl-box xs)) (answer (dl-box (node \"nil\"))))
    (while (and (dl-truth (at p 0)) (not (dl-truth (at answer 0))))
      (let* ((v (dl-part (at p 0) 0)) (k (if assoc (dl-part v 0) (share v))))
        (when (and (or (not assoc) (dl-truth v))
                   (if (= test \"equal\") (dl-equal item k) (dl-eq item k)))
          (dl-store answer (if assoc v (at p 0))))
        (dl-store p (dl-part (at p 0) 1))))
    (at answer 0)))
(defun dl-vector ((args node)) node
  (fold (i 0 (size args)) (out (node \"vector\")) (dl-append out (at args i))))
(defun dl-make-vector ((n node) (v node)) node
  (let ((len (integer (dl-number n))))
    (when (< len 0) (error \"negative vector length\"))
    (fold (i 0 len) (out (node \"vector\")) (dl-append out v))))
(defun dl-index ((v node) (i node)) i64
  (let ((k (integer (dl-number i))))
    (unless (and (or (= (tag v) \"vector\") (= (tag v) \"bits\")) (<= 0 k) (< k (size v))) (error \"invalid vector access\")) k))
(defun dl-aset ((v node) (index node) (item node)) node
  (when (and (= (tag v) \"bits\") (not (or (= (tag item) \"0\") (= (tag item) \"1\")))) (error \"expected bit\"))
  (set-at! v (dl-index v index) (share item)) item)
(defun dl-aref ((v node) (index node)) node (at v (dl-index v index)))
(defun dl-elt ((v node) (index node)) node
  (if (= (tag v) \"vector\") (dl-aref v index) (dl-nth index v)))
(defun dl-reduce ((xs node) (step (fn (node node) node)) (init node) (supplied bool)) node
  (let* ((args (if (= (tag xs) \"vector\") xs (dl-pack (node \"args\") xs)))
         (first (if supplied 0 1)))
    (when (and (not supplied) (= (size args) 0)) (error \"empty reduction without initial value\"))
    (fold (i first (size args)) (acc (if supplied init (at args 0)))
      (dl-primary (funcall step acc (at args i))))))

; Exact signed quotient and remainder. The long-division path keeps the
; partial remainder smaller than ten times the divisor (at most 9 steps).
(defun dl-divmod ((x node) (y node)) node
  (let* ((a (dl-number x)) (b (dl-number y)) (u (dl-mag a)) (v (dl-mag b)))
    (when (= b \"0\") (error \"division by zero\"))
    (cond
      ((= b \"1\") (dl-pair x (node \"0\")))
      ((= b \"-1\") (dl-pair (dl-neg x) (node \"0\")))
      ((and (integer? a) (integer? b))
       (dl-pair (node (decimal (/ (integer a) (integer b)))) (node (decimal (rem (integer a) (integer b))))))
      ((< (dl-mag-cmp u v) 0) (dl-pair (node \"0\") x))
      (else
      (let* ((start (- (bytes v) 1)) (r (node (if (= start 0) \"0\" (slice u 0 start))))
             (q (fold (i start (bytes u)) (digits \"\")
                  (let ((d (node \"0\")) (next (slice u i (+ 1 i))))
                    (set-tag! r (if (= (tag r) \"0\") next (cat (tag r) next)))
                    (while (>= (dl-mag-cmp (tag r) v) 0)
                      (set-tag! r (dl-combine (tag r) v -1))
                      (set-tag! d (decimal (+ 1 (integer (tag d))))))
                    (if (and (= digits \"\") (= (tag d) \"0\")) \"\" (cat digits (tag d)))))))
        (dl-pair (node (dl-sign (if (= q \"\") \"0\" q) (/= (dl-neg? a) (dl-neg? b))))
                 (node (dl-sign (tag r) (dl-neg? a)))))))))
; Switch to machine remainders as soon as both magnitudes fit.
(defun dl-gcd-int ((a i64) (b i64)) i64
  (if (= b 0) a (dl-gcd-int b (rem a b))))
; Batch Euclidean steps using leading digits. Every matrix step swaps
; rows and subtracts a multiple of the new first row, preserving the GCD
; even if the estimated quotient differs from the full-width quotient.
; Accept a batch only if both absolute values strictly decrease.
(defun dl-gcd-combine ((x str) (y str) (a i64) (b i64)) str
  (let ((u (dl-combine \"0\" x (if (< a 0) (- a) a)))
        (v (dl-combine \"0\" y (if (< b 0) (- b) b))))
    (if (< (dl-mag-cmp u v) 0) (dl-combine v u -1) (dl-combine u v -1))))
(defun dl-gcd-steps ((pair node) (x i64) (y i64) (a i64) (b i64) (c i64) (d i64)) bool
  (let ((q (if (= y 0) 0 (/ x y))))
    (if (and (> q 0) (<= q 100000000)
             (<= -100000000 (- a (* q c))) (<= (- a (* q c)) 100000000)
             (<= -100000000 (- b (* q d))) (<= (- b (* q d)) 100000000))
      (dl-gcd-steps pair y (rem x y) c d (- a (* q c)) (- b (* q d)))
      (and (/= a 0) (/= b 0)
        (let* ((u (tag (at pair 0))) (v (tag (at pair 1))) (r (dl-gcd-combine u v a b))
               (s (dl-gcd-combine u v c d)) (order (dl-mag-cmp r s))
               (high (if (< order 0) s r)) (low (if (< order 0) r s)))
          (and (< (dl-mag-cmp high u) 0) (< (dl-mag-cmp low v) 0)
            (progn (set-at! pair 0 (node high)) (set-at! pair 1 (node low)) true)))))))
(defun dl-gcd-batch ((pair node)) bool
  (let* ((u (tag (at pair 0))) (v (tag (at pair 1))) (n (- (bytes v) (- (bytes u) 17))))
    (and (>= (bytes u) 19) (<= 10 n) (<= n 17)
      (dl-gcd-steps pair (integer (slice u 0 17)) (integer (slice v 0 n)) 1 0 0 1))))
(defun dl-gcd ((x node) (y node)) node
  (let ((p (dl-pair (node (dl-mag (dl-number x))) (node (dl-mag (dl-number y))))))
    (while (and (/= (tag (at p 1)) \"0\")
                (not (and (integer? (tag (at p 0))) (integer? (tag (at p 1))))))
      (unless (dl-gcd-batch p)
        (let ((r (at (dl-divmod (at p 0) (at p 1)) 1)))
          (set-at! p 0 (at p 1)) (set-at! p 1 r))))
    (if (= (tag (at p 1)) \"0\") (at p 0)
      (node (decimal (dl-gcd-int (integer (tag (at p 0))) (integer (tag (at p 1)))))))))
(defun dl-lcm ((x node) (y node)) node
  (if (or (= (dl-number x) \"0\") (= (dl-number y) \"0\")) (node \"0\")
    (node (dl-mag (tag (dl-mul (at (dl-divmod x (dl-gcd x y)) 0) y))))))
(defun dl-rational? ((v node)) bool (or (dl-number? v) (= (tag v) \"ratio\")))
(defun dl-num ((v node)) node
  (cond ((dl-float? v) (dl-num (at v 0))) ((= (tag v) \"ratio\") (at v 0)) (else (dl-number v) v)))
(defun dl-den ((v node)) node
  (cond ((dl-float? v) (dl-den (at v 0))) ((= (tag v) \"ratio\") (at v 1)) (else (dl-number v) (node \"1\"))))
(defun dl-ratio ((n node) (d node)) node
  (when (= (dl-number d) \"0\") (error \"division by zero\"))
  (if (= (tag d) \"1\") n
    (let* ((g (dl-gcd n d)) (a (at (dl-divmod n g) 0)) (b (at (dl-divmod d g) 0))
           (top (if (dl-neg? (tag b)) (dl-neg a) a)) (bottom (node (dl-mag (tag b)))))
      (if (= (tag bottom) \"1\") top (dl-append (dl-append (node \"ratio\") top) bottom)))))
(defun dl-qcmp ((x node) (y node)) i64
  (if (and (dl-number? x) (dl-number? y)) (dl-cmp x y)
    (let ((a (dl-num x)) (b (dl-den x)) (c (dl-num y)) (d (dl-den y)))
      (if (= (tag b) (tag d)) (dl-cmp a c)
        (dl-cmp (dl-mul a d) (dl-mul c b))))))
(defun dl-exact-op ((x node) (y node) (op str)) node
  (cond
    ((= op \"min\") (if (<= (dl-qcmp x y) 0) x y))
    ((= op \"max\") (if (>= (dl-qcmp x y) 0) x y))
    ((and (dl-number? x) (dl-number? y) (/= op \"/\"))
     (cond ((= op \"+\") (dl-add x y)) ((= op \"-\") (dl-sub x y)) (else (dl-mul x y))))
    (else
      (let ((a (dl-num x)) (b (dl-den x)) (c (dl-num y)) (d (dl-den y)))
        (cond ((= op \"/\") (dl-ratio (dl-mul a d) (dl-mul b c)))
              ((= op \"*\") (dl-ratio (dl-mul a c) (dl-mul b d)))
              ((= (tag b) (tag d)) (dl-ratio (if (= op \"+\") (dl-add a c) (dl-sub a c)) b))
              (else (let ((p (dl-mul a d)) (q (dl-mul b c)))
                      (dl-ratio (if (= op \"+\") (dl-add p q) (dl-sub p q)) (dl-mul b d)))))))))
(defun dl-quotient ((x node) (y node) (op str)) node
  (let* ((a (dl-mul (dl-num x) (dl-den y))) (b (dl-mul (dl-den x) (dl-num y)))
         (qr (dl-divmod a b)) (q (at qr 0)) (r (at qr 1))
         (negative (/= (dl-neg? (tag a)) (dl-neg? (tag b))))
         (adjust (and (/= (tag r) \"0\") (or (and negative (= op \"floor\"))
                     (and (not negative) (= op \"ceiling\"))
                     (and (= op \"round\")
                       (let ((cmp (dl-mag-cmp (tag (dl-mul r (node (if (dl-neg? (tag r)) \"-2\" \"2\")))) (dl-mag (tag b)))))
                         (or (> cmp 0) (and (= cmp 0) (= (rem (dl-digit (tag q) 0) 2) 1))))))))
         (v (if adjust (dl-add q (node (if negative \"-1\" \"1\"))) q)))
    (dl-append (dl-append (node \"values\") v)
      (if (and (dl-number? x) (dl-number? y))
        (if adjust (if negative (dl-add r y) (dl-sub r y)) r)
        (dl-qmath x (dl-qmath y v \"*\") \"-\")))))
(defun dl-qpow ((x node) (power node)) node
  (let* ((s (dl-number power)) (n (node (dl-mag s)))
         (a (dl-expt (dl-num x) n)) (b (dl-expt (dl-den x) n)))
    (if (dl-neg? s) (dl-ratio b a) (dl-ratio a b))))
(defun dl-comparison ((args node) (op str)) node
  (dl-require-arity args 1 -1)
  (fold (i 0 (size args)) (n 0)
    (unless (if (or (= op \"=\") (= op \"/=\")) (dl-numeric? (at args i)) (dl-real? (at args i)))
      (error \"expected number\")) 0)
  (dl-bool (fold (i 1 (size args)) (ok true)
    (and ok
      (if (= op \"/=\")
        (fold (j 0 i) (distinct true)
          (and distinct (not (dl-number-equal (at args j) (at args i)))))
        (if (= op \"=\") (dl-number-equal (at args (- i 1)) (at args i))
          (let ((d (dl-qcmp (at args (- i 1)) (at args i))))
            (cond ((= op \"<\") (< d 0)) ((= op \">\") (> d 0))
                  ((= op \"<=\") (<= d 0)) (else (>= d 0))))))))))
(defun dl-math ((op str) (args node)) node
  (let ((n (size args)))
    (cond
      ((or (= op \"gcd\") (= op \"lcm\"))
       (fold (i 0 n) (v (node (if (= op \"gcd\") \"0\" \"1\")))
         (if (= op \"gcd\") (dl-gcd v (at args i)) (dl-lcm v (at args i)))))
      ((= n 0)
       (unless (or (= op \"+\") (= op \"*\")) (error \"E_ARITY: missing number\"))
       (node (if (= op \"+\") \"0\" \"1\")))
      ((= n 1)
       (let ((v (at args 0)))
         (unless (dl-numeric? v) (error \"expected number\"))
         (cond ((= op \"-\") (dl-qmath (node \"0\") v \"-\"))
               ((= op \"/\") (dl-qmath (node \"1\") v \"/\")) (else v))))
      (else (fold (i 1 n) (v (at args 0)) (dl-qmath v (at args i) op))))))
(defun dl-vlength ((v node)) node
  (if (or (= (tag v) \"vector\") (= (tag v) \"bits\")) (node (decimal (size v))) (dl-length v)))
(defun dl-list-copy ((xs node)) node
  (let ((p (dl-box xs)) (r (dl-box (node \"nil\"))))
    (while (= (tag (at p 0)) \"pair\")
      (dl-store r (dl-pair (at (at p 0) 0) (at r 0)))
      (dl-store p (at (at p 0) 1)))
    (dl-rev-onto (at r 0) (at p 0))))
(defun dl-vector-equal ((a node) (b node)) bool
  (and (= (size a) (size b)) (fold (i 0 (size a)) (ok true) (and ok (dl-equal (at a i) (at b i))))))
(defun dl-tail-list ((args node) (star bool)) node
  (if star
    (progn (dl-require-arity args 1 -1)
      (fold (i 1 (size args)) (tail (at args (- (size args) 1)))
        (dl-pair (at args (- (- (size args) i) 1)) tail)))
    (dl-suffix args 0)))
(defun dl-concat-lists ((args node)) node
  (let ((n (size args)))
    (if (= n 0) (node \"nil\")
      (fold (i 1 n) (tail (at args (- n 1)))
        (dl-rev-onto (dl-rev-onto (at args (- (- n 1) i)) (node \"nil\")) tail)))))
(defun dl-last ((xs node) (count node)) node
  (let ((n (node \"0\")) (p (dl-box xs)) (q (dl-box xs)))
    (when (dl-neg? (dl-number count)) (error \"negative list count\"))
    (unless (dl-kind xs \"listp\") (error \"expected list\"))
    (while (and (= (tag (at p 0)) \"pair\") (< (dl-cmp n count) 0))
      (dl-store p (at (at p 0) 1))
      (set-tag! n (decimal (+ 1 (integer (tag n))))))
    (while (= (tag (at p 0)) \"pair\")
      (dl-store p (at (at p 0) 1)) (dl-store q (at (at q 0) 1)))
    (at q 0)))
(defun dl-abs-exact ((v node)) node
  (dl-ratio (node (dl-mag (tag (dl-num v)))) (dl-den v)))
(defun dl-mutate ((pair node) (index i64) (v node) (return-cons bool)) node
  (dl-rplac pair index v) (if return-cons pair v))
(defun dl-apply-builtin ((op str) (args node)) node
  (cond
    ((= op \"values\") (set-tag! args \"values\") args)
    ((= op \"list\") (dl-suffix args 0))
    ((= op \"list*\") (dl-tail-list args true))
    ((= op \"append\") (dl-concat-lists args))
    ((or (= op \"+\") (= op \"-\") (= op \"*\") (= op \"/\") (= op \"gcd\") (= op \"lcm\")
         (= op \"max\") (= op \"min\")) (dl-math op args))
    (else (error (cat \"unsupported function \" op)) (node \"nil\"))))

; A dynamic binding stack belongs to the program, not to the closure
; capturing a lexical reference. Each entry contains the shared variable
; cell and a link to the previous environment.
(defun dl-special-push ((state-box node) (name str) (cell node)) unit
  (dl-store state-box (dl-append (dl-append (node name) cell) (dl-load state-box)))
  (assert true))
(defun dl-special ((state-box node) (name str)) node
  (let ((p (dl-box (dl-load state-box))))
    (while (and (> (size (at p 0)) 0) (/= name (tag (at p 0))))
      (dl-store p (at (at p 0) 1)))
    (when (= (size (at p 0)) 0) (error (cat \"unbound special variable \" name)))
    (at (at p 0) 0)))
(defun dl-symbol-name ((v node)) str
  (cond ((= (tag v) \"sym\") (tag (at v 0))) ((= (tag v) \"t\") \"T\") ((= (tag v) \"nil\") \"NIL\")
        (else (error \"expected symbol\") \"\")))
(defun dl-typep ((v node) (ty node)) bool
  (dl-check-type v (if (= (tag ty) \"class\") (at ty 0) ty)))
(defun dl-check-type ((v node) (ty node)) bool
  (if (= (tag ty) \"pair\")
    (let ((op (lower (dl-symbol-name (at ty 0)))) (rest (at ty 1)))
      (cond
        ((= op \"eql\") (dl-eq v (dl-part rest 0)))
        ((= op \"not\") (not (dl-typep v (dl-part rest 0))))
        ((or (= op \"and\") (= op \"or\"))
         (let ((args (dl-pack (node \"args\") rest)))
           (fold (i 0 (size args)) (b (= op \"and\"))
             (if (= op \"and\") (and b (dl-typep v (at args i))) (or b (dl-typep v (at args i)))))))
        ((= op \"member\") (dl-truth (dl-member v rest \"eq\" false)))
        ((or (= op \"vector\") (= op \"simple-vector\") (= op \"string\") (= op \"simple-string\"))
         (let* ((args (dl-pack (node \"args\") rest)) (item (dl-get args 0))
                (dim (if (= op \"vector\") 1 0))
                (limit (dl-get args dim)))
           (and (dl-typep v (at ty 0))
             (or (/= op \"vector\") (= (size args) 0)
                 (and (dl-kind item \"symbolp\")
                   (let ((s (lower (dl-symbol-name item))))
                     (or (= s \"*\") (and (= s \"t\") (= (tag v) \"vector\"))
                         (and (= s \"bit\") (= (tag v) \"bits\"))
                         (and (or (= s \"character\") (= s \"base-char\")) (= (tag v) \"text\"))))))
             (or (<= (size args) dim) (and (dl-kind limit \"symbolp\") (= (dl-symbol-name limit) \"*\"))
                 (= (tag (dl-vlength v)) (tag limit))))))
        ((= op \"cons\") (and (= (tag v) \"pair\")
          (or (not (dl-truth rest))
              (and (dl-typep (at v 0) (dl-part rest 0))
                   (or (not (dl-truth (dl-part rest 1))) (dl-typep (at v 1) (dl-part (dl-part rest 1) 0)))))))
        (else (error (cat \"unsupported compound type \" op)) false)))
    (let ((op (lower (dl-symbol-name ty))) (kind (tag v)))
      (cond ((or (= op \"t\") (= op \"*\")) true)
            ((= op \"nil\") false)
            ((= op \"null\") (= kind \"nil\"))
            ((= op \"boolean\") (or (= kind \"t\") (= kind \"nil\")))
            ((= op \"cons\") (= kind \"pair\"))
            ((= op \"atom\") (/= kind \"pair\"))
            ((or (= op \"vector\") (= op \"array\") (= op \"simple-array\"))
             (or (= kind \"vector\") (= kind \"text\") (= kind \"bits\") (and (/= op \"vector\") (= kind \"array\"))))
            ((or (= op \"bit-vector\") (= op \"simple-bit-vector\")) (= kind \"bits\"))
            ((= op \"simple-vector\") (= kind \"vector\"))
            ((= op \"sequence\") (or (= kind \"vector\") (= kind \"text\") (= kind \"pair\") (= kind \"nil\")))
            ((= op \"list\") (or (= kind \"nil\") (= kind \"pair\")))
            ((= op \"symbol\") (dl-kind v \"symbolp\"))
            ((= op \"keyword\") (and (= kind \"sym\") (= (byte-at (tag (at v 0)) 0) 58)))
            ((or (= op \"string\") (= op \"simple-string\") (= op \"simple-base-string\") (= op \"base-string\")) (= kind \"text\"))
            ((or (= op \"character\") (= op \"base-char\")) (= kind \"char\"))
            ((= op \"function\") (= kind \"closure\"))
            ((or (= op \"integer\") (= op \"signed-byte\")) (dl-number? v))
            ((= op \"ratio\") (= kind \"ratio\"))
            ((= op \"fixnum\") (integer? kind))
            ((= op \"bignum\") (and (dl-number? v) (not (integer? kind))))
            ((= op \"number\") (dl-numeric? v)) ((= op \"real\") (dl-real? v))
            ((= op \"rational\") (dl-rational? v)) ((= op \"complex\") (= kind \"complex\"))
            ((= op \"float\") (dl-float? v))
            ((or (= op \"single-float\") (= op \"short-float\")) (= kind \"single\"))
            ((or (= op \"long-float\") (= op \"double-float\")) (= kind \"double\"))
            ((= op \"bit\") (or (= kind \"0\") (= kind \"1\")))
            ((= op \"unsigned-byte\") (and (dl-number? v) (not (dl-neg? kind))))
            ((= kind \"instance\") (dl-truth (dl-member ty (at v 0) \"eq\" false)))
            (else (error (cat \"unsupported type \" op)) false)))))
(defun dl-reverse ((xs node)) node
  (if (= (tag xs) \"vector\")
    (fold (i 0 (size xs)) (dst (node \"vector\")) (dl-append dst (at xs (- (- (size xs) 1) i))))
    (dl-rev-onto xs (node \"nil\"))))
(defun dl-seq-copy ((xs node)) node
  (cond ((= (tag xs) \"vector\") (dl-vector xs))
        ((= (tag xs) \"bits\") (dl-bit-vector (join xs \"\")))
        ((= (tag xs) \"text\") (dl-text (dl-string xs)))
        (else (dl-list-copy xs))))

; Common object layout. A class carries a most-specific-first list of
; class names and an alist of shared slot cells.
(defun dl-slot ((object node) (name node)) node
  (unless (= (tag object) \"instance\") (error \"expected instance\"))
  (let ((slot (dl-member name (at object 1) \"eq\" true)))
    (unless (dl-truth slot) (error (cat \"unknown slot \" (dl-symbol-name name))))
    (at slot 1)))
(defun dl-slot-store ((object node) (name node) (v node)) node
  (dl-store (dl-slot object name) v))
(defun dl-class ((name node)) node (dl-append (node \"class\") name))
(defun dl-class-name ((object node)) node
  (unless (= (tag object) \"class\") (error \"expected class\")) (at object 0))
(defun dl-instance ((lineage node) (slots node)) node
  (dl-append (dl-append (node \"instance\") lineage) slots))
(defun dl-copy-array ((v node) (len node)) node
  (let ((a (if (or (= (tag v) \"vector\") (= (tag v) \"bits\")) (dl-vector v) (dl-vector (dl-pack (node \"args\") v)))))
    (unless (= (size a) (integer (dl-number len))) (error \"inconsistent initial contents\")) a))
(defun dl-cast ((v node) (ty node)) node
  (let ((name (lower (dl-symbol-name ty))))
    (cond ((and (= name \"list\") (= (tag v) \"vector\")) (dl-suffix v 0))
          ((and (or (= name \"vector\") (= name \"simple-vector\")) (dl-kind v \"listp\"))
           (dl-vector (dl-pack (node \"args\") v)))
          ((dl-typep v ty) v)
          (else (error (cat \"unsupported coercion \" name)) (node \"nil\")))))
(defun dl-instance-p ((obj node) (name node)) bool
  (and (= (tag obj) \"instance\") (dl-truth (dl-member name (at obj 0) \"eq\" false))))
(defun dl-class-of ((obj node)) node
  (if (= (tag obj) \"instance\") (dl-part (at obj 0) 0)
    (dl-append (node \"sym\") (node
      (cond ((= (tag obj) \"nil\") \"NULL\") ((= (tag obj) \"pair\") \"CONS\")
            ((dl-number? obj) \"INTEGER\") ((= (tag obj) \"text\") \"STRING\")
            ((= (tag obj) \"vector\") \"VECTOR\") ((= (tag obj) \"ratio\") \"RATIO\")
            ((dl-kind obj \"symbolp\") \"SYMBOL\") (else (error \"unsupported class\") \"\"))))))

; Explicit non-local exits. The compiler passes one cell through every
; call in a program that uses control transfers. No OS exceptions.
(defun dl-pending ((state-cell node)) bool (dl-truth (at state-cell 0)))
(defun dl-raise ((state-cell node) (key node) (v node) (kind str)) node
  (unless (dl-pending state-cell)
    (dl-store state-cell (dl-append (dl-append (node kind) key) v)))
  (node \"nil\"))
(defun dl-exit-p ((cell node) (kind str) (target node)) bool
  (let ((exit (at cell 0)))
    (and (= (tag exit) kind)
         (if (= kind \"throw\") (dl-eq target (at exit 0)) (same-node? target (at exit 0))))))
(defun dl-take-exit ((cell node)) node
  (let ((value (at (at cell 0) 1)))
    (dl-store cell (node \"nil\")) value))
(defun dl-land ((cell node) (key node) (kind str) (value node)) node
  (if (dl-exit-p cell kind key) (dl-take-exit cell) value))
(defun dl-restore-exit ((cell node) (saved node) (v node)) node
  (unless (dl-pending cell) (dl-store cell saved)) v)
(defun dl-match-condition ((cell node) (ty str)) bool
  (let ((exit (at cell 0)))
    (and (= (tag exit) \"error\")
         (or (= ty \"condition\") (= ty \"error\") (= ty \"t\") (= ty (tag (at exit 0)))))))
(defun dl-finish ((cell node)) unit
  (when (dl-pending cell)
    (let ((e (at cell 0)))
      (error (if (= (tag e) \"error\") (dl-show (at e 1) true false)
               (cat \"uncaught control transfer: \" (tag e)))))))

; Arrays store their own dimensions and a row-major vector. A rank-one
; array is a vector directly, as required by the sequence operations.
(defun dl-array ((dims node) (initial node) (contents node) (has-contents bool)) node
  (let* ((shape (if (dl-number? dims) (dl-append (node \"vector\") dims) (dl-pack (node \"vector\") dims)))
         (count (fold (i 0 (size shape)) (n (node \"1\"))
                  (when (dl-neg? (dl-number (at shape i))) (error \"negative array dimension\"))
                  (dl-mul n (at shape i)))))
    (let ((values (if has-contents (dl-copy-array contents count) (dl-make-vector count initial))))
      (if (= (size shape) 1) values (dl-append (dl-append (node \"array\") shape) values)))))
(defun dl-row-index ((a node) (indices node)) i64
  (let ((shape (at a 0)))
    (unless (= (size shape) (size indices)) (error \"wrong number of subscripts\"))
    (fold (i 0 (size shape)) (v 0)
      (let ((bound (integer (dl-number (at shape i)))) (index (integer (dl-number (at indices i)))))
        (unless (and (>= index 0) (< index bound)) (error \"array subscript out of bounds\"))
        (+ index (* v bound))))))
(defun dl-array-get ((a node) (indices node)) node
  (if (= (tag a) \"array\") (at (at a 1) (dl-row-index a indices))
    (progn (dl-require-arity indices 1 1) (dl-aref a (at indices 0)))))
(defun dl-array-set ((a node) (indices node) (v node)) node
  (if (= (tag a) \"array\")
    (progn (set-at! (at a 1) (dl-row-index a indices) (share v)) v)
    (progn (dl-require-arity indices 1 1) (dl-aset a (at indices 0) v))))
(defun dl-make-list ((count node) (v node)) node
  (let ((n (integer (dl-number count))))
    (when (< n 0) (error \"negative list size\"))
    (fold (i 0 n) (xs (node \"nil\")) (dl-pair v xs))))
(defun dl-bit-vector ((s str)) node
  (fold (i 0 (bytes s)) (v (node \"bits\"))
    (unless (or (= (byte-at s i) 48) (= (byte-at s i) 49)) (error \"invalid bit literal\"))
    (dl-append v (node (slice s i (+ 1 i))))))
(defun dl-bit-show ((v node)) str (cat \"#*\" (join v \"\")))
(defun dl-byte-pos ((s str) (n i64)) i64
  (let ((p (node \"0\")))
    (when (< n 0) (error \"negative string index\"))
    (fold (i 0 n) (k 0)
      (let ((index (integer (tag p))))
        (when (>= index (bytes s)) (error \"string index out of bounds\"))
        (let ((c (byte-at s index)))
          (set-tag! p (decimal (+ index (cond ((< c 128) 1) ((< c 224) 2) ((< c 240) 3) (else 4))))) 0)))
    (integer (tag p))))
(defun dl-char-at ((v node) (idx node) (cl bool)) node
  (let* ((s (dl-string v)) (n (integer (dl-number idx)))
         (i (dl-byte-pos s n)) (end (dl-byte-pos s (+ n 1))))
    (if cl (dl-append (node \"char\") (node (slice s i end)))
      (node (decimal (fold (j (+ i 1) end) (b (logand (byte-at s i)
                   (cond ((= (- end i) 1) 127) ((= (- end i) 2) 31) ((= (- end i) 3) 15) (else 7))))
                (+ (* 64 b) (logand 63 (byte-at s j)))))))))
(defun dl-subseq ((seq node) (from node) (end node)) node
  (let* ((length0 (integer (tag (dl-vlength seq)))) (a (integer (dl-number from)))
         (b (if (dl-truth end) (integer (dl-number end)) length0))
         (start (if (< a 0) (+ length0 a) a)) (stop (if (< b 0) (+ length0 b) b)))
    (unless (and (>= start 0) (>= stop start) (<= stop length0)) (error \"invalid sequence bounds\"))
    (cond ((= (tag seq) \"text\")
           (let ((s (dl-string seq))) (dl-text (slice s (dl-byte-pos s start) (dl-byte-pos s stop)))))
          ((dl-kind seq \"listp\")
           (let ((items (dl-pack (node \"args\") seq)))
             (fold (i start stop) (xs (node \"nil\")) (dl-pair (at items (- (- stop 1) (- i start))) xs))))
          (else (fold (i start stop) (v (node (tag seq))) (dl-append v (at seq i)))))))
(defun dl-typed-array ((dims node) (initial node) (contents node) (supplied bool) (ty str)) node
  (let* ((len (if (and (= (tag dims) \"pair\") (not (dl-truth (at dims 1)))) (at dims 0) (share dims)))
         (chars (or (= ty \"character\") (= ty \"base-char\") (= ty \"standard-char\")))
         (bits (= ty \"bit\")))
    (cond
      ((and (= ty \"nil\") (= (tag len) \"0\")) (dl-text \"\"))
      ((and chars supplied (= (tag contents) \"text\"))
       (unless (dl-equal len (dl-length contents)) (error \"inconsistent initial contents\"))
       (dl-seq-copy contents))
      ((and (or chars bits) (dl-number? len))
       (let* ((default (if (dl-truth initial) initial
                         (if bits (node \"0\") (dl-append (node \"char\") (node \" \")))))
              (v (dl-array len default contents supplied)))
         (if bits (dl-bit-vector (join v \"\"))
           (let ((buf (node \"\")))
             (fold (i 0 (size v)) (n 0)
               (unless (= (tag (at v i)) \"char\") (error \"expected character\"))
               (push! buf (at (at v i) 0)) 0)
             (dl-text (join buf \"\"))))))
      (else (dl-array dims initial contents supplied)))))
(defun dl-el-equal ((x node) (y node)) bool
  (and (= (tag x) (tag y))
       (cond ((= (tag x) \"pair\") (and (dl-el-equal (at x 0) (at y 0)) (dl-el-equal (at x 1) (at y 1))))
             ((= (tag x) \"vector\") (and (= (size x) (size y))
               (fold (i 0 (size x)) (ok true) (and ok (dl-el-equal (at x i) (at y i))))))
             (else (dl-equal x y)))))

; Two multiplicative generators with separate moduli. Draw a bounded
; decimal prefix and then full limbs, rejecting the excess at each bound.
(defun dl-random-state () node
  (let ((seed 734029))
    (dl-pair (node (decimal (+ 1 (rem seed 2147483562))))
             (node (decimal (+ 1 (rem seed 2147483398)))))))
(defun dl-random-limb ((state node) (n i64)) i64
  (let ((out (node \"-1\")) (cap (* (/ 2147483562 n) n)))
    (while (= (tag out) \"-1\")
      (let* ((a (rem (* 40014 (integer (tag (at state 0)))) 2147483563))
             (b (rem (* 40692 (integer (tag (at state 1)))) 2147483399))
             (v (- (if (> a b) (- a b) (+ 2147483562 (- a b))) 1)))
        (set-tag! (at state 0) (decimal a))
        (set-tag! (at state 1) (decimal b))
        (when (< v cap) (set-tag! out (decimal (rem v n))))))
    (integer (tag out))))
(defun dl-random ((state node) (bound node)) node
  (let ((s (dl-number bound)))
    (when (or (= s \"0\") (dl-neg? s)) (error \"expected positive random limit\"))
    (let* ((limbs (/ (- (bytes s) 1) 9)) (prefix (integer (slice s 0 (- (bytes s) (* limbs 9)))))
           (limit (if (= limbs 0) prefix (+ 1 prefix))) (r (dl-box bound)))
      (while (>= (dl-cmp (at r 0) bound) 0)
        (dl-store r (fold (i 0 limbs) (v (node (decimal (dl-random-limb state limit))))
                      (dl-add (dl-mul v (node \"1000000000\")) (node (decimal (dl-random-limb state 1000000000)))))))
      (at r 0))))
(defun dl-shift ((x node) (count node)) node
  (let ((k (integer (dl-number count))))
    (dl-number x)
    (if (< k 0)
      (if (< k (* -4 (bytes (tag x)))) (node (if (dl-neg? (tag x)) \"-1\" \"0\"))
        (at (dl-quotient x (dl-pow 2 (- 0 k)) \"floor\") 0))
      (dl-mul x (dl-pow 2 k)))))
(defun dl-char-code ((v node)) node
  (unless (= (tag v) \"char\") (error \"expected character\"))
  (dl-char-at (dl-text (tag (at v 0))) (node \"0\") false))
; Finite binary floating values use a rounded dyadic fraction. Calculate
; with exact integers, then round to nearest, ties to even, at the selected
; precision. Neither input parsing nor evaluation needs a host Lisp.
(defun dl-float? ((x node)) bool (or (= (tag x) \"single\") (= (tag x) \"double\")))
(defun dl-real? ((x node)) bool (or (dl-rational? x) (dl-float? x)))
(defun dl-numeric? ((x node)) bool (or (dl-real? x) (= (tag x) \"complex\")))
(defun dl-exact ((x node)) node (if (dl-float? x) (at x 0) x))
(defun dl-pow ((base i64) (e i64)) node
  (if (and (= base 2) (>= e 0) (< e 63)) (node (decimal (shl 1 e)))
    (dl-expt (node (decimal base)) (node (decimal e)))))
(defun dl-scale ((v node) (radix i64) (e i64)) node
  (if (= e 0) v (dl-exact-op v (dl-pow radix (if (< e 0) (- e) e)) (if (< e 0) \"/\" \"*\"))))
 ; Compare n/d with radix^e by scaling just one integer. Correct
; the estimate with integer multiplication, avoiding ratio reduction
; and repeated division when the exponent is negative.
(defun dl-log-floor ((x node) (radix i64)) i64
  (let* ((n (dl-num x)) (d (dl-den x))
         (digits (- (bytes (tag n)) (bytes (tag d))))
         (estimate (if (= radix 10) digits (/ (* digits 3322) 1000)))
         (step (node (decimal radix))) (e (node (decimal estimate)))
         (left (dl-box (if (< estimate 0) (dl-mul n (dl-pow radix (- estimate))) n)))
         (right (dl-box (if (> estimate 0) (dl-mul d (dl-pow radix estimate)) d))))
    (if (< (dl-cmp (at left 0) (at right 0)) 0)
      (while (< (dl-cmp (at left 0) (at right 0)) 0)
        (dl-store left (dl-mul (at left 0) step))
        (set-tag! e (decimal (- (integer (tag e)) 1))))
      (progn
        (dl-store right (dl-mul (at right 0) step))
        (while (>= (dl-cmp (at left 0) (at right 0)) 0)
          (dl-store right (dl-mul (at right 0) step))
          (set-tag! e (decimal (+ (integer (tag e)) 1))))))
    (integer (tag e))))
(defun dl-nearest ((positive node)) node
  (let* ((d (dl-den positive)) (pair (dl-divmod (dl-num positive) d))
         (q (at pair 0)) (r (at pair 1)) (cmp (dl-cmp (dl-add r r) d)))
    (if (or (> cmp 0) (and (= cmp 0) (= (rem (dl-digit (tag q) 0) 2) 1))) (dl-add q (node \"1\")) q)))
(defun dl-to-float ((x node) (kind str)) node
  (unless (or (= kind \"single\") (= kind \"double\")) (error \"expected float prototype\"))
  (if (= (tag x) kind) x
    (let* ((v (dl-exact x)) (sign (dl-neg? (tag (dl-num v)))) (a (dl-abs-exact v))
           (double (= kind \"double\")) (p (if double 53 24)))
      (if (= (tag a) \"0\") (dl-append (node kind) a)
        (let* ((e (dl-log-floor a 2)) (floor-exp (if double -1022 -126))
               (shift (- (if (< e floor-exp) floor-exp e) (- p 1)))
               (rounded (dl-nearest (dl-scale a 2 (- shift)))))
          (when (or (> e (if double 1023 127))
                    (and (= e (if double 1023 127)) (>= (dl-cmp rounded (dl-pow 2 p)) 0)))
            (error \"floating-point overflow\"))
          (dl-append (node kind) (dl-scale (if sign (dl-neg rounded) rounded) 2 shift)))))))
(defun dl-decimal-float ((digits str) (exp i64) (kind str)) node
  (dl-to-float (dl-scale (node digits) 10 exp) kind))
(defun dl-zeros ((n i64)) str (fold (i 0 n) (s \"\") (cat s \"0\")))
(defun dl-float-show ((v node) (cl bool)) str
  (let* ((value (dl-exact v)) (sign (dl-neg? (tag (dl-num value)))) (a (dl-abs-exact value))
         (suffix (if (and cl (= (tag v) \"double\")) \"d0\" \"\")))
    (if (= (tag a) \"0\") (cat \"0.0\" suffix)
      (let* ((e (dl-log-floor a 10)) (max-digits (if (= (tag v) \"double\") 17 9))
             (digits (node \"\")) (places (node \"0\")))
        (fold (i 0 max-digits) (k 0)
          (when (= (tag digits) \"\")
            (let* ((scale (- i e)) (mantissa (dl-nearest (dl-scale a 10 scale)))
                   (back (dl-scale mantissa 10 (- scale))))
              (when (or (= i (- max-digits 1)) (= (dl-qcmp a (dl-exact (dl-to-float back (tag v)))) 0))
                (set-tag! digits (tag mantissa)) (set-tag! places (decimal scale))))) 0)
        (let* ((s (tag digits)) (point (- (bytes s) (integer (tag places))))
               (printed (cond ((<= point 0) (cat \"0.\" (cat (dl-zeros (- point)) s)))
                              ((>= point (bytes s)) (cat s (cat (dl-zeros (- point (bytes s))) \".0\")))
                              (else (cat (slice s 0 point) (cat \".\" (slice s point (bytes s))))))))
          (cat (if sign \"-\" \"\") (cat printed suffix)))))))
(defun dl-promote ((a node) (b node)) str
  (if (or (= (tag a) \"double\") (= (tag b) \"double\")) \"double\" \"single\"))
(defun dl-realpart ((x node)) node (if (= (tag x) \"complex\") (at x 0) x))
(defun dl-imagpart ((x node)) node
  (cond ((= (tag x) \"complex\") (at x 1)) ((dl-float? x) (dl-to-float (node \"0\") (tag x))) (else (node \"0\"))))
(defun dl-complex ((a node) (b node)) node
  (unless (and (dl-real? a) (dl-real? b)) (error \"expected real components\"))
  (if (or (dl-float? a) (dl-float? b))
    (let ((kind (dl-promote a b)))
      (dl-append (dl-append (node \"complex\") (dl-to-float a kind)) (dl-to-float b kind)))
    (if (= (tag b) \"0\") a (dl-append (dl-append (node \"complex\") a) b))))
(defun dl-number-equal ((a node) (b node)) bool
  (and (= (dl-qcmp (dl-realpart a) (dl-realpart b)) 0)
       (= (dl-qcmp (dl-imagpart a) (dl-imagpart b)) 0)))
(defun dl-abs-real ((v node)) node
  (if (dl-float? v) (dl-to-float (dl-abs-exact (at v 0)) (tag v)) (dl-abs-exact v)))
(defun dl-qmath ((x node) (y node) (op str)) node
  (cond
    ((and (dl-number? x) (dl-number? y)) (dl-exact-op x y op))
    ((or (= (tag x) \"complex\") (= (tag y) \"complex\"))
     (let ((a (dl-realpart x)) (b (dl-imagpart x)) (c (dl-realpart y)) (d (dl-imagpart y)))
       (cond ((or (= op \"+\") (= op \"-\")) (dl-complex (dl-qmath a c op) (dl-qmath b d op)))
             ((= op \"*\") (dl-complex (dl-qmath (dl-qmath a c \"*\") (dl-qmath b d \"*\") \"-\")
                                     (dl-qmath (dl-qmath a d \"*\") (dl-qmath b c \"*\") \"+\")))
             ((= op \"/\")
              (let ((den (dl-qmath (dl-qmath c c \"*\") (dl-qmath d d \"*\") \"+\")))
                (dl-complex (dl-qmath (dl-qmath (dl-qmath a c \"*\") (dl-qmath b d \"*\") \"+\") den \"/\")
                            (dl-qmath (dl-qmath (dl-qmath b c \"*\") (dl-qmath a d \"*\") \"-\") den \"/\"))))
             (else (error \"expected real number\") (node \"nil\")))))
    ((or (dl-float? x) (dl-float? y))
     (let* ((kind (dl-promote x y)) (a (dl-exact (dl-to-float x kind))) (b (dl-exact (dl-to-float y kind))))
       (dl-to-float (dl-exact-op a b op) kind)))
    (else (dl-exact-op x y op))))
")
; END DIALECTS
; BEGIN REASONING
; The model supplies data, never prover commands. Accept a small, typed
; expression language and emit every token of the proof ourselves.
(defun reason-term ((x node) (prop bool) (lean bool)) str
  (let* ((s (tag x)) (op (head x))
         (math (or (= op "+") (= op "-") (= op "*")))
         (cmp (or (= op "=") (= op "<") (= op "<=") (= op ">") (= op ">=")))
         (logic (or (= op "and") (= op "or") (= op "implies"))))
    (cond
      ((and (not prop) (integer? s))
       (let ((n (decimal (integer s)))) (if lean (cat3 "(" n " : Int)") n)))
      ((if prop (or (= s "p") (= s "q") (= s "r")) (or (= s "x") (= s "y") (= s "z"))) s)
      ((and prop (or (= op "integer") (= op "integerp")) (= (size x) 2))
       (let ((a (reason-term (at x 1) false lean)))
         (if (= a "") "" (cat3 (if lean "(∃ n : Int, n = " "(integerp ") a ")"))))
      ((and prop (= op "not") (= (size x) 2))
       (let ((a (reason-term (at x 1) true lean)))
         (if (= a "") "" (cat3 (if lean "(¬ " "(not ") a ")"))))
      ((and (= (size x) 3) (if prop (or cmp logic) math))
       (let ((a (reason-term (at x 1) logic lean)) (b (reason-term (at x 2) logic lean)))
         (cond ((or (= a "") (= b "")) "")
               (lean (let ((symbol (cond ((= op "and") "∧") ((= op "or") "∨")
                                         ((= op "implies") "→") (else op))))
                       (cat3 "(" (cat3 a (cat3 " " symbol " ") b) ")")))
               (else (cat4 "(" (if (= op "=") "equal" op) " " (cat4 a " " b ")"))))))
      (else ""))))

(defun reason-theorem ((term str) (lean bool)) str
  (if lean
    (cat3 "import Std\ntheorem lispectGoal (x y z : Int) (p q r : Prop) : " term
          " := by\n  first | omega | grind | simp\n#print axioms lispectGoal\n")
    (cat3 "(defthm lispect-goal (implies (and (integerp x) (integerp y) (integerp z)) "
          term ") :rule-classes nil)\n(good-bye)\n")))

(defun reason-prove ((formula node) (prover str)) str
  (let* ((lean (= prover "lean")) (term (reason-term formula true lean)))
    (cond ((= (tag formula) "unknown") "unknown")
          ((= term "") "unsupported")
          (else
           (let ((cmd (two "timeout" (node "30") (node prover))))
             (when lean (put cmd "--stdin"))
             (let* ((run (run-process cmd (reason-theorem term lean))) (status (tag run))
                    (out (get run 0)))
               (cond ((or (= status "127") (= status "126"))
                      (error (cat3 "E_PROVER: cannot run timeout or " prover " on PATH")) "")
                     ((= status "124") "timeout")
                     ((/= status "0") "unproved")
                     (lean (if (and (repl-contains out "'lispectGoal'")
                                    (not (repl-contains out "sorryAx"))) "proved" "unproved"))
                     ((and (repl-contains out "Q.E.D.") (repl-contains out "\n LISPECT-GOAL\n")
                           (not (repl-contains out "FAILED"))) "proved")
                     (else "unproved"))))))))

; The reader exits on malformed syntax. Isolate it like the REPL so a bad
; draft can still receive feedback and use the remaining revision budget.
(defun reason-string? ((x node)) bool
  (and (= (tag x) "\"") (/= (repl-trim (get x 0)) "")))
; Public facts are scoped by the exact subject and field. The caller
; supplies observations separately. Neither agreement nor a URL is proof.
(defun reason-field? ((x node)) bool
  (and (reason-string? x) (<= (bytes (get x 0)) 512)
       (fold (i 0 (bytes (get x 0))) (ok true) (and ok (>= (byte-at (get x 0) i) 32)))))
(defun reason-fields? ((x node)) bool
  (and (reason-field? (at x 1)) (reason-field? (at x 2))
       (or (reason-field? (at x 3)) (and (= (head x) "fact") (= (get x 3) "unknown")))))
(defun reason-field ((x node) (i i64)) str (get (at x i) 0))
(defun reason-validate-fact ((x node)) unit
  (when (= (head x) "fact")
    (require (and (= (size x) 4) (reason-fields? x))
             "expected (fact \"public subject\" \"field\" \"value\")")))
(defun reason-evidence ((path str)) node
  (let ((s (read-file path)))
    (require (<= (bytes s) 65536) "E_EVIDENCE: evidence exceeds 64 KiB")
    (let ((rows (read-all s)))
      (each rows (lambda ((row node)) unit
        (require (and (= (head row) "source") (= (size row) 5) (reason-fields? row)
                      (reason-field? (at row 4)) (begins (reason-field row 4) "https://")
                      (> (bytes (reason-field row 4)) 8))
                 "E_EVIDENCE: expected (source \"subject\" \"field\" \"value\" \"https://...\")")))
      rows)))
(defun reason-compare ((fact node) (rows node) (matches node)) str
  (let ((subject (reason-field fact 1)) (field (reason-field fact 2)))
    (each rows (lambda ((row node)) unit
      (when (and (= (reason-field row 1) subject) (= (reason-field row 2) field))
        (push! matches row))))
    (let ((status
      (cond ((= (size matches) 0) "missing_evidence")
            ((fold (i 1 (size matches)) (conflict false)
               (or conflict (/= (reason-field (at matches 0) 3) (reason-field (at matches i) 3)))) "source_conflict")
            ((= (get fact 3) "unknown") "value_available")
            ((= (reason-field fact 3) (reason-field (at matches 0) 3)) "source_match")
            (else "source_mismatch"))))
      ; Omit the proposed value from the query to avoid leading the search.
      (when (or (= status "missing_evidence") (= status "source_conflict"))
        (set-tag! matches (cat3 subject " " field)))
      status)))
(defun reason-parse () unit
  (let* ((raw (read-file "-")) (forms (read-all raw)))
    (require (fold (i 0 (bytes raw)) (ok true)
               (let ((b (byte-at raw i))) (and ok (or (>= b 32) (= b 9) (= b 10) (= b 13)))))
             "invalid control character")
    (require (= (size forms) 1) "expected one answer")
    (let ((draft (at forms 0)))
      (require (and (= (head draft) "answer") (>= (size draft) 4) (<= (size draft) 35)
                    (reason-string? (at draft 1))) "expected answer, conclusion and 1 to 32 premises")
      (reason-validate-fact (at draft 2))
      (fold (i 3 (size draft)) (k 0)
        (let ((p (at draft i)))
          (require (and (= (head p) "premise") (= (size p) 3) (reason-string? (at p 1)))
                   "expected (premise \"description\" FORMULA)")
          (reason-validate-fact (at p 2))) 0)
      (progn0))))

; Each check stores status, claim, printed formula and matching observations.
; The observations' tag holds the search query when public evidence is missing.
(defun reason-check ((report node) (name str) (claim node) (prover str) (rows node)) unit
  (let* ((formula (at claim 2)) (matches (node ""))
         (status (if (= (head formula) "fact") (reason-compare formula rows matches)
                   (reason-prove formula prover)))
         (check (two name (node status) (at (at claim 1) 0))))
    (unless (= status "proved") (set-tag! report "unverified"))
    (put check (repl-text formula))
    (push! check matches)
    (push! (at report 1) check)))
(defun reason-review ((draft str) (prover str) (rows node)) node
  (let ((parsed (run-process (one "" (node "--reasoning-parse")) draft)))
    (if (/= (tag parsed) "0")
      (two "invalid" (node "") (node (cat "Invalid response. " (repl-trim (get parsed 1)))))
      (let* ((answer (at (read-all draft) 0))
             (report (two "proved" (at (at answer 1) 0) (node ""))))
        (fold (i 3 (size answer)) (k 0)
          (reason-check report (cat "premise " (decimal (- i 2))) (at answer i) prover rows) 0)
        (reason-check report "conclusion" answer prover rows)
        report))))
(defun reason-feedback ((checks node)) str
  (let ((lines (node "")))
    (each checks (lambda ((c node)) unit
      (put lines (cat4 (tag c) " [" (get c 0) (cat4 "] " (dialect-literal (get c 1)) " " (get c 2))))
      (when (found (at c 3)) (put lines (cat "  web_search " (dialect-literal (get c 3)))))
      (when (= (get c 0) "unknown") (put lines "  needs_context"))
      (each (at c 3) (lambda ((row node)) unit
        (put lines (cat4 "  source " (dialect-literal (reason-field row 3)) " " (reason-field row 4)))))))
    (if (found checks) (tag checks) (join lines "\n"))))
(defun reason-sources-json ((rows node)) str
  (let ((items (node "")))
    (each rows (lambda ((row node)) unit
      (put items (cat4 "{\"value\":" (dialect-literal (reason-field row 3))
                       ",\"url\":" (cat (dialect-literal (reason-field row 4)) "}")))))
    (cat3 ",\"sources\":[" (join items ",") "]")))
(defun reason-json ((round i64) (report node)) str
  (let ((parts (node "")) (checks (at report 1)) (items (node "")) (signals (node "")))
    (put parts (cat3 "{\"round\":" (decimal round) ",\"answer\":"))
    (put parts (dialect-literal (get report 0)))
    (put parts (cat3 ",\"status\":\"" (tag report) "\""))
    (when (found checks) (put parts (cat ",\"error\":" (dialect-literal (tag checks)))))
    (each checks (lambda ((c node)) unit
      (let ((rows (at c 3)))
        (put items (cat4 (cat3 "{\"name\":\"" (tag c) "\",\"status\":")
                         (dialect-literal (get c 0))
                         (cat ",\"claim\":" (dialect-literal (get c 1)))
                         (cat4 ",\"formula\":" (dialect-literal (get c 2))
                               (if (> (size rows) 0) (reason-sources-json rows) "") "}")))
        (when (found rows)
          (put signals (cat4 "{\"kind\":\"web_search\",\"target\":\"" (tag c)
                             (cat3 "\",\"reason\":\"" (get c 0) "\",\"query\":")
                             (cat (dialect-literal (tag rows)) "}"))))
        (when (= (get c 0) "unknown")
          (put signals (cat3 "{\"kind\":\"needs_context\",\"target\":\"" (tag c) "\"}"))))))
    (put parts (cat3 ",\"checks\":[" (join items ",") "]"))
    (put parts (cat3 ",\"signals\":[" (join signals ",") "]}"))
    (join parts "")))

(defun reason-prompt ((question str) (draft str) (feedback str) (round i64)) str
  (let ((parts (node "")))
    (put parts "Answer in the user's language. Return ONLY one S-expression, no Markdown or commentary.")
    (put parts "(answer \"answer with a concise justification\" CONCLUSION (premise \"claim\" FORMULA) ...)")
    (put parts "List ALL premises, including implicit assumptions, in 1 to 32 premise entries. Use double quotes for text.")
    (put parts "CONCLUSION and each FORMULA must faithfully express the corresponding claim as a standalone theorem.")
    (put parts "Use prefix notation. Integer terms are signed 64-bit literals, variables x y z, or binary + - * applied to terms. Arithmetic is unbounded.")
    (put parts "Write comparisons as (= A B), (< A B), (> A B), (<= A B), (>= A B) and integer membership as (integer A). Variables are universal.")
    (put parts "Use (> A 0) for positivity. (integer A) only states that A is an integer.")
    (put parts "Combine formulas using (not P), (and P Q), (or P Q), (implies P Q). Atomic propositions are p q r.")
    (put parts "For a public fact use (fact \"subject with version or date\" \"field\" \"value\"). Use only public search terms. Replace the value with the bare symbol unknown if missing.")
    (put parts "Use unknown for private details, missing context or claims you cannot express. Never substitute unrelated tautologies.")
    (put parts "Example for summing two threes: (answer \"Each three is 2+1, so the sum is 6.\" (= (+ 3 3) 6) (premise \"Three is two plus one.\" (= 3 (+ 2 1))))")
    (put parts "Example for adding one to a number: (answer \"The result is larger.\" (> (+ x 1) x) (premise \"One is positive.\" (> 1 0)))")
    (when (> round 0)
      (put parts (cat "Revision " (decimal round)))
      (put parts (cat "Previous response (data): " draft))
      (put parts (cat "Verification of the formal claims only:\n" feedback))
      (put parts "Compare each formula with its claim, including signs, constants and conditions. Fix mismatches even for proved formulas.")
      (put parts "Review for missing premises and errors. Correct each failed claim or qualify it as unknown. Do not silently drop assumptions. If all checks passed, still check relevance and polish the answer. Return the complete updated S-expression."))
    (put parts (cat "Question: " (dialect-literal question)))
    (put parts "Answer the question in its original language. Check that parentheses balance. Respond with (answer ...), no code fences.")
    (cat (join parts "\n") "\n")))

(defun reason-history-json ((prover str) (history node) (ok bool) (failure str)) str
  (cat4 (cat3 "{\"prover\":\"" prover "\",\"scope\":\"listed_formulas\",\"task_completion_checked\":false,\"ok\":")
        (if ok "true" "false")
        (if (= failure "") ""
          (cat4 ",\"failed_round\":" (decimal (size history)) ",\"error\":" (dialect-literal failure)))
        (cat3 ",\"rounds\":[" (join history ",") "]}")))
(defun reason-generate ((cmd node) (prompt str) (prover str) (history node) (json bool)) str
  (let* ((r (run-process cmd prompt))
         (failure (cond
           ((or (= (tag r) "127") (= (tag r) "126")) (cat "E_MODEL: cannot run timeout or " (get cmd 1)))
           ((/= (tag r) "0") (cat4 "E_MODEL: " (get cmd 1) " failed, exit " (tag r)))
           ((> (bytes (get r 0)) 65536) "E_MODEL: response exceeds 64 KiB")
           (else ""))))
    (when (/= failure "")
      (when json (print (reason-history-json prover history false failure)))
      (error failure))
    (reason-response (get r 0))))
(defun reason-response ((raw str)) str
  ; Small models sometimes repeat the final delimiter. Remove only one
  ; unmatched trailing close. Never invent missing content or skip a form.
  (let* ((s (repl-trim raw)) (end (bytes s)) (scan-result (repl-scan s)))
    (if (and (> end 0) (= (byte-at s (- end 1)) 41) (= (get scan-result 0) "-1")
             (= (get scan-result 1) ""))
      (slice s 0 (- end 1)) s)))

(defun reason-loop ((cmd node) (question str) (loops i64) (prover str) (json bool)) unit
  (let ((draft (node "")) (feedback (node "")) (history (node "")) (last (node "")))
    (unless json (console "stderr" "Checking listed formulas only. Review the text for omissions and mismatches.\n"))
    (fold (i 0 (+ loops 1)) (k 0)
      (set-tag! draft (reason-generate cmd (reason-prompt question (tag draft) (tag feedback) i)
                                       prover history json))
      (let ((report (reason-review (tag draft) prover (node ""))))
        (set-tag! feedback (reason-feedback (at report 1)))
        (set-tag! last (tag report))
        (if json
          (put history (reason-json i report))
          (progn
            (console "stderr" (cat4 (cat3 prover " round " (decimal i)) "\n" (tag feedback) "\n"))
            (when (and (= i loops) (/= (tag report) "invalid")) (print (get report 0)))))
        0))
    (when json
      (print (reason-history-json prover history (= (tag last) "proved") "")))
    (require (/= (tag last) "invalid") "E_MODEL: invalid final response")
    (require (= (tag last) "proved") "E_PROOF: final answer has unverified claims")))

; The calling agent owns the conversation. A turn reads one draft, checks
; it locally and gives the caller the exact command for the next turn.
; Only validated flags and counters can enter that command.
(defun reason-next ((prover str) (loops i64) (round i64) (json bool)) str
  (cat4 (if json "lispect --json" "lispect") " reasoning --prover " prover
        (cat4 " --loops " (decimal loops) " --round " (cat (decimal round) " -"))))
(defun reason-agent-request ((question str) (loops i64) (prover str) (json bool)) unit
  (let ((request (cat (reason-prompt question "" "" 0)
                      "As the current agent, submit the expression to Lispect via stdin. Follow each revision request, then present the final answer and disclose any unverified claims.\n"))
        (cmd (reason-next prover loops 0 json)))
    (if json
      (print (cat4 "{\"action\":\"draft\",\"request\":" (dialect-literal request)
                   ",\"next_command\":" (cat (dialect-literal cmd) "}")))
      (progn (write request) (print (cat "Submit the draft on stdin to " cmd))))))
(defun reason-agent-turn ((raw str) (round i64) (loops i64) (prover str) (json bool) (rows node)) unit
  (require (/= (repl-trim raw) "") "E_USAGE: expected an (answer ...) on stdin")
  (require (<= (bytes raw) 65536) "E_RESPONSE: response exceeds 64 KiB")
  (let* ((report (reason-review (reason-response raw) prover rows))
         (checks (at report 1)) (ok (= (tag report) "proved")) (done (= round loops))
         (cmd (reason-next prover loops (+ round 1) json))
         (request (cond
           ((= (tag report) "invalid") "Repair the response format. Use (answer \"text\" CONCLUSION (premise \"claim\" FORMULA) ...).")
           ((fold (i 0 (size checks)) (search false)
              (or search (found (at (at checks i) 3))))
            "Check public search suggestions against primary sources. Resolve conflicts, correct errors and resubmit with --evidence FILE. Keep unsupported claims explicit.")
           ((fold (i 0 (size checks)) (sources false)
              (or sources (> (size (at (at checks i) 3)) 0)))
            "Review source values and scope. Fix discrepancies and resubmit with --evidence FILE. Source agreement is not a formal proof.")
           (ok "Review the text for missing premises and mismatched formulas. Polish the answer.")
           (else "Correct the flagged claims and their formulas. Keep unverifiable assumptions explicit as unknown. Review the answer for omissions."))))
    (if json
      (let ((parts (node "")))
        (put parts (cat3 "{\"prover\":\"" prover "\",\"scope\":\"listed_formulas\",\"task_completion_checked\":false"))
        (put parts (cat ",\"ok\":" (if ok "true" "false")))
        (put parts (cat ",\"loops\":" (decimal loops)))
        (if done (put parts ",\"action\":\"finish\"")
          (progn
            (put parts (cat ",\"action\":\"revise\",\"request\":" (dialect-literal request)))
            (put parts (cat ",\"next_command\":" (dialect-literal cmd)))))
        (put parts (cat3 ",\"rounds\":[" (reason-json round report) "]}"))
        (print (join parts "")))
      (progn
        (console "stderr" (cat4 (cat3 prover " round " (decimal round))
                                 " (listed formulas only)\n" (reason-feedback (at report 1)) "\n"))
        (if done
          (when (/= (tag report) "invalid") (print (get report 0)))
          (progn (print request) (print (cat "Submit the full revision on stdin to " cmd))))))
    (require (/= (tag report) "invalid") "E_RESPONSE: invalid agent response")
    (require ok "E_PROOF: this draft has unverified claims")))

(defun reason-help () unit
  (print "lispect [--json] reasoning [--evidence FILE] [--loops 1..5] [--prover acl2|lean] [--round N] [QUESTION|-]")
  (print "Default: your current agent writes the answer. A question returns drafting instructions.")
  (print "Submit (answer \"text\" CONCLUSION (premise \"claim\" FORMULA) ...) on stdin with -.")
  (print "Use (fact \"public subject\" \"field\" \"value\") for search suggestions. Compare with --evidence FILE.")
  (print "Round 0 is the draft. Follow the returned command for each revision (default 1).")
  (print "Only the listed formulas are checked. Requires timeout and ACL2 (default) or Lean.")
  (print "Optional generation: --model OLLAMA_NAME | --opencode PROVIDER/MODEL | --model-command EXE"))
(defun reason-command ((start i64) (json bool)) unit
  (let ((index (node (decimal start))) (cmd (one "timeout" (node "300")))
        (loops (node "")) (prover (node "")) (question (node "")) (round (node "")) (evidence (node "")))
    (while (< (pos index) (argc))
      (let ((flag (arg (pos index))))
        (move index (+ (pos index) 1))
        (cond
          ((or (= flag "--evidence") (= flag "--loops") (= flag "--round") (= flag "--prover")
               (= flag "--model") (= flag "--opencode") (= flag "--model-command"))
           (require (< (pos index) (argc)) (cat "E_USAGE: missing value for " flag))
           (let ((v (arg (pos index))))
             (move index (+ (pos index) 1))
             (cond
               ((= flag "--loops")
                (require (and (not (found loops)) (= (bytes v) 1) (>= (peek v 0) 49) (<= (peek v 0) 53))
                         "E_USAGE: expected one --loops value from 1 to 5")
                (set-tag! loops v))
               ((= flag "--evidence")
                (require (and (not (found evidence)) (/= v "") (not (begins v "-")))
                         "E_USAGE: expected one --evidence FILE")
                (set-tag! evidence v))
               ((= flag "--round")
                (require (and (not (found round)) (= (bytes v) 1) (>= (peek v 0) 48) (<= (peek v 0) 53))
                         "E_USAGE: expected one --round value from 0 to --loops")
                (set-tag! round v))
               ((= flag "--prover")
                (require (and (not (found prover)) (or (= v "acl2") (= v "lean")))
                         "E_USAGE: expected one --prover acl2 or lean")
                (set-tag! prover v))
               (else
                (require (and (= (size cmd) 1) (/= v "") (not (begins v "-"))) "E_USAGE: expected one model")
                (cond ((= flag "--model")
                       (put cmd "ollama") (put cmd "run") (put cmd v) (put cmd "--hidethinking"))
                      ((= flag "--opencode")
                       (put cmd "opencode") (put cmd "--standalone") (put cmd "run")
                       (put cmd "--agent") (put cmd "plan") (put cmd "--title") (put cmd "Lispect reasoning")
                       (put cmd "--model") (put cmd v))
                      (else (put cmd v)))))))
          (else
           (require (and (not (found question)) (or (= flag "-") (not (begins flag "-"))) (/= flag ""))
                    "E_USAGE: expected one question or -")
           (set-tag! question flag)))))
    (let* ((n (if (found loops) (pos loops) 1)) (i (if (found round) (pos round) 0))
           (backend (if (found prover) (tag prover) "acl2")) (q (tag question)))
      (require (<= i n) "E_USAGE: --round exceeds --loops")
      (when (found evidence)
        (require (and (= (size cmd) 1) (or (= q "-") (= q "") (begins (repl-trim q) "(answer")))
                 "E_USAGE: --evidence requires an agent submission"))
      (cond
        ((> (size cmd) 1)
         (require (not (found round)) "E_USAGE: --round is for the current agent only")
         (let ((s (if (= q "-") (read-file "-") q)))
           (require (/= (repl-trim s) "") "E_USAGE: expected a nonempty question or -")
           (reason-loop cmd s n backend json)))
        ((or (= q "-") (and (= q "") (/= (console "tty" "") "yes")) (begins (repl-trim q) "(answer"))
         (reason-agent-turn (if (or (= q "-") (= q "")) (read-file "-") q) i n backend json
                            (if (found evidence) (reason-evidence (tag evidence)) (node ""))))
        ((and (= q "") (not (found round)) (not (found evidence))) (reason-help))
        (else
         (require (and (not (found round)) (/= (repl-trim q) "")) "E_USAGE: submit the answer with -")
         (reason-agent-request q n backend json))))))
; END REASONING
(defun compiler-command? ((op str)) bool
  (or (= op "translate") (= op "check") (= op "describe") (= op "eval") (= op "verify") (= op "build")
      (= op "run") (= op "asm") (= op "emit-c") (= op "emit-eval") (= op "emit-metal")
      (= op "emit-metal-host") (= op "optimize") (= op "emit-proof") (= op "emit-kernel")
      (= op "check-mlx") (= op "emit-mlx")))
(defun command ((offset i64)) unit
  (let* ((implicit (not (compiler-command? (arg offset)))) (jobs (node ""))
         (op (cond ((mlx-command?) (if (= (arg 0) "check-mlx") "check" "emit-c"))
                   (implicit "run") (else (arg offset))))
         (index (node (decimal (if implicit offset (+ offset 1)))))
         (path (node "")) (out (node "")) (language (node "")) (infer (node ""))
         (shared (node "")) (batch (node "")) (arm (node "")) (reference (node "")) (portable (node ""))
         (policy (opt-policy)) (opts (compiler-options (= offset 1))))
    (require (or implicit (> (argc) (+ offset 1))) "E_USAGE: expected command and input")
    (while (and (< (pos index) (argc)) (not (and (= op "run") (found path))))
      (let* ((flag (arg (pos index))))
        (move index (+ (pos index) 1))
        (cond ((= flag "--json") (set-tag! (at opts 5) "json"))
              ((or (= flag "--opt-report") (= flag "--opt-in") (= flag "--disable-rule"))
               (require (< (pos index) (argc)) (cat "E_USAGE: missing value for " flag))
               (opt-choice policy flag (arg (pos index))) (tick index))
              ((= flag "--lang")
               (require (and (not (found language)) (< (pos index) (argc))) "E_USAGE: expected one language")
               (let ((choice (arg (pos index))))
                 (require (or (= choice "lispect") (= choice "common-lisp") (= choice "cl")
                              (= choice "elisp") (= choice "emacs-lisp")) "E_USAGE: unknown language")
                 (set-tag! language choice) (move index (+ (pos index) 1))))
              ((= flag "--infer") (set-tag! infer "yes"))
              ((= flag "--no-interval") (set-tag! (at opts 6) "off"))
              ((= flag "--c") (set-tag! portable "yes"))
              ((= flag "--arm64-reference") (set-tag! reference "yes") (set-tag! arm "yes"))
              ((= flag "--arm64") (set-tag! arm "yes"))
              ((= flag "--shared")
               (require (and (or (= op "build") (= op "emit-c")) (not (found shared))) "unexpected --shared")
               (set-tag! shared "yes"))
              ((= flag "--batch")
               (require (and (not (found batch)) (< (pos index) (argc))) "expected batch layout")
               (set-tag! batch (arg (pos index))) (move index (+ (pos index) 1))
               (require (found batch) "empty batch layout"))
              ((= flag "--safe") (set-tag! (at opts 1) "safe"))
              ((= flag "--verified") (unless (= (get opts 1) "safe") (set-tag! (at opts 1) "yes")))
              ((= flag "--jobs")
               (require (and (not (found jobs)) (or (= op "build") (= op "run") (= op "asm") (= op "emit-c")))
                        "E_USAGE: unexpected --jobs")
               (set-tag! jobs "yes")
               (let* ((n (arg-int (pos index))))
                 (require (and (>= n 1) (<= n 64)) "jobs must be between 1 and 64")
                 (move (at opts 0) n) (move index (+ (pos index) 1))))
              ((and (= flag "-o") (= op "build") (not (found out)))
               (set-tag! out (arg (pos index))) (move index (+ (pos index) 1)))
              ((and (not (= op "eval")) (begins flag "-") (/= flag "-")) (error "E_USAGE: unknown option"))
              ((not (found path)) (set-tag! path flag))
              (else (error "unexpected argument")))))
    (require (found path) "missing file")
    (when (= (get opts 1) "safe")
      (require (and (not (or (found shared) (mlx-command?)))
                    (or (= op "build") (= op "run") (= op "eval") (= op "check")
                        (= op "verify") (= op "emit-c") (= op "translate")))
               "E_USAGE: --safe requires a core Lispect program"))
    (when (mlx-command?)
      (require (and (= (argc) 2) (= (get opts 0) "1")) "expected one MLX source file"))
    (when (found portable)
      (require (and (not (found arm)) (or (= op "build") (= op "run"))) "unexpected --c"))
    (when (and (native-arm64?) (not (found portable)) (not (found shared)) (not (found arm))
               (or (= op "build") (= op "run") (= op "eval")) (= (get opts 0) "1") (= (get opts 6) "auto"))
      (set-tag! arm "default"))
    (when (found arm)
      (require (and (or (= op "build") (= op "run") (= op "eval")) (not (found shared)) (= (get opts 0) "1"))
               "ARM64 requires a sequential executable build or run")
      (set-tag! (at opts 6) (cond ((found reference) "arm64")
                                   ((= (get opts 6) "off") "arm64-no-interval")
                                   (else "arm64-opt"))))
    (require (or (found shared) (not (found batch))) "--batch requires --shared")
    (if (found shared)
      (progn (put (at opts 0) (tag batch)) (set-tag! (at opts 6) "off")
             (set-tag! (at opts 1) "yes")) (progn0))
    (diagnostic-at (if (= op "eval") "<eval>" (tag path)) 0 (= (get opts 5) "json"))
    (let* ((eval-mode (= op "eval"))
           (lang (dialect-select (tag language) (if eval-mode "" (tag path))))
           (foreign (/= lang "lispect")))
      (opt-check policy op (tag path) (tag out) foreign (get opts 6) (found shared))
      (when (found infer)
        (require (not (or foreign (mlx-command?))) "E_USAGE: --infer requires Lispect source"))
      (require (or foreign (found infer) (/= op "translate")) "E_USAGE: translate needs --lang common-lisp or elisp, or --infer")
      (when foreign
        (require (and (or (= op "build") (= op "run") (= op "check") (= op "translate") (= op "emit-c"))
                      (not (found shared)) (= (get opts 1) "no") (not (mlx-command?)))
                 "E_USAGE: Lisp dialects support build, run, check, translate and emit-c without --shared or --verified"))
    (let* ((raw (if eval-mode (tag path) (load-source (tag path))))
           (input (if foreign (dialect-translate raw lang (= (get opts 5) "json")) raw))
           (parsed (compiler-read input opts (= op "describe")))
           (declarations (if (= op "describe") (copy (at opts 5)) (missing)))
           (rules (rw-prepare parsed (at opts 5)))
           (prepare (or (found infer) (and (not foreign) (not (mlx-command?)) (ri-needed? parsed))))
           (typed (if prepare (repl-prepare parsed "file" (at opts 5)) parsed))
           (surface (and (not foreign) (fold (i 0 (size typed)) (yes false) (or yes (sx-surface? (at typed i))))))
           (forms (if surface (sx-module typed (at opts 5)) typed))
           (src (if (or prepare surface) (repl-source forms) input))
           (kernel-mode (and (> (size forms) 0) (= (head (at forms 0)) "defkernel")))
           (code (if kernel-mode
                   (progn (require (and (not (found policy)) (= (size (at policy 0)) 0)
                                        (= (size (at policy 1)) 0)) "E_USAGE: expected a Lispect source region")
                          (require (/= (get opts 1) "safe") "E_USAGE: --safe requires a core Lispect program")
                          (require (not (or (= (tag arm) "yes") (found shared))) "cannot export a Metal kernel") (gpu-compile forms op opts))
                   (if (found arm) (ao-compile src forms (if eval-mode "emit-eval" op) opts policy)
                     (iv-dispatch src forms (cond (eval-mode "emit-eval") ((or (= op "describe") (= op "translate")) "check") ((= op "asm") "emit-c") (else op)) opts policy)))))
      ; A packed encoder may publish only after the ordinary checker has
      ; accepted this exact source, including its ownership transitions.
      (unless (and (not foreign) (not prepare) (not surface) (found arm) (not (found reference)) (= op "build")
                   (= (size (at policy 0)) 0)
                   (found out) (/= (tag path) (tag out)) (= (get opts 1) "no")
                   (unsafe (native-assemble input (tag path) (tag out) (builtins) (function pack-body))))
      (cond ((= op "translate") (print src))
            ((or (= op "check") (= op "verify")) (compiler-summary opts kernel-mode (or (= op "verify") (= (get opts 1) "safe")) rules))
            ((= op "describe")
             (each declarations (lambda ((row node)) unit
               (when (= (head (at row 0)) "defdata")
                 (describe-data (at row 0) (tag row) (= (get opts 5) "json")))))
             (fold (i 0 (size forms)) (n 0)
               (when (= (head (at forms i)) "defun")
                 (let ((row (at (at opts 5) i)))
                   (describe-one (if (> (size row) 1) (at row 1) (at forms i)) (tag row) (= (get opts 5) "json")))) 0)
             (progn0))
            ((= op "asm") (compiler-asm code))
            ((or (= op "optimize") (= op "emit-kernel") (= op "emit-proof") (= op "emit-c") (= op "emit-eval") (= op "emit-metal") (= op "emit-metal-host")) (write-code code))
            ((= op "build") (require (found out) "expected -o EXE")
             (publish code (tag path) (tag out)))
            ((or (= op "run") eval-mode) (run-code code (pos index)))
            (else (error "unknown compiler command"))))))))
; BEGIN VALIDATION
; The reviewed source and the test manifest are independent inputs. Compare
; reader trees, so whitespace, comments and case on symbols are immaterial.
(defun va-quote ((s str)) str
  (let ((parts (node "")))
    (fold (i 0 (bytes s)) (n 0)
      (let ((b (byte-at s i)) (hex "0123456789abcdef"))
        (if (< b 32)
          (put parts (cat3 "\\u00" (slice hex (/ b 16) (+ 1 (/ b 16)))
                                     (slice hex (rem b 16) (+ 1 (rem b 16)))))
          (put parts (cond ((= b 34) "\\\"") ((= b 92) "\\\\") (else (slice s i (+ i 1))))))) 0)
    (cat3 "\"" (join parts "") "\"")))
(defun va-bool ((ok bool)) str (if ok "true" "false"))
(defun va-event ((events node) (id str) (kind str) (ok bool) (fields str)) unit
  (unless ok (set-tag! events "failed"))
  (put events (cat4 (cat3 "{\"id\":" (va-quote id) ",\"kind\":") (va-quote kind)
                    (cat ",\"passed\":" (va-bool ok)) (cat fields "}"))))
(defun va-ok ((p node)) bool (= (tag p) "0"))
(defun va-result ((p node)) str
  (cat4 (cat ",\"exit\":" (tag p)) (cat ",\"stdout\":" (va-quote (get p 0)))
        ",\"stderr\":" (va-quote (get p 1))))
(defun va-text ((cmd node) (input str)) str
  (let ((p (run-process cmd input)))
    (require (va-ok p) (cat3 "E_VALIDATION: failed to run " (tag cmd) (cat " " (get p 1))))
    (get p 0)))
(defun va-hash ((path str) (input str)) str
  (let ((cmd (two "shasum" (node "-a") (node "256"))))
    (when (/= path "") (put cmd path))
    (slice (va-text cmd input) 0 64)))
(defun va-rules-in ((x node) (owner str) (rules node)) unit
  (when (group? x)
    (let ((op (head x)))
      (cond ((or (= op "defthm") (= op "defmacro"))
             (require (> (size x) 1) "E_VALIDATION: missing definition name")
             (push! rules (one (cat3 op "/" (get x 1)) x)))
            ((= op "defun")
             (require (> (size x) 4) "E_VALIDATION: incomplete function")
             ; Pin the signature and entry domain, including an absent requires.
             (let ((sig (fold (i 0 4) (v (node "(")) (add v (at x i)))))
               (fold (i 4 (size x)) (active true)
                 (let ((op (head (at x i))))
                   (when (and active (= op "requires")) (push! sig (at x i)))
                   (and active (clause? op))))
               (push! rules (one (cat "signature/" (get x 1)) sig)))
             (fold (i 4 (size x)) (n 0) (va-rules-in (at x i) (get x 1) rules) 0) (progn0))
            ((or (clause? op) (= op "assert") (= op "invariant"))
             (push! rules (one (cat3 owner "/" op) x)))
            ((= op "quote") (progn0))
            (else (each x (lambda ((child node)) unit (va-rules-in child owner rules))))))))
(defun va-rules ((forms node)) node
  (let ((out (node "")))
    (each forms (lambda ((x node)) unit (va-rules-in x "<script>" out))) out))
(defun va-preserve ((old node) (current node) (events node)) unit
  (let ((used (node "")))
    (each old (lambda ((r node)) unit
      (let* ((expected (repl-text (at r 0))) (match (node "")))
        (each current (lambda ((v node)) unit
          (when (and (not (found match)) (= (tag r) (tag v))
                     (= expected (repl-text (at v 0)))
                     (not (fold (i 0 (size used)) (seen false) (or seen (same-node? (at used i) v)))))
            (push! used v) (set-tag! match "yes"))))
        (va-event events (tag r) "preserved" (found match) (cat ",\"expected\":" (va-quote expected))))))))
; Keep execution examples separate from theorem names. Every manifest must
; specify both. A check without an executable observation cannot complete.
(defun va-manifest ((rows node)) unit
  (let ((seen (node "")) (has-rule (node "")) (has-case (node "")))
    (each rows (lambda ((row node)) unit
      (require (and (group? row) (>= (size row) 2) (= (size (at row 1)) 0) (/= (get row 1) "")
                    (not (found (lookup seen (get row 1)))))
               "E_VALIDATION: missing or duplicate requirement id")
      (put seen (get row 1))
      (cond ((= (head row) "theorem") (arity row 1) (set-tag! has-rule "yes"))
            ((= (head row) "case")
             (arity row 3)
             (require (and (group? (at row 2)) (= (get row 3) "\""))
                      "E_VALIDATION: expected (case id (\"arg\" ...) \"stdout\")")
             (each (at row 2) (lambda ((s node)) unit
               (require (= (tag s) "\"") "E_VALIDATION: case arguments must be strings")))
             (set-tag! has-case "yes"))
            ((= (head row) "mutant")
             (arity row 4)
             (require (and (= (size (at row 2)) 0) (= (size (at row 4)) 0))
                      "E_VALIDATION: expected (mutant id function body theorem)"))
            (else (error "E_VALIDATION: unknown requirement")))))
    (require (and (found has-case) (found has-rule))
             "E_VALIDATION: need at least one theorem and one executable case")))
(defun va-mutated ((forms node) (row node)) str
  (let ((out (node "(")) (changed (node "")))
    (each forms (lambda ((x node)) unit
      (if (and (= (head x) "defun") (= (get x 1) (get row 2)))
        (let ((fn (node "(")) (i (node "0")))
          (while (and (< (pos i) (size x)) (or (< (pos i) 4) (clause? (head (at x (pos i))))))
            (push! fn (at x (pos i))) (move i (+ 1 (pos i))))
          (push! fn (at row 3)) (push! out fn) (set-tag! changed "yes"))
        (push! out x))))
    (if (found changed) (repl-source out) "")))
(defun va-mutation ((forms node) (row node) (events node)) unit
  (let* ((src (va-mutated forms row)) (expected (cat3 "E_PROOF: " (get row 4) ": theorem"))
         (p (if (= src "") (two "1" (node "") (node "unknown mutant function"))
              (run-process (two "" (node "verify") (node "-")) src))))
    (va-event events (get row 1) "mutant"
      (and (not (va-ok p)) (repl-contains (get p 1) expected))
      (cat (cat ",\"expected\":" (va-quote expected)) (va-result p)))))
(defun va-case ((row node) (exe str) (kind str) (events node)) unit
  (let ((cmd (two "timeout" (node "10") (node exe))) (args (node "")))
    (each (at row 2) (lambda ((s node)) unit (put cmd (get s 0)) (put args (va-quote (get s 0)))))
    (let ((p (run-process cmd "")) (wanted (reason-field row 3)))
      (va-event events (get row 1) kind (and (va-ok p) (= (get p 0) wanted) (= (get p 1) ""))
        (cat4 (cat3 ",\"args\":[" (join args ",") "]") ",\"expected\":" (va-quote wanted) (va-result p))))))
(defun va-test ((src str) (rows node) (ref bool) (events node)) unit
  (let* ((dir (repl-trim (va-text (two "mktemp" (node "-d") (node "/tmp/lispect.XXXXXXXX")) "")))
         (exe (cat dir "/app")) (cmd (two "" (node "--json") (node "build"))))
    (require (and (begins dir "/tmp/lispect.") (> (bytes dir) 13)) "E_VALIDATION: staging failed")
    (put cmd "--verified") (when ref (put cmd "--arm64-reference"))
    (put cmd "-") (put cmd "-o") (put cmd exe)
    (let ((p (run-process cmd src)))
      (va-event events (if ref "reference" "native") "verified-build" (va-ok p)
        (cat (va-result p) (if (va-ok p) (cat ",\"sha256\":" (va-quote (va-hash exe ""))) "")))
      (when (va-ok p)
        (each rows (lambda ((row node)) unit
          (when (= (head row) "case") (va-case row exe (if ref "reference-case" "case") events))))))
    (va-text (two "rm" (node "-f") (node exe)) "")
    (va-text (one "rmdir" (node dir)) "") (progn0)))
(defun va-git ((rev str) (path str)) str
  (require (and (/= path "") (not (begins path "/")) (not (begins rev "-"))
                (not (repl-contains rev ":"))) "E_VALIDATION: use a revision and repository-relative paths")
  (va-text (two "git" (node "show") (node (cat3 rev ":" path))) ""))
(defun va-run ((src str) (base str) (spec str) (ref bool) (json bool)) unit
  (let* ((forms (read-all src)) (rules (va-rules forms)) (rows (read-all spec))
         (events (node "")) (old (va-rules (read-all base))))
    (va-manifest rows)
    (va-preserve old rules events)
    (each rows (lambda ((row node)) unit
      (when (= (head row) "theorem")
        (let ((key (cat "defthm/" (get row 1))))
          (va-event events (get row 1) "required-theorem"
            (and (found (lookup old key)) (found (lookup rules key))) "")))))
    (let ((preserved (not (found events))))
      (when preserved
        (va-test src rows false events)
        (unless (found events)
          (when ref (va-test src rows true events))
          (each rows (lambda ((row node)) unit
            (when (= (head row) "mutant") (va-mutation forms row events))))))
      (let ((ok (not (found events))))
        (if json
          (print (cat4 (cat3 "{\"complete\":" (va-bool ok) ",\"scope\":\"manifest\"")
                  (cat ",\"specification_preserved\":" (va-bool preserved))
                  (cat3 ",\"source_sha256\":" (va-quote (va-hash "" src))
                        (cat ",\"baseline_sha256\":" (va-quote (va-hash "" base))))
                  (cat4 ",\"requirements_sha256\":" (va-quote (va-hash "" spec))
                        (cat ",\"checks\":[" (join events ",")) "]}")))
          (progn (each events (lambda ((event node)) unit (print (tag event))))
                 (print (if ok "All declared requirements passed." "Validation incomplete."))))
        (require ok "E_VALIDATION: required checks failed or incomplete")))))
(defun va-help () unit
  (print "lispect [--json] validate (--baseline REV | --baseline-file FILE) --requirements FILE [--reference] SOURCE")
  (print "Use repository-relative paths with REV. File mode needs an independently trusted manifest.")
  (print "Manifest: (theorem name) (case id (\"arg\") \"expected\\n\") (mutant id function body theorem)"))
(defun va-command ((start i64) (json bool)) unit
  (let ((i (node (decimal start))) (src (node "")) (base (node "")) (spec (node ""))
        (git (node "")) (ref (node "")) (machine (node (if json "yes" ""))))
    (while (< (pos i) (argc))
      (let ((flag (arg (pos i))))
        (move i (+ 1 (pos i)))
        (cond ((= flag "--json") (set-tag! machine "yes"))
              ((= flag "--reference") (set-tag! ref "yes"))
              ((or (= flag "--baseline") (= flag "--baseline-file") (= flag "--requirements"))
               (let ((field (share (if (= flag "--requirements") spec base))))
                 (require (and (not (found field)) (< (pos i) (argc)) (/= (arg (pos i)) ""))
                          "E_USAGE: expected a single value per validation option")
                 (when (= flag "--baseline") (set-tag! git "yes"))
                 (set-tag! field (arg (pos i))) (move i (+ 1 (pos i)))))
              (else (require (and (not (found src)) (not (begins flag "-"))) "E_USAGE: expected one SOURCE")
                    (set-tag! src flag)))))
    (require (and (found src) (found base) (found spec)) "E_USAGE: see lispect validate --help")
    (let ((manifest (read-file (tag spec))))
      (when (found git)
        (require (= manifest (va-git (tag base) (tag spec))) "E_VALIDATION: requirements changed from baseline"))
      (va-run (read-file (tag src))
        (if (found git) (va-git (tag base) (tag src)) (read-file (tag base)))
        manifest (found ref) (found machine)))))
; END VALIDATION
(defun main () unit
  (let ((json (and (> (argc) 0) (= (arg 0) "--json"))))
    (diagnostic-at "<command>" 0 json)
  (cond ((or (= (argc) 0) (and json (= (argc) 1)) (= (arg (if json 1 0)) "repl"))
         (require (<= (argc) (if json 2 1)) "E_USAGE: repl takes no arguments")
         (repl json))
        ((= (arg (if json 1 0)) "validate")
         (let ((start (if json 2 1)))
           (if (and (= (argc) (+ start 1)) (= (arg start) "--help")) (va-help)
             (va-command start json))))
        ((= (arg (if json 1 0)) "reasoning")
         (let ((start (if json 2 1)))
           (if (and (= (argc) (+ start 1)) (= (arg start) "--help")) (reason-help)
             (reason-command start json))))
        ((and (native-arm64?)
              (or (= (arg 0) "compile") (= (arg 0) "compile-owned") (= (arg 0) "compile-c-closed")
                  (and (= (arg 0) "build") (>= (argc) 2)
                       (or (= (arg 1) "--emacs")
                           (and (>= (argc) 4) (= (arg 2) "-o") (dialect-suffix (arg 3) ".app"))))
                  (and (>= (argc) 2) (= (arg 0) "emacs") (or (= (arg 1) "compile") (= (arg 1) "build")))))
         (console "exec-helper" "tools/lispect") (progn0))
        ((and (native-arm64?) (>= (argc) 2) (= (arg 0) "emacs")
              (or (= (arg 1) "cross") (= (arg 1) "install")))
         (console "exec-helper" "tools/lispect") (progn0))
        ((= (arg 0) "--reasoning-parse") (reason-parse))
        ((= (arg 0) "--repl-input") (repl-worker (arg 1) (= (argc) 3)))
        ((or (= (arg 0) "--help") (= (arg 0) "-h") (= (arg 0) "help"))
         (print "lispect repl  |  lispect [--json] describe FILE  |  lispect asm FILE")
         (print "lispect validate --help  |  check preserved rules and executable results")
         (print "lispect reasoning --help  |  revise a model answer with ACL2 or Lean")
         (print "lispect build|run|check|translate|emit-c --lang common-lisp|elisp FILE  (.cl or .el auto)")
         (print "lispect build|run|check|verify|describe|translate --infer FILE  |  infer Lispect signatures")
         (print "lispect build|run|check --safe FILE  |  require proofs and exclude native and process primitives")
         (print "lispect check|verify|emit-metal|emit-metal-host|emit-c|build|run [--verified] [--jobs N] FILE [-o OUT]")
         (print "lispect check-mlx|emit-mlx FILE  |  see tools/lispect-mlx for linking")
         (when (native-arm64?) (print "lispect compile FILE.php -o EXE  |  experimental, requires PHP 8 and Python 3"))
         (when (native-arm64?) (print "lispect compile FILE.go -o EXE  |  experimental, requires Go"))
         (when (native-arm64?) (print "lispect compile FILE.c|FILE.cpp|FILE.m|FILE.swift|FILE.ll|FILE.lir [--arm64|--llvm|--emit-ir] [-c] [-framework NAME] -o OUTPUT  |  experimental"))
         (when (native-arm64?) (print "lispect compile EMACS_SOURCE [-o Emacs.app] [--emit-lispect DIR] [--plan]"))
         (when (native-arm64?) (print "lispect emacs cross prepare|core|all|eln [SOURCE [WORK [JOBS]]]  |  macOS archive"))
         (when (native-arm64?) (print "lispect emacs install [WORK DEST.app]  |  macOS archive"))
         (print "lispect build|run --arm64 FILE [-o EXE]  |  native Apple silicon")
         (print "lispect build|run --arm64-reference|--c FILE  |  force reference or C backend")
         (print "lispect build --shared [--batch LAYOUT] FILE -o LIB")
         (print "lispect build|emit-c --opt-report NEW.json [--opt-in RULE] [--disable-rule RULE] FILE")
         (print "lispect optimize|emit-kernel|emit-proof FILE  |  --no-interval disables CPU specialization")
         (print "lispect eval FORMS  |  lispect --json verify FILE"))
        ((or (= (arg 0) "--version") (= (arg 0) "-V")) (print "lispect 0.17.0"))
        (else (command (if json 1 0))))))
(main)
