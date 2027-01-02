; 80 argc, 88 argv (including executable), 96 file, 104 line, 112 JSON.
(defun argument ((i i64)) i64
  (when (or (< i 0) (>= i (global 80))) (die (addr "missing argument")))
  (field (global 88) (* 8 (+ i 1))))
(defun p_argc ((d i64)) i64 (number_out d (global 80)))
(defun p_arg ((d i64) (i i64)) i64 (literal d (argument (ld i))))
(defun p_argint ((d i64) (i i64)) i64 (integer_out d (argument (ld i))))
(defun p_argor ((d i64) (a i64) (fallback i64)) i64
  (let* ((i (ld a)))
    (number_out d (if (and (>= i 0) (< i (global 80)) (parse_int (argument i)))
                    (global 136) (ld fallback)))))
(defun print_int ((file i64) (n i64)) i64
  (let* ((s (+ (state) 144))) (format_int s n) (sys_fputs s file)))
(defun err ((s i64)) i64 (sys_fputs s (stderr)))
(defun quote_json ((s i64)) i64
  (sys_fputc 34 (stderr))
  (fold (i 0 (sys_strlen s)) (k 0)
    (let* ((b (ld8 (+ s i))) (hex (addr "0123456789abcdef")))
      (if (< b 32)
        (progn (err (addr "\\u00")) (sys_fputc (ld8 (+ hex (shr b 4))) (stderr))
               (sys_fputc (ld8 (+ hex (logand b 15))) (stderr)))
        (progn (when (or (= b 34) (= b 92)) (sys_fputc 92 (stderr))) (sys_fputc b (stderr)))) 0))
  (sys_fputc 34 (stderr)))
(defun die ((msg i64)) i64
  (sys_fflush (stdout))
  (if (= (global 112) 0)
    (progn (err (addr "lispect: ")) (err msg))
    (let* ((n (if (prefix msg (addr "E_")) (sys_strspn msg (addr "ABCDEFGHIJKLMNOPQRSTUVWXYZ_")) 0))
           (p (if (and (> n 0) (= (ld8 (+ msg n)) 58)) (+ 1 (+ msg n)) msg)))
      (err (addr "{\"ok\":false,\"file\":")) (quote_json (if (= (global 96) 0) (addr "") (global 96)))
      (err (addr ",\"line\":")) (print_int (stderr) (global 104))
      (err (addr ",\"column\":")) (print_int (stderr) (if (> (global 104) 0) 1 0))
      (err (addr ",\"code\":\""))
      (if (= n 0) (err (addr "E_SYNTAX")) (sys_fwrite msg 1 n (stderr)))
      (err (addr "\",\"message\":")) (quote_json (if (= (ld8 p) 32) (+ p 1) p))
      (err (addr "}"))))
  (sys_fputc 10 (stderr)) (sys_exit 1))
(defun p_location ((d i64) (file i64) (line i64) (json i64)) i64
  (when (/= (ld8 (text file)) 0)
    (sys_free (global 96)) (save 96 (check_ptr (sys_strdup (text file)))))
  (save 104 (ld line)) (save 112 (ld json)) (number_out d 0))
(defun flush_output () i64
  (when (or (/= (sys_fflush (stdout)) 0) (/= (sys_ferror (stdout)) 0)) (die (addr "stdout write failed"))) 0)
(defun newline ((d i64)) i64 (sys_fputc 10 (stdout)) (number_out d 0))
(defun p_print ((d i64) (v i64)) i64 (sys_fputs (text v) (stdout)) (newline d))
(defun p_write ((d i64) (v i64)) i64 (sys_fputs (text v) (stdout)) (number_out d 0))
(defun p_showint ((d i64) (v i64)) i64 (print_int (stdout) (ld v)) (newline d))
(defun p_showbool ((d i64) (v i64)) i64
  (sys_fputs (if (= (ld v) 0) (addr "false") (addr "true")) (stdout)) (newline d))
