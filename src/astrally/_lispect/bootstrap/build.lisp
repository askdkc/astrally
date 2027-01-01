; Run with a trusted compiler and an empty work directory as arguments.
; Build the runtime twice as well as the compiler. Comparing only the
; program region would miss changes inherited from the original host.
(defun checked ((cmd node) (input str)) unit
  (let ((r (run-process cmd input)))
    (console "stderr" (tag (at r 1)))
    (unless (= (tag r) "0") (error (cat "bootstrap failed: " (tag cmd))))))
(defun pair_command ((program str) (a str) (b str)) node
  (let ((cmd (node program))) (push! cmd (node a)) (push! cmd (node b)) cmd))
(defun stage ((host str) (dir str) (driver_source str)) str
  (let* ((driver (cat dir "/driver")) (mkdir (node "mkdir"))
         (compile (pair_command host "build" "--arm64"))
         (link (pair_command driver "build" dir)))
    (push! mkdir (node dir)) (checked mkdir "")
    (push! compile (node "-")) (push! compile (node "-o")) (push! compile (node driver))
    ; The bundled seed predates unsafe and share. Adapt only the trusted
    ; bootstrap driver for that seed. Never change the compiler input.
    (let* ((probe (run-process (pair_command host "check" "-") "(unsafe (native-step 0 0 0))"))
           (sharing (run-process (pair_command host "check" "-") "(share (node \"\"))"))
           (driver (if (= (tag sharing) "0") driver_source
                     (cat "(defmacro share (v) `,v)\n" driver_source))))
      (checked compile (if (= (tag probe) "0") driver
                        (cat "(defmacro unsafe (op) `,op)\n" driver))))
    (push! link (node "compiler/lispect.lisp"))
    (checked link "")
    (cat dir "/first")))
(defun bootstrap ((host str) (work str)) unit
  (let* ((source (read-file "compiler/lispect.lisp")) (end (- (bytes source) 7))
         (a (cat work "/a")) (b (cat work "/b")))
    (unless (= (slice source end (bytes source)) "(main)\n") (error "expected final (main)"))
    (let* ((driver (cat (slice source 0 end) (read-file "bootstrap/native.lisp")))
           (first (stage host a driver)) (second (stage first b driver))
           (verify (pair_command "codesign" "--verify" "--strict")))
      (checked (pair_command "cmp" (cat a "/runtime") (cat b "/runtime")) "")
      (checked (pair_command "cmp" first second) "")
      (push! verify (node second)) (checked verify ""))))
(bootstrap (arg 0) (arg 1))
