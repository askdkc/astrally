; argv vectors are always NUL terminated. Never interpret a filename as
; shell syntax. Redirect via anonymous files to avoid pipe deadlocks.
(defun argv_push ((v i64) (s i64)) i64
  (let* ((i (ld v))) (st (+ v (* 8 (+ i 1))) s) (st v (+ i 1)) v))
(defun arguments ((command i64) (n i64)) i64
  (argv_push (storage (* 8 (+ n 3))) command))
(defun wait_child ((pid i64)) i64
  (when (< pid 0) (die (addr "cannot fork")))
  (let* ((status (storage 8)))
    (while (< (sys_waitpid pid status 0) 0)
      (unless (= (ld32 (sys___error)) 4) (die (addr "cannot wait"))))
    (let* ((s (ld32 status)))
      (sys_free status) (if (= (logand s 127) 0) (logand (shr s 8) 255) 1))))
(defun redirect ((file i64) (fd i64)) i64
  (when (/= file 0)
    (when (< (sys_dup2 (sys_fileno file) fd) 0) (sys__exit 126))
    (sys_fclose file)) 0)
(defun spawn ((v i64) (input i64) (out i64) (errors i64)) i64
  (flush_output)
  (let* ((pid (sys_fork)))
    (when (= pid 0)
      (redirect input 0) (redirect out 1) (redirect errors 2)
      (sys_execvp (field v 8) (+ v 8)) (sys__exit 127))
    (sys_free v) (wait_child pid)))
; Bounded build jobs. The first line names a new log file, the second
; an absolute executable, and remaining lines are individual arguments.
; The driver waits for its own children, including after a sibling fails.
(defun io_start ((d i64) (src i64)) i64
  (let* ((s (check_ptr (sys_strdup src))) (n (sys_strlen s))
         (v (storage (* 8 4098))) (count (fold (i 0 n) (k 0)
            (if (/= (ld8 (+ s i)) 10) k
              (progn
                (when (>= k 4096) (die (addr "too many arguments")))
                (st8 (+ s i) 0)
                (st (+ v (* k 8)) (+ (+ s i) 1)) (+ k 1))))))
    (when (or (= count 0) (/= (ld8 s) 47) (/= (ld8 (ld v)) 47)) (die (addr "expected absolute job paths")))
    (let* ((f (sys_fopen s (addr "wbx"))))
      (when (= f 0) (die (addr "cannot create job log")))
      (flush_output)
      (let* ((pid (sys_fork)))
        (when (= pid 0)
          (let* ((fd (sys_fileno f)))
            (when (or (< (sys_dup2 fd 1) 0) (< (sys_dup2 fd 2) 0)) (sys__exit 126))
            (when (> fd 2) (sys_close fd)))
          (sys_execv (ld v) v) (sys__exit 127))
        (sys_fclose f) (sys_free s) (sys_free v)
        (decimal_out d pid)))))
(defun io_wait ((d i64) (s i64)) i64
  (let* ((pid (sys_strtoll s 0 10)))
    (when (or (<= pid 0) (> pid 2147483647)) (die (addr "invalid process ID")))
    (decimal_out d (wait_child pid))))
; Return the finished PID and exit status together. The project driver
; owns its children and can immediately refill whichever slot became free.
(defun io_wait_next ((d i64)) i64
  (let* ((status (storage 16)) (slot (+ status 8)))
    (st slot (sys_waitpid -1 status 0))
    (while (and (< (ld slot) 0) (= (ld32 (sys___error)) 4))
      (st slot (sys_waitpid -1 status 0)))
    (when (<= (ld slot) 0) (die (addr "no pending build job")))
    (let* ((s (ld32 status)) (signal0 (logand s 127))
           (code (if (= signal0 0) (logand (shr s 8) 255) (+ 128 signal0))))
      (decimal_out d (+ (shl (ld slot) 8) code)))
    (sys_free status)))
; Project builds can keep compiler scratch I/O on the same volume as
; their outputs. Preserve the libc default for other invocations.
(defun process_scratch () i64
  (let* ((base (sys_getenv (addr "LISPECT_STAGE_DIR"))))
    (when (and (/= base 0) (/= (ld8 base) 47)) (die (addr "expected absolute staging directory")))
    base))
(defun process_stream () i64
  (let* ((base (process_scratch)))
    (if (= base 0) (sys_tmpfile)
      (let* ((path (concat base (addr "/stream.XXXXXX"))) (fd (sys_mkstemp path)))
        (when (< fd 0) (die (addr "cannot stage process stream")))
        (when (/= (sys_unlink path) 0)
          (sys_close fd) (die (addr "cannot anonymize process stream")))
        (sys_free path)
        (let* ((f (sys_fdopen fd (addr "w+"))))
          (when (= f 0) (sys_close fd))
          f)))))
(defun staged ((input i64)) i64
  (let* ((f (process_stream)))
    (when (or (= f 0) (< (sys_fputs input f) 0) (/= (sys_fseek f 0 0) 0))
      (die (addr "cannot stage process"))) f))
(defun rewind_read ((d i64) (f i64)) i64
  (when (/= (sys_fseek f 0 0) 0) (die (addr "cannot seek output")))
  (input_text d f) (sys_fclose f))
(defun append_output ((d i64) (root i64) (f i64)) i64
  (rewind_read root f) (p_node root root) (append_value (obj d) root))