(defun p_showunit ((d i64) (v i64)) i64 (sys_fputs (addr "()") (stdout)) (newline d))
(defun p_showfn ((d i64) (v i64)) i64 (sys_fputs (addr "#<closure>") (stdout)) (newline d))
(defun p_shownode ((d i64) (v i64)) i64
  (node_access v false)
  (sys_fputs (addr "#<node ") (stdout)) (sys_fputs (text (+ (obj v) 56)) (stdout))
  (sys_fputc 62 (stdout)) (newline d))
(defun p_showlist ((d i64) (v i64)) i64
  (sys_fputc 40 (stdout))
  (fold (i 0 (ld v)) (xs v)
    (when (> i 0) (sys_fputc 32 (stdout)))
    (print_int (stdout) (field (obj xs) 88)) (+ (obj xs) 56))
  (sys_fputc 41 (stdout)) (newline d))
(defun input_text ((d i64) (file i64)) i64
  (let* ((p (storage 24)))
    (st p (storage 4096))
    (while (= (field p 8) 0)
      (let* ((n (field p 16)) (room (if (= n 0) 4096 n)) (next (+ (ld p) n))
             (len (sys_fread next 1 room file)))
        (when (/= (sys_ferror file) 0) (die (addr "read failed")))
        (when (/= (sys_memchr next 0 len) 0) (die (addr "NUL in input")))
        (if (< len room)
          (progn (st (+ p 8) 1) (string_out d (ld p) (+ n len)))
          (progn
            (when (> n 2305843009213693951) (die (addr "input too large")))
            (st (+ p 16) (+ n len))
            (st p (check_ptr (sys_realloc (ld p) (* (+ n len) 2))))))))
    (sys_free (ld p)) (sys_free p)))
(defun p_read ((d i64) (path i64)) i64
  (flush_output)
  (let* ((f (if (equal_text (text path) (addr "-")) (stdin) (sys_fopen (text path) (addr "rb")))))
    (when (= f 0) (die (addr "cannot open input")))
    (input_text d f) (unless (= f (stdin)) (sys_fclose f)) 0))

; Darwin binary I/O for native compiler output. The Lispect text ABI is
; NUL-terminated. Carry opaque bytes as hex, with two characters per byte.
; Validate the entire stream before creating anything at the destination.
(defun io_nibble ((b i64)) i64
  (cond ((and (>= b 48) (<= b 57)) (- b 48))
        ((and (>= b 65) (<= b 70)) (- b 55))
        ((and (>= b 97) (<= b 102)) (- b 87))
        (else (die (addr "invalid hexadecimal byte")))))
(defun io_decode ((p i64) (n i64)) i64
  (when (or (< n 0) (> n 536870912) (/= (logand n 1) 0)) (die (addr "invalid binary length")))
  (let* ((m (shr n 1)) (out (storage (+ 1 m))))
    (fold (i 0 m) (k 0)
      (let* ((a (+ p (* i 2))) (hi (io_nibble (ld8 a))) (lo (io_nibble (ld8 (+ a 1)))))
        (st8 (+ out i) (+ (shl hi 4) lo)) 0))
    out))
(defun io_hex ((d i64) (raw i64) (n i64)) i64
  (when (or (< n 0) (> n 268435456)) (die (addr "binary input too large")))
  (let* ((abc (addr "0123456789abcdef")) (o (allocate (+ 1 (* n 2)))) (out (+ o 96)))
    (fold (i 0 n) (k 0)
      (let* ((b (ld8 (+ raw i))) (a (+ out (* i 2))))
        (st8 a (ld8 (+ abc (shr b 4)))) (st8 (+ a 1) (ld8 (+ abc (logand b 15)))) 0))
    (ref_out d o)))
(defun io_digest ((d i64) (raw i64) (n i64)) i64
  (when (or (< n 0) (> n 4294967295)) (die (addr "digest input too large")))
  (let* ((md (storage 32)))
    (sys_digest raw n md) (io_hex d md 32) (sys_free md)))
