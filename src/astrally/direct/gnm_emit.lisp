; Lower the packaged GNM floating-point S-expressions to portable native C.
; No model data or user paths are interpolated into the generated program.

(defun whitespace ((ch i64)) bool
  (or (= ch 9) (= ch 10) (= ch 13) (= ch 32)))

(defun next-byte ((source str) (cursor node)) i64
  (let ((i (integer (tag cursor))))
    (if (< i (bytes source)) (byte-at source i) 0)))

(defun step ((cursor node)) unit
  (set-tag! cursor (decimal (+ (integer (tag cursor)) 1))))

(defun skip ((source str) (cursor node)) unit
  (while (or (whitespace (next-byte source cursor)) (= (next-byte source cursor) 59))
    (if (= (next-byte source cursor) 59)
      (while (and (/= (next-byte source cursor) 10) (/= (next-byte source cursor) 0))
        (step cursor))
      (step cursor))))

(defun token-byte ((ch i64)) bool
  (or (and (>= ch 97) (<= ch 122)) (and (>= ch 48) (<= ch 57))
      (= ch 46) (= ch 95) (= ch 43) (= ch 45) (= ch 42) (= ch 47)
      (= ch 60) (= ch 61) (= ch 62)))

(defun form ((source str) (cursor node)) node
  (skip source cursor)
  (if (= (next-byte source cursor) 40)
    (let ((parts (node "(")))
      (step cursor)
      (skip source cursor)
      (while (and (/= (next-byte source cursor) 41) (/= (next-byte source cursor) 0))
        (push! parts (form source cursor))
        (skip source cursor))
      (assert (= (next-byte source cursor) 41))
      (step cursor)
      parts)
    (let ((first (integer (tag cursor))))
      (while (token-byte (next-byte source cursor)) (step cursor))
      (assert (< first (integer (tag cursor))))
      (node (slice source first (integer (tag cursor)))))))

(defun word ((parts node) (i i64)) str (tag (at parts i)))

(defun comma-expressions ((parts node) (first i64)) str
  (fold (i first (size parts)) (s "")
    (cat s (cat (if (= i first) "" ", ") (expr (at parts i))))))

(defun expr ((tree node)) str
  (if (/= (tag tree) "(") (tag tree)
    (let ((op (word tree 0)))
      (cond
        ((= op "at")
         (cat (expr (at tree 1)) (cat "[" (cat (expr (at tree 2)) "]"))))
        ((= op "select")
         (cat "(" (cat (expr (at tree 1))
           (cat " ? " (cat (expr (at tree 2))
             (cat " : " (cat (expr (at tree 3)) ")")))))))
        ((or (= op "+") (= op "-") (= op "*") (= op "/") (= op "eq")
             (= op "ne") (= op "lt") (= op "le") (= op "gt") (= op "ge"))
         (let ((infix (cond ((= op "eq") "==") ((= op "ne") "!=")
                           ((= op "lt") "<") ((= op "le") "<=")
                           ((= op "gt") ">") ((= op "ge") ">=")
                           (else op))))
           (if (= (size tree) 2)
             (cat "(" (cat infix (cat (expr (at tree 1)) ")")))
             (cat (fold (i 2 (size tree)) (s (cat "(" (expr (at tree 1))))
                    (cat s (cat " " (cat infix (cat " " (expr (at tree i))))))) ")"))))
        ((= op "addr") (cat "(&" (cat (expr (at tree 1)) ")")))
        (else (cat op (cat "(" (cat (comma-expressions tree 1) ")"))))))))

(defun c-type ((kind str)) str
  (cond ((= kind "i64") "int64_t") ((= kind "void") "void")
        ((= kind "f64") "double") ((= kind "f32") "float")
        ((= kind "in32") "const float *") ((= kind "in64") "const double *")
        ((= kind "index") "const int32_t *")
        ((= kind "out32") "float *") ((= kind "out64") "double *")
        (else (error "Unknown GNM numeric type") "")))

(defun statements ((tree node) (first i64) (indent str)) unit
  (fold (i first (size tree)) (written 0)
    (statement (at tree i) indent)
    (+ written 1))
  (write ""))

(defun statement ((term node) (indent str)) unit
  (let* ((op (word term 0)) (nested (cat indent "  ")))
    (write indent)
    (cond
      ((= op "var")
       (print (cat (c-type (word term 1)) (cat " " (cat (word term 2)
         (cat " = " (cat (expr (at term 3)) ";")))))))
      ((= op "array")
       (print (cat (c-type (word term 1)) (cat " " (cat (word term 2)
         (cat "[" (cat (expr (at term 3)) "];")))))))
      ((= op "set")
       (print (cat (expr (at term 1)) (cat " = " (cat (expr (at term 2)) ";")))))
      ((= op "return") (print (cat "return " (cat (expr (at term 1)) ";"))))
      ((= op "for")
       (let ((i (word term 1)))
         (write (cat "for (int64_t " (cat i " = ")))
         (write (expr (at term 2)))
         (write (cat "; " (cat i " < ")))
         (write (expr (at term 3)))
         (print (cat "; ++" (cat i ") {"))))
       (statements term 4 nested)
       (print (cat indent "}")))
      ((= op "when")
       (print (cat "if (" (cat (expr (at term 1)) ") {")))
       (statements term 2 nested)
       (print (cat indent "}")))
      (else (print (cat (expr term) ";"))))))

(defun emit-function ((definition node)) unit
  (let ((kind (word definition 0)) (parameters (at definition 3)))
    (assert (or (= kind "fn") (= kind "export")))
    (let ((args (fold (i 0 (size parameters)) (s "")
                  (let ((p (at parameters i)))
                    (cat s (cat (if (= i 0) "" ", ")
                      (cat (c-type (word p 0)) (cat " " (word p 1)))))))))
      (print (cat (if (= kind "fn") "static " "") (cat (c-type (word definition 1))
        (cat " " (cat (word definition 2) (cat "(" (cat args ") {"))))))))
    (statements definition 4 "  ")
    (print "}")
    (print "")))

(let ((source (read-file (arg 0))) (cursor (node "0")))
  (print "#include <stdint.h>")
  (print "#include <math.h>")
  (skip source cursor)
  (while (/= (next-byte source cursor) 0)
    (emit-function (form source cursor))
    (skip source cursor)))