(defun p_process ((d i64) (command i64) (input i64)) i64
  (node_access command false)
  (let* ((in (staged (text input))) (out (process_stream)) (errors (process_stream))
         (name (text (+ (obj command) 56))) (n (field (obj command) 32))
         (v (arguments (if (= (ld8 name) 0) (ld (global 88)) name) n)))
    (when (or (= out 0) (= errors 0)) (die (addr "cannot stage process")))
    (fold (i 0 n) (k 0) (argv_push v (text (label_at command i))) 0)
    (let* ((status (spawn v in out errors)) (root (enter 1)))
      (sys_fclose in)
      (decimal_out root status) (p_node d root)
      (append_output d root out) (append_output d root errors) (leave root))))
(defun solver ((d i64) (input i64) (optional bool)) i64
  (let* ((in (staged (text input))) (out (check_ptr (process_stream)))
         (v (arguments (addr "z3") 2)))
    (argv_push v (addr "-in")) (argv_push v (addr "-smt2"))
    (let* ((status (spawn v in out 0)))
      (sys_fclose in)
      (if (or (/= status 0) (/= (sys_fseek out 0 2) 0) (<= (sys_ftell out) 0))
        (progn (sys_fclose out)
          (if optional (literal d (addr "unknown\n")) (die (addr "E_SOLVER: Z3 unavailable or failed"))))
        (rewind_read d out)))))
(defun p_z3 ((d i64) (s i64)) i64 (solver d s false))
(defun p_probe ((d i64) (s i64)) i64 (solver d s true))

(defun runtime_dir () i64
  (let* ((path (sys_getenv (addr "LISPECT_RUNTIME_DIR")))) (if (= path 0) (addr "compiler") path)))
; These optional output formats use the platform compiler. The native path
; below never calls this routine, including when building Lispect itself.
(defun foreign_build ((code i64) (tmp i64) (exe i64)) bool
  (let* ((metal (prefix code (addr "// lispect-metal\n")))
         (v (arguments (if metal (addr "clang++") (addr "clang")) 24))
         (src (concat tmp (addr "/main.c"))) (f (sys_fopen src (addr "w"))))
    (if metal
      (progn
        (argv_push v (addr "-x")) (argv_push v (addr "objective-c++"))
        (argv_push v (addr "-std=c++17")) (argv_push v (addr "-fobjc-arc"))
        (argv_push v (addr "-framework")) (argv_push v (addr "Foundation"))
        (argv_push v (addr "-framework")) (argv_push v (addr "Metal")))
      (progn
        (when (prefix code (addr "#define LISPECT_SHARED\n"))
          (argv_push v (addr "-shared")) (argv_push v (addr "-fPIC")))
        (argv_push v (addr "-std=c11")) (argv_push v (addr "-pthread"))))
    (argv_push v (addr "-O3")) (argv_push v (addr "-march=native"))
    (argv_push v (addr "-I")) (argv_push v (runtime_dir))
    (argv_push v (addr "-o")) (argv_push v exe) (argv_push v src)
    (let* ((wrote (and (/= f 0) (>= (sys_fputs code f) 0)))
           (closed (and (/= f 0) (= (sys_fclose f) 0)))
           (ok (if (and wrote closed) (= (spawn v 0 0 0) 0) (progn (sys_free v) false))))
      (sys_unlink src) (sys_free src) ok)))
(defun stage_dir ((path i64)) i64
  (let* ((tmp (concat path (addr ".tmp.XXXXXX"))))
    (when (= (sys_mkdtemp tmp) 0) (die (addr "cannot stage output"))) tmp))
(defun discard ((dir i64) (exe i64)) i64
  (sys_unlink exe) (sys_rmdir dir) (sys_free exe) (sys_free dir))
(defun compile_exe ((code i64) (dir i64) (exe i64)) bool
  (if (prefix code (addr "// lispect-arm64-v1\n"))
    (build_image code exe) (foreign_build code dir exe)))
(defun same_file ((src i64) (dest i64)) bool
  ; Darwin struct stat: dev_t at byte 0, ino_t at byte 8.
  (let* ((a (storage 512)) (b (+ a 256))
         (same (and (= (sys_stat src a) 0) (= (sys_stat dest b) 0)
                    (= (ld32 a) (ld32 b)) (= (field a 8) (field b 8)))))
    (sys_free a) same))
(defun p_build ((d i64) (code i64) (src i64) (dest i64)) i64
  (when (same_file (text src) (text dest)) (die (addr "output would overwrite source")))
  (let* ((dir (stage_dir (text dest))) (exe (concat dir (addr "/app")))
         (ok (and (compile_exe (text code) dir exe) (= (sys_rename exe (text dest)) 0))))
    (discard dir exe)
    (unless ok (die (addr "E_BUILD: native build failed"))) (number_out d 0)))
(defun execution_dir () i64
  (let* ((base (process_scratch)))
    (if (= base 0) (stage_dir (addr "/tmp/lispect-run"))
      (let* ((prefix0 (concat base (addr "/lispect-run"))) (dir (stage_dir prefix0)))
        (sys_free prefix0) dir))))
(defun p_run ((d i64) (code i64) (offset i64)) i64
  (when (or (< (ld offset) 0) (> (ld offset) (global 80))) (die (addr "invalid argument offset")))
  (let* ((dir (execution_dir)) (exe (concat dir (addr "/app")))
         (v (arguments exe (- (global 80) (ld offset)))))
    (unless (compile_exe (text code) dir exe)
      (discard dir exe) (die (addr "E_BUILD: native build failed")))
    (fold (i (ld offset) (global 80)) (k 0) (argv_push v (argument i)) 0)
    (let* ((status (spawn v 0 0 0)))
      (discard dir exe) (unless (= status 0) (sys_exit status)) (number_out d 0))))