(defun io_page_digests ((d i64) (data i64)) i64
  ; Hash each complete or partial Darwin 16 KiB code page. The caller
  ; constructs the CodeDirectory and validates all Mach-O offsets.
  (let* ((raw (io_decode (text data) (length_of data)))
         (n (shr (length_of data) 1)) (pages (shr (+ n 16383) 14))
         (md (storage (+ 1 (* 32 pages)))))
    (fold (i 0 pages) (k 0)
      (let* ((offset (* i 16384)) (remaining (- n offset)))
        (sys_digest (+ raw offset) (if (< remaining 16384) remaining 16384) (+ md (* i 32))) 0))
    (io_hex d md (* pages 32))
    (sys_free md) (sys_free raw)))
(defun io_read_binary ((d i64) (path i64) (digest bool)) i64
  (let* ((f (sys_fopen path (addr "rb"))))
    (when (or (= f 0) (/= (sys_fseek f 0 2) 0)) (die (addr "cannot open binary input")))
    (let* ((n (sys_ftell f)))
      (when (or (< n 0) (> n 268435456) (/= (sys_fseek f 0 0) 0))
        (die (addr "invalid binary input size")))
      (let* ((raw (storage (+ 1 n))) (got (sys_fread raw 1 n f)))
        (when (or (/= (sys_fclose f) 0) (/= got n)) (die (addr "short binary read")))
        (if digest (io_digest d raw n) (io_hex d raw n))
        (sys_free raw)))))
(defun io_from_hex ((d i64) (data i64) (hash bool)) i64
  (let* ((raw (io_decode (text data) (length_of data))) (n (shr (length_of data) 1)))
    (if hash (io_digest d raw n)
      (progn
        (unless (= (sys_memchr raw 0 n) 0) (die (addr "NUL in decoded text")))
        (string_out d raw n)))
    (sys_free raw)))
(defun io_write_new ((d i64) (data i64) (binary bool) (executable bool)) i64
  ; Frame: path LF payload. Only exclusive creation, never truncate an
  ; existing path (including a symlink) or expose a partial successful file.
  (let* ((p (text data)) (len (length_of data)) (sep (sys_memchr p 10 len)))
    (when (or (= sep 0) (= sep p) (> (- sep p) 4095)) (die (addr "missing output path")))
    (let* ((k (- sep p)) (path (storage (+ k 1))) (payload (+ sep 1))
           (n (- len (+ k 1))) (m (if binary (shr n 1) n))
           (raw (if binary (io_decode payload n) payload)))
      (sys_memcpy path p k)
      (let* ((f (sys_fopen path (addr "wbx"))))
        (when (= f 0) (die (addr "cannot create output file")))
        (let* ((done (sys_fwrite raw 1 m f))
               (mode (if (and executable (= done m)) (sys_fchmod (sys_fileno f) 493) 0))
               (status (sys_fclose f)))
          (when binary (sys_free raw))
          (when (or (/= done m) (/= mode 0) (/= status 0))
            (sys_unlink path) (die (addr "output write failed")))
          (sys_free path) (decimal_out d m))))))

; File and process primitives for the Darwin source builder. Use lstat
; for output decisions. In particular a dangling link is never "missing".
(defun io_file_kind ((d i64) (path i64)) i64
  (let* ((info (storage 256)) (status0 (sys_lstat path info)))
    (if (/= status0 0)
      (let* ((e (ld32 (sys___error))))
        (literal d (if (or (= e 2) (= e 20)) (addr "") (addr "error"))))
      (let* ((kind (logand (ld32 (+ info 4)) 61440)))
        (literal d (cond ((= kind 32768) (addr "file"))
                         ((= kind 16384) (addr "directory"))
                         ((= kind 40960) (addr "link"))
                         (else (addr "other"))))))
    (sys_free info)))
(defun io_realpath ((d i64) (path i64)) i64
  (let* ((p (sys_realpath path 0)))
    (if (= p 0) (literal d (addr ""))
      (progn (string_out d p (sys_strlen p)) (sys_free p)))))
(defun io_environment ((d i64) (name i64)) i64
  (let* ((s (sys_getenv name)))
    (if (= s 0) (literal d (addr "")) (string_out d s (sys_strlen s)))))
; On ARM64 Darwin d_namlen is a uint16_t at 18, followed by d_type
; and d_name. Reject line breaks instead of splitting one name into two.
(defun io_list_dir ((d i64) (path i64)) i64
  (let* ((dir (sys_dir_open path)) (state0 (storage 32)) (err0 (sys___error)))
    (when (= dir 0) (die (addr "cannot open directory")))
    (st state0 (storage 4096)) (st (+ state0 8) 4096)
    (st32 err0 0) (st (+ state0 24) (sys_dir_next dir))
    (while (/= (field state0 24) 0)
      (let* ((ent (field state0 24)) (s (+ ent 21)) (n (+ (ld8 (+ ent 18)) (shl (ld8 (+ ent 19)) 8))))
        (when (or (<= n 0) (> n 1023) (/= (ld8 (+ s n)) 0) (/= (sys_memchr s 10 n) 0))
          (die (addr "invalid directory entry")))
        (unless (or (equal_text s (addr ".")) (equal_text s (addr "..")))
          (let* ((used (field state0 16)) (end (+ (+ used n) 1)))
            (when (> end 268435456) (die (addr "too many directory entries")))
            (when (> end (field state0 8))
              (st (+ state0 8) (* 2 (field state0 8)))
              (st state0 (check_ptr (sys_realloc (ld state0) (field state0 8)))))
            (sys_memcpy (+ (ld state0) used) s n)
            (st8 (+ (+ (ld state0) used) n) 10) (st (+ state0 16) end))))
      (st32 err0 0) (st (+ state0 24) (sys_dir_next dir)))
    (when (or (/= (ld32 err0) 0) (/= (sys_dir_close dir) 0)) (die (addr "directory read failed")))
    (string_out d (ld state0) (field state0 16))
    (sys_free (ld state0)) (sys_free state0)))
; Use one newline for two strings. No shell ever sees either name.
(defun io_pair ((d i64) (data i64) (op i64)) i64
  (let* ((p (check_ptr (sys_strdup data))) (sep (sys_memchr p 10 (sys_strlen p))))
    (when (or (= sep 0) (= sep p)) (die (addr "missing second operand")))
    (st8 sep 0)
    (let* ((b (+ sep 1))
           (status (cond
                     ; COPYFILE_DATA | EXCL | NOFOLLOW_SRC | NOFOLLOW_DST
                     ((= op 1) (sys_copyfile p b 0 917512))
                     ((= op 2) (sys_renamex_np p b 4))
                     ; Darwin RENAME_SWAP, atomic even for nonempty directories.
                     ((= op 6) (sys_renamex_np p b 2))
                     ((= op 3) (sys_symlink p b))
                     ((= op 4) (sys_setenv p b 1))
                     (else (sys_rename p b)))))
      (decimal_out d status) (sys_free p))))
(defun io_temp ((d i64) (prefix0 i64)) i64
  (let* ((path (concat prefix0 (addr ".XXXXXXXX"))))
    (when (= (sys_mkdtemp path) 0) (die (addr "cannot create work directory")))
    (string_out d path (sys_strlen path)) (sys_free path)))
(defun io_lock ((d i64) (path i64)) i64
  ; Keep the exclusive lock until process exit. Closing a failed attempt
  ; must not affect the builder which already owns the workspace.
  (let* ((f (sys_fopen path (addr "a"))))
    (if (and (/= f 0) (= (sys_flock (sys_fileno f) 6) 0))
      (literal d (addr "locked"))
      (progn (unless (= f 0) (sys_fclose f)) (literal d (addr ""))))))
